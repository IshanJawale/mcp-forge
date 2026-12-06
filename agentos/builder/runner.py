"""Tests-as-data runner (PLAN §13.4, TEAM.md I7): run a tool's test cases and built-in tests.

A run: static checks (template re-check + S13 hook) → start the tool through the Sandbox Broker →
for every case: reset staging → call the tool over MCP → evaluate the expectation. Built-in harness
tests always run as well:

- `builtin_mcp_smoke`: `list_tools` matches the spec (PLAN §13.1 stage 7);
- `builtin_schema_<i>`: each spec example returns a result that matches `output_schema`;
- `builtin_fuzz`: inputs generated deterministically from `input_schema` never crash the tool
  (an error envelope or a rejected call is fine; `internal_error`, `bad_result`, `timeout`,
  `unreachable` are not);
- `builtin_idempotency` (tools that write): calling twice changes staging exactly as much as once.

Failures are normalised to one short line each ("expected count == 13, got 47"), because the
Debugger and the 0.8B model read them. The harness never sees staging data: resets and the
per-table change counts come from control-plane hooks.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol

from agentos.builder.template import Checker, check
from agentos.limits import sandbox_limits
from agentos.mcp_client import ToolListing, call_tool, check_listing, list_tools
from agentos.sandbox.broker import BrokerError, ToolBundle
from agentos.schemas.tools import (
    ExpectCount,
    ExpectError,
    ExpectField,
    ExpectIdempotent,
    ExpectOk,
    TestCase,
    TestReport,
    TestResult,
    ToolCallResult,
    ToolSpec,
)

CALL_TIMEOUT_S = sandbox_limits().call_timeout_s
SUITE_TIMEOUT_S = sandbox_limits().suite_timeout_s  # config/harness.yaml (PLAN §14.2)
CRASH_CODES = {"internal_error", "bad_result", "timeout", "unreachable"}
MAX_STALLS = 2  # consecutive calls that get no answer before the suite stops waiting for the tool


class _Stalled(Exception):
    """The tool stopped answering (typically an endless retry loop): every further call would burn a full call timeout."""
_MISSING = object()
_STEP = re.compile(r"([^.\[\]]+)|\[(\*|\d+)\]")

Caller = Callable[[str, ToolSpec, dict[str, Any]], Awaitable[ToolCallResult]]
Lister = Callable[[str], Awaitable[list[ToolListing]]]


class SuiteTarget(Protocol):
    """What a test run needs from the control plane (the broker); the harness gets no more than this."""

    async def start(self, bundle: ToolBundle) -> str: ...  # -> MCP URL
    async def stop(self) -> None: ...
    async def reset_staging(self) -> None: ...
    async def staging_changes(self) -> dict[str, int] | None: ...  # rows changed per table since reset


# ---------------------------------------------------------------------- paths and expectations (pure)
def resolve(data: Any, path: str) -> list[tuple[str, Any]]:
    """Dotted path with `[n]` and `[*]`: `items[*].reason` → [("items[0].reason", v0), ...]."""
    current: list[tuple[str, Any]] = [("", data)]
    for match in _STEP.finditer(path):
        key, index = match.groups()
        nxt: list[tuple[str, Any]] = []
        for where, value in current:
            if key is not None:
                found = value.get(key, _MISSING) if isinstance(value, dict) else _MISSING
                nxt.append((f"{where}.{key}" if where else key, found))
            elif index == "*":
                if isinstance(value, list):
                    nxt.extend((f"{where}[{i}]", item) for i, item in enumerate(value))
                else:
                    nxt.append((f"{where}[*]", _MISSING))
            else:
                i = int(index)
                ok = isinstance(value, list) and i < len(value)
                nxt.append((f"{where}[{i}]", value[i] if ok else _MISSING))
        current = nxt
    return current


def _short(value: Any, limit: int = 80) -> str:
    text = repr(value) if not isinstance(value, str) else f"'{value}'"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _describe(result: ToolCallResult) -> str:
    if result.ok:
        return f"result {_short(result.data)}"
    err = result.error
    return f"error {err.code}: {_short(err.message, 120)}" if err else "error"


_OPS: dict[str, Callable[[float, float], bool]] = {
    "==": lambda a, b: a == b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, "<": lambda a, b: a < b,
}


def evaluate(expect: ExpectOk | ExpectError | ExpectCount | ExpectField, result: ToolCallResult) -> tuple[bool, str]:
    """Check one expectation against one call result. Returns (passed, normalised message)."""
    if isinstance(expect, ExpectOk):
        return (True, "") if result.ok else (False, f"expected a result, got {_describe(result)}")
    if isinstance(expect, ExpectError):
        if result.ok:
            return False, f"expected error{' ' + expect.code if expect.code else ''}, got {_describe(result)}"
        code = result.error.code if result.error else None
        if expect.code and code != expect.code:
            return False, f"expected error {expect.code}, got {_describe(result)}"
        return True, ""
    if not result.ok:
        return False, f"expected a result, got {_describe(result)}"
    found = resolve(result.data, expect.path)
    if isinstance(expect, ExpectCount):
        where, value = found[0]
        if value is _MISSING:
            return False, f"{expect.path} not found in {_describe(result)}"
        number = len(value) if isinstance(value, list | dict) else value
        if isinstance(number, bool) or not isinstance(number, int | float):
            return False, f"{expect.path} is {_short(value)}, not a number or list"
        if _OPS[expect.op](number, expect.value):
            return True, ""
        return False, f"expected {expect.path} {expect.op} {expect.value}, got {number}"
    # ExpectField
    if not found:
        return False, f"{expect.path} matched nothing (empty list?) in {_describe(result)}"
    for where, value in found:
        if value is _MISSING:
            return False, f"{where} not found in {_describe(result)}"
        if value != expect.equals:
            return False, f"expected {expect.path} == {_short(expect.equals)}, got {_short(value)} at {where}"
    return True, ""


# ---------------------------------------------------------------------- built-in tests (pure parts)
_PY_TYPES: dict[str, tuple[type, ...]] = {"string": (str,), "integer": (int,), "number": (int, float),
                                          "boolean": (bool,), "array": (list,), "object": (dict,), "null": (type(None),)}


def schema_problems(data: Any, schema: dict[str, Any]) -> list[str]:
    """Shallow output-schema check: top-level type, required keys, declared property types."""
    kind = schema.get("type")
    if kind and not _type_ok(data, kind):
        return [f"result is {type(data).__name__}, schema says {kind}"]
    problems = []
    if isinstance(data, dict):
        for key in schema.get("required", []):
            if key not in data:
                problems.append(f"missing required field '{key}'")
        for key, prop in (schema.get("properties") or {}).items():
            if key in data and isinstance(prop, dict) and prop.get("type") and not _type_ok(data[key], prop["type"]):
                problems.append(f"field '{key}' is {type(data[key]).__name__}, schema says {prop['type']}")
    return problems


def _type_ok(value: Any, kind: str | list[str]) -> bool:
    kinds = kind if isinstance(kind, list) else [kind]
    for k in kinds:
        types = _PY_TYPES.get(k, (object,))
        if isinstance(value, bool) and bool not in types:
            continue  # bool is an int subclass; don't let True pass as an integer
        if isinstance(value, types):
            return True
    return False


def fuzz_inputs(input_schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic edge-case inputs: required-only, wrong types, empty/long strings, negatives, extremes."""
    props: dict[str, Any] = input_schema.get("properties") or {}
    required = list(input_schema.get("required") or [])

    def sample(prop: dict[str, Any]) -> Any:
        if prop.get("enum"):
            return prop["enum"][0]
        return {"string": "a", "integer": 1, "number": 1.0, "boolean": True, "array": [], "object": {}}.get(
            prop.get("type", "string"), "a")

    base = {name: sample(props.get(name, {})) for name in required}
    cases: list[dict[str, Any]] = [dict(base)]
    for name, prop in props.items():
        kind = prop.get("type", "string") if isinstance(prop, dict) else "string"
        edge: list[Any] = {"string": ["", "x" * 500, "ÄÖ ✓ '\";--"], "integer": [0, -1, 2**31],
                           "number": [0.0, -1.5], "boolean": [False], "array": [[]], "object": [{}]}.get(kind, [""])
        for value in edge:
            cases.append({**base, name: value})
        wrong = 123 if kind == "string" else "not-a-" + kind
        cases.append({**base, name: wrong})
    return cases


