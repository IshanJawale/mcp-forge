"""Tests-as-data runner (TEAM.md I7, PLAN §13.4).

Unit tests drive `run_suite` with a fake control plane and a fake MCP caller. The `docker` tests run
the real thing: the known-good tool passes its cases and built-ins against staging, and each
plausible broken variant fails the tests it should.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest

from agentos.builder.runner import evaluate, fuzz_inputs, resolve, run_suite, schema_problems, writes
from agentos.mcp_client import ToolListing
from agentos.sandbox import BrokerError
from agentos.schemas.tools import TestCase, ToolCallResult, ToolError
from hidden.shopsim.tools import BROKEN, CASES, KNOWN_GOOD

SPEC, SLOTS = KNOWN_GOOD["count_customers"]
GOOD_CASES = [TestCase.model_validate(c) for c in CASES["count_customers"]]


def ok(data: Any) -> ToolCallResult:
    return ToolCallResult(tool="t", version="0.1.0", target="staging", ok=True, data=data)


def err(code: str, message: str = "m") -> ToolCallResult:
    return ToolCallResult(tool="t", version="0.1.0", target="staging", ok=False, error=ToolError(code=code, message=message))


def case(expect: dict, args: dict | None = None, name: str = "a_case") -> TestCase:
    return TestCase.model_validate({"name": name, "args": args or {}, "expect": expect})


# ---------------------------------------------------------------------- pure parts
def test_resolve_paths():
    data = {"items": [{"reason": "A"}, {"reason": "B"}], "meta": {"n": 2}}
    assert resolve(data, "meta.n") == [("meta.n", 2)]
    assert resolve(data, "items[*].reason") == [("items[0].reason", "A"), ("items[1].reason", "B")]
    assert resolve(data, "items[1].reason") == [("items[1].reason", "B")]
    assert resolve(data, "items[5].reason")[0][1] is not None  # missing → sentinel, not an exception
    assert resolve({"items": []}, "items[*].reason") == []


@pytest.mark.parametrize("expect,result,passed,message", [
    ({"kind": "ok"}, ok({"count": 1}), True, ""),
    ({"kind": "ok"}, err("http_401", "token expired"), False, "expected a result, got error http_401: 'token expired'"),
    ({"kind": "error", "code": "invalid_input"}, err("invalid_input"), True, ""),
    ({"kind": "error", "code": "invalid_input"}, ok({"count": 3}), False, "expected error invalid_input, got result {'count': 3}"),
    ({"kind": "error", "code": "invalid_input"}, err("internal_error"), False, "expected error invalid_input, got error internal_error: 'm'"),
    ({"kind": "error"}, err("anything"), True, ""),
    ({"kind": "count", "path": "count", "op": "==", "value": 13}, ok({"count": 13}), True, ""),
    ({"kind": "count", "path": "count", "op": "==", "value": 520}, ok({"count": 50}), False, "expected count == 520, got 50"),
    ({"kind": "count", "path": "items", "op": ">=", "value": 2}, ok({"items": [1, 2, 3]}), True, ""),
    ({"kind": "count", "path": "total", "op": ">=", "value": 1}, ok({"count": 3}), False, "total not found in result {'count': 3}"),
    ({"kind": "count", "path": "count", "op": ">=", "value": 1}, ok({"count": "3"}), False, "count is '3', not a number or list"),
    ({"kind": "field", "path": "items[*].reason", "equals": "DELAY"}, ok({"items": [{"reason": "DELAY"}] * 2}), True, ""),
    ({"kind": "field", "path": "items[*].reason", "equals": "DELAY"}, ok({"items": [{"reason": "DELAY"}, {"reason": "X"}]}),
     False, "expected items[*].reason == 'DELAY', got 'X' at items[1].reason"),
    ({"kind": "field", "path": "items[*].reason", "equals": "DELAY"}, ok({"items": []}), False,
     "items[*].reason matched nothing (empty list?) in result {'items': []}"),
])
def test_evaluate_gives_short_normalised_messages(expect, result, passed, message):
    assert evaluate(case(expect).expect, result) == (passed, message)  # type: ignore[arg-type]


def test_schema_problems():
    schema = SPEC.output_schema
    assert schema_problems({"count": 3}, schema) == []
    assert schema_problems([1], schema) == ["result is list, schema says object"]
    assert schema_problems({}, schema) == ["missing required field 'count'"]
    assert schema_problems({"count": True}, schema) == ["field 'count' is bool, schema says integer"]
    assert schema_problems({"count": None}, {"properties": {"count": {"type": ["integer", "null"]}}}) == []


def test_fuzz_inputs_are_deterministic_and_cover_each_parameter():
    inputs = fuzz_inputs(SPEC.input_schema)
    assert inputs == fuzz_inputs(SPEC.input_schema)
    assert inputs[0] == {}  # no required params
    for name in ("tier", "state"):
        values = [i[name] for i in inputs if name in i]
        assert "" in values and 123 in values and any(isinstance(v, str) and len(v) == 500 for v in values)
    required = fuzz_inputs({"properties": {"order_id": {"type": "string"}, "n": {"type": "integer"}}, "required": ["order_id"]})
    assert all("order_id" in i for i in required) and {-1, 0} <= {i.get("n") for i in required}


def test_writes_ignores_auth_posts():
    assert not writes(SPEC)
    assert writes(SPEC.model_copy(update={"endpoints_used": ["POST /auth/token", "POST /refunds"]}))


# ---------------------------------------------------------------------- run_suite with fakes
class FakeTarget:
    def __init__(self, start_error: BrokerError | None = None, changes: list[dict[str, int] | None] | None = None):
        self.events: list[str] = []
        self.start_error = start_error
        self.changes = list(changes or [])

    async def start(self, bundle) -> str:
        self.events.append("start")
        if self.start_error:
            raise self.start_error
        return "http://tool/mcp"

    async def stop(self) -> None:
        self.events.append("stop")

    async def reset_staging(self) -> None:
        self.events.append("reset")

    async def staging_changes(self) -> dict[str, int] | None:
        return self.changes.pop(0) if self.changes else None


def fake_caller(table: dict[str, ToolCallResult], default: ToolCallResult | None = None, delay: float = 0.0):
    calls: list[dict] = []

    async def call(url, spec, args):
        calls.append(args)
        if delay:
            await asyncio.sleep(delay)
        key = repr(sorted(args.items()))
        return table.get(key, default or err("invalid_input"))

    call.calls = calls  # type: ignore[attr-defined]
    return call


async def good_listing(url: str) -> list[ToolListing]:
    return [ToolListing(name="count_customers", params=["state", "tier"])]


def key(args: dict) -> str:
    return repr(sorted(args.items()))


GOOD_TABLE = {key({"tier": "PLATINUM", "state": "MH"}): ok({"count": 13}), key({}): ok({"count": 520})}


def run(cases=GOOD_CASES, *, target=None, caller=None, lister=good_listing, slots=SLOTS, **kw):
    target = target or FakeTarget()
    report = asyncio.run(run_suite(SPEC, slots, cases, target, caller=caller or fake_caller(GOOD_TABLE),
                                   lister=lister, **kw))
    return report, target


def test_a_good_tool_passes_cases_and_builtins_and_is_stopped():
    report, target = run()
    assert [r.name for r in report.results] == ["builtin_mcp_smoke", "platinum_maharashtra", "all_customers_paginated",
                                                "lower_case_tier_rejected", "builtin_schema_0", "builtin_schema_1",
                                                "builtin_fuzz"]
    assert report.passed, report.summary()
    assert report.summary() == "[run_tests count_customers v0.1.0] 7/7 passed"
    assert target.events[0] == "start" and target.events[-1] == "stop"
    assert target.events.count("reset") == 3 + 2 + 1  # before every case, example and the fuzz run


def test_static_findings_stop_the_run_before_anything_starts():
    report, target = run(slots={**SLOTS, "helpers": "def broken(:\n  pass"})
    assert not report.static_ok and report.results == [] and target.events == []
    assert report.summary().startswith("[run_tests count_customers v0.1.0] static checks failed · syntax")


def test_failures_are_normalised_into_the_summary():
    table = {**GOOD_TABLE, key({}): ok({"count": 50})}
    report, _ = run(caller=fake_caller(table))
    assert not report.passed
    assert "FAIL all_customers_paginated: expected count == 520, got 50" in report.summary()


def test_fuzz_flags_a_crash_but_not_an_error_envelope():
    table = {**GOOD_TABLE, key({"tier": ""}): err("internal_error", "KeyError: 'data'")}
    report, _ = run(caller=fake_caller(table))
    fuzz = next(r for r in report.results if r.name == "builtin_fuzz")
    assert not fuzz.passed and "input {'tier': ''} → error internal_error" in fuzz.message


def test_a_wrong_listing_fails_the_smoke_test():
    async def wrong(url):
        return [ToolListing(name="count_customers", params=["tier"])]

    report, _ = run(lister=wrong)
    smoke = report.results[0]
    assert smoke.name == "builtin_mcp_smoke" and not smoke.passed and "differ from the spec" in smoke.message


def test_a_tool_that_fails_to_start_is_one_failing_result():
    report, target = run(target=FakeTarget(start_error=BrokerError("start_failed", "ImportError: no module 'pandas'")))
    assert report.static_ok and [(r.name, r.passed) for r in report.results] == [("builtin_start", False)]
    assert "pandas" in report.results[0].message


def test_suite_timeout_fails_the_unfinished_cases_and_still_stops_the_tool():
    report, target = run(caller=fake_caller(GOOD_TABLE, delay=0.2), suite_timeout=0.3)
    assert not report.passed and target.events[-1] == "stop"
    assert any("suite timed out" in r.message for r in report.results)


def test_a_stalled_tool_stops_the_suite_after_two_timeouts_with_a_repair_hint():
    caller = fake_caller({}, default=err("timeout", "no answer within 60s"))
    report, target = run(caller=caller)
    assert not report.passed and target.events[-1] == "stop"
    assert len(caller.calls) == 2  # not one full call timeout per remaining case
    stalled = [r for r in report.results if not r.passed and "retry loop" in r.message]
    assert {r.name for r in stalled} >= {c.name for c in GOOD_CASES[1:]} | {"builtin_tool_stalled"}  # the first timeout is an ordinary failure


def test_a_single_timeout_does_not_stop_the_suite():
    answers = iter([err("timeout"), ok({"count": 13})] + [ok({"count": 520})] * 40)

    async def call(url, spec, args):
        return next(answers)

    report, _ = run(caller=call)
    assert not any(r.name == "builtin_tool_stalled" for r in report.results)


WRITE_SPEC = SPEC.model_copy(update={"endpoints_used": ["POST /refunds"]})


@pytest.mark.parametrize("changes,passed", [([{"refunds": 1}, {"refunds": 1}], True),
                                            ([{"refunds": 1}, {"refunds": 2}], False),
                                            ([], False)])
def test_idempotency_case_compares_once_with_twice(changes, passed):
    cases = [case({"kind": "idempotent"}, {"tier": "PLATINUM", "state": "MH"}, name="refund_twice")]
    report = asyncio.run(run_suite(WRITE_SPEC, SLOTS, cases, FakeTarget(changes=changes), caller=fake_caller(GOOD_TABLE),
                                   lister=good_listing))
    result = next(r for r in report.results if r.name == "refund_twice")
    assert result.passed is passed
    if not passed and changes:
        assert "refunds: 1 → 2" in result.message
    # write tools also get the built-in idempotency test
    assert any(r.name == "builtin_idempotency" for r in report.results)


# ---------------------------------------------------------------------- Docker: the real runner
docker_only = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


def real_suite(slots: dict[str, str]):
    from agentos.env import SimEnv, StagingHooks
    from agentos.sandbox import BrokerConfig, BrokerSuiteTarget, SandboxBroker

    async def go():
        async with SimEnv.local("staging") as env:
            hooks = StagingHooks(env)
            broker = SandboxBroker(BrokerConfig(image=os.getenv("AGENTOS_SANDBOX_IMAGE", "agentos/sandbox:dev"),
                                                expose_on_host=True),
                                   reset_staging=hooks.reset, staging_changes=hooks.changes)
            session = "runner" + os.urandom(3).hex()
            try:
                return await run_suite(SPEC, slots, GOOD_CASES, BrokerSuiteTarget(broker, session, via_host=True))
            finally:
                assert await broker.teardown(session) == []

    return asyncio.run(go())


@pytest.mark.docker
@docker_only
def test_known_good_tool_passes_against_staging():
    report = real_suite(SLOTS)
    assert report.passed, report.summary()


@pytest.mark.docker
@docker_only
@pytest.mark.parametrize("variant", sorted(BROKEN))
def test_broken_variants_fail_the_right_tests(variant):
    patch, must_fail = BROKEN[variant]
    report = real_suite({**SLOTS, **patch})
    failed = {r.name for r in report.results if not r.passed}
    assert must_fail <= failed, report.summary()


def test_table_changes_counts_added_removed_and_modified_rows():
    from agentos.env import table_changes

    before = {"refunds": {"r1": {"amount": 5}}, "orders": {"o1": {"status": "DELAYED"}, "o2": {"status": "OK"}}}
    after = {"refunds": {"r1": {"amount": 5}, "r2": {"amount": 7}}, "orders": {"o1": {"status": "REFUNDED"}},
             "tickets": {"t1": {}}}
    assert table_changes(before, after) == {"orders": 2, "refunds": 1, "tickets": 1}
    assert table_changes(before, before) == {}