def writes(spec: ToolSpec) -> bool:
    return any(not e.strip().upper().startswith("GET ") for e in spec.endpoints_used
               if not e.strip().upper().startswith("POST /AUTH"))


# ---------------------------------------------------------------------- the runner
async def run_suite(spec: ToolSpec, slots: dict[str, str], cases: Sequence[TestCase], target: SuiteTarget, *,
                    checker: Checker | None = None, caller: Caller | None = None, lister: Lister | None = None,
                    suite_timeout: float = SUITE_TIMEOUT_S) -> TestReport:
    """Run static checks, then every case and built-in test against the sandboxed tool."""
    _, findings = check(spec, slots, checker)
    if findings:
        return TestReport(tool=spec.tool_name, version=spec.version, static_ok=False, static_findings=findings)
    raw_call: Caller = caller or (lambda url, s, args: call_tool(url, s, args))
    listing: Lister = lister or list_tools
    stalls = 0

    async def call(url: str, s: ToolSpec, args: dict[str, Any]) -> ToolCallResult:
        nonlocal stalls
        result = await raw_call(url, s, args)
        stalls = stalls + 1 if (not result.ok and result.error and result.error.code == "timeout") else 0
        if stalls >= MAX_STALLS:
            raise _Stalled
        return result

    results: list[TestResult] = []
    try:
        url = await target.start(ToolBundle(spec=spec, slots=slots))  # type: ignore[arg-type]
    except BrokerError as exc:
        if exc.findings:
            return TestReport(tool=spec.tool_name, version=spec.version, static_ok=False, static_findings=exc.findings)
        results.append(TestResult(name="builtin_start", source="builtin", passed=False, message=exc.message[:300]))
        return TestReport(tool=spec.tool_name, version=spec.version, static_ok=True, results=results)

    planned = [c.name for c in cases]
    try:
        await asyncio.wait_for(_run_all(spec, cases, target, url, call, listing, results), suite_timeout)
    except TimeoutError:
        done = {r.name for r in results}
        results.extend(TestResult(name=n, source="case", passed=False, message=f"suite timed out after {suite_timeout:g}s")
                       for n in planned if n not in done)
    except _Stalled:
        message = (f"the tool did not answer {MAX_STALLS} calls in a row (each waited {CALL_TIMEOUT_S:g}s): it is probably stuck "
                   "in a retry loop; bound every retry (e.g. one retry, then raise ToolError) and never loop on an HTTP error")
        done = {r.name for r in results}
        results.extend(TestResult(name=n, source="case", passed=False, message=message) for n in planned if n not in done)
        results.append(TestResult(name="builtin_tool_stalled", source="builtin", passed=False, message=message))
    finally:
        await target.stop()
    return TestReport(tool=spec.tool_name, version=spec.version, static_ok=True, results=results)


async def _run_all(spec: ToolSpec, cases: Sequence[TestCase], target: SuiteTarget, url: str, call: Caller,
                   listing: Lister, results: list[TestResult]) -> None:
    # MCP smoke test first: if the listing is wrong, every call below would fail confusingly.
    try:
        problems = check_listing(spec, await listing(url))
    except Exception as exc:  # the transport failed: report, don't crash the run
        problems = [f"list_tools failed: {type(exc).__name__}: {exc}"[:200]]
    results.append(TestResult(name="builtin_mcp_smoke", source="builtin", passed=not problems, message="; ".join(problems)))

    for case in cases:
        await target.reset_staging()
        if isinstance(case.expect, ExpectIdempotent):
            passed, message = await _idempotent(spec, case.args, target, url, call)
        else:
            passed, message = evaluate(case.expect, await call(url, spec, case.args))
        results.append(TestResult(name=case.name, source="case", passed=passed, message=message))

    for i, example in enumerate(spec.examples):
        await target.reset_staging()
        result = await call(url, spec, example.args)
        problems = [f"example '{example.description}' → {_describe(result)}"] if not result.ok else \
            schema_problems(result.data, spec.output_schema)
        results.append(TestResult(name=f"builtin_schema_{i}", source="builtin", passed=not problems,
                                  message="; ".join(problems)[:300]))

    await target.reset_staging()
    crash = None
    for args in fuzz_inputs(spec.input_schema):
        result = await call(url, spec, args)
        if not result.ok and result.error and result.error.code in CRASH_CODES:
            crash = f"input {_short(args, 100)} → {_describe(result)}"
            break
    results.append(TestResult(name="builtin_fuzz", source="builtin", passed=crash is None, message=crash or ""))

    if writes(spec) and spec.examples:
        await target.reset_staging()
        passed, message = await _idempotent(spec, spec.examples[0].args, target, url, call)
        results.append(TestResult(name="builtin_idempotency", source="builtin", passed=passed, message=message))


async def _idempotent(spec: ToolSpec, args: dict[str, Any], target: SuiteTarget, url: str, call: Caller) -> tuple[bool, str]:
    """Once vs twice from a fresh staging: the second call must not change anything more."""
    await target.reset_staging()
    first = await call(url, spec, args)
    once = await target.staging_changes()
    if once is None:
        return False, "idempotency can't be checked: no staging change counts available"
    await target.reset_staging()
    await call(url, spec, args)
    await call(url, spec, args)
    twice = await target.staging_changes()
    if twice != once:
        diff = ", ".join(f"{t}: {once.get(t, 0)} → {(twice or {}).get(t, 0)}"
                         for t in sorted(set(once) | set(twice or {})) if once.get(t, 0) != (twice or {}).get(t, 0))
        return False, f"calling twice changed staging more than once ({diff}); first call: {_describe(first)}"
    return True, ""
