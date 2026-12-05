"""Prompt evaluation for the builder, test_writer and debugger subagents (TEAM.md I10).

Measures how well the local builder model does each role with the prompts in `agentos/subagents/prompting.py`,
so the prompts can be tuned with numbers. Generated code runs only in the Docker sandbox, against staging, through
the real SandboxWorkbench. The ground truth (research notes, broken variants) lives in `hidden/shopsim/`.

    uv run python -m experiments.prompt_eval --model builder-small --evals builder,test_writer,debugger \
        --repairs 2 --name baseline            # -> data/prompt_eval/builder-small/baseline/

Writes `results.json`, `events.jsonl` (every LLM call, through LLMClient and the event bus) and `summary.md`.
The model runs at temperature 0 and seed 42 (config/models.yaml), so a run is repeatable; the only
non-deterministic values in the outputs are durations.

The scorers (`validate_args`, `score_tests`, `score_diagnosis`, `score_sharpness`) are pure.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from agentos.builder.workbench import Workbench, WorkbenchError
from agentos.events import EventBus, JsonlSink
from agentos.limits import builder_config
from agentos.llm import CompletionClient, LLMError, LLMResult, ModelsConfig
from agentos.llm import LLMClient as _LLMClient
from agentos.schemas.actions import Phase, WriteCode, WriteTests
from agentos.schemas.results import ResearchNotes
from agentos.schemas.tools import (
    SLOT_NAMES,
    Diagnosis,
    SlotName,
    StaticFinding,
    TestCase,
    TestReport,
    ToolSpec,
)
from agentos.subagents.prompting import (
    BUILD_ORDER,
    SLOT_MAX_TOKENS,
    TEST_WRITER_MAX_TOKENS,
    builder_prompt,
    builder_step,
    contract_findings,
    debugger_prompt,
    extract_code,
    failures_block,
    imports_content,
    imports_schema,
    imports_step,
    test_writer_prompt,
)

ROOT = Path(__file__).resolve().parents[1]
EVALS = ("builder", "test_writer", "debugger")
TEST_WRITER_USER = "Write the tests now (one write_tests action)."
DEBUGGER_USER = "Diagnose the failure now."
REPAIR_BRIEF_WORDS = 80
# A fix that changes the tests or the spec (forbidden), not one that merely mentions them
# ("as the test expects sorted ids" is fine; "relax the test expectation" is not).
TOUCHES_TESTS = re.compile(r"\b(relax|loosen|chang|edit|updat|remov|delet|skip|lower|adjust|modif|rewrit)\w*\s+"
                           r"(the\s+|a\s+|this\s+|that\s+)?(tests?|spec|expect\w*|assertions?)\b", re.I)

ClientFactory = Callable[..., CompletionClient]  # (agent_id, max_tokens, repeat_penalty=None) -> client
WorkbenchFactory = Callable[[], Workbench]


# ====================================================================== pure scorers
_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "array": (list,),
    "object": (dict,), "null": (type(None),),
}


def _type_ok(value: Any, expected: str | list[str]) -> bool:
    names = [expected] if isinstance(expected, str) else expected
    for name in names:
        types = _TYPES.get(name)
        if types is None:
            return True
        if isinstance(value, bool) and name in ("integer", "number"):
            continue
        if isinstance(value, types):
            return True
    return False


def validate_args(args: Mapping[str, Any], input_schema: Mapping[str, Any], *, check_required: bool = False) -> list[str]:
    """Problems of one case's args against the tool's input_schema: unknown names and wrong basic types."""
    props: Mapping[str, Any] = input_schema.get("properties", {})
    problems = [f"unknown argument '{k}'" for k in args if k not in props]
    for name, value in args.items():
        declared = props.get(name, {}).get("type")
        if declared is not None and not _type_ok(value, declared):
            problems.append(f"argument '{name}' should be {declared}, got {type(value).__name__}")
    if check_required:
        problems += [f"missing required argument '{r}'" for r in input_schema.get("required", []) if r not in args]
    return problems


def tool_writes(spec: ToolSpec) -> bool:
    """True if the tool changes the app (a POST or PATCH other than logging in)."""
    return any(e.split()[0].upper() in ("POST", "PATCH", "PUT", "DELETE") and "/auth/" not in e
               for e in spec.endpoints_used)


def decode_json(text: str) -> Any | None:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def score_tests(spec: ToolSpec, text: str) -> tuple[dict[str, Any], list[TestCase]]:
    """Score one test_writer reply. Returns the metrics and the schema-valid cases (unique names)."""
    raw = decode_json(text)
    raw_cases = raw.get("cases") if isinstance(raw, dict) else None
    raw_cases = raw_cases if isinstance(raw_cases, list) else []
    try:
        WriteTests.model_validate(raw)
        parse_ok = True
    except ValidationError:
        parse_ok = False
    valid: list[TestCase] = []
    for item in raw_cases:
        try:
            case = TestCase.model_validate(item)
        except ValidationError:
            continue
        if case.name not in {c.name for c in valid}:
            valid.append(case)
    arg_problems: list[str] = []
    args_ok = 0
    for case in valid:
        found = validate_args(case.args, spec.input_schema, check_required=case.expect.kind != "error")
        arg_problems += [f"{case.name}: {p}" for p in found]
        args_ok += not found
    needs_idem = tool_writes(spec)
    has_idem = any(c.expect.kind == "idempotent" for c in valid)
    metrics = {
        "parse_ok": parse_ok, "cases": len(raw_cases), "valid_cases": len(valid),
        "valid_rate": len(valid) / len(raw_cases) if raw_cases else 0.0,
        "args_valid": args_ok, "args_problems": arg_problems[:10],
        "at_least_3_valid": len(valid) >= 3, "needs_idempotent": needs_idem, "has_idempotent": has_idem,
        "idempotent_ok": has_idem if needs_idem else True,
        "kinds": sorted({c.expect.kind for c in valid}),
        # the whole reply is usable: it parses, >= 3 cases, every case valid, args fit, idempotent case if needed
        "fully_valid": parse_ok and len(valid) >= 3 and len(valid) == len(raw_cases) and args_ok == len(valid)
        and (has_idem or not needs_idem),
    }
    return metrics, valid


def score_diagnosis(diag: Diagnosis | None, fix_slots: Iterable[str], cause_keywords: Iterable[str]) -> dict[str, Any]:
    """slot_hit: a fix_plan slot is one a correct fix touches. cause_hit: a keyword names the cause."""
    if diag is None:
        return {"parse_ok": False, "slot_hit": False, "cause_hit": False, "touches_tests_or_spec": False,
                "fix_slots": []}
    wanted = set(fix_slots)
    changes = " ".join(step.change for step in diag.fix_plan)
    text = f"{diag.suspected_cause} {changes}".lower()
    return {
        "parse_ok": True,
        "slot_hit": any(step.slot in wanted for step in diag.fix_plan),
        "cause_hit": any(k.lower() in text for k in cause_keywords),
        "touches_tests_or_spec": bool(TOUCHES_TESTS.search(changes)),
        "fix_slots": [step.slot for step in diag.fix_plan],
    }


def score_sharpness(sound: Iterable[str], failed_by_variant: Mapping[str, Iterable[str]]) -> dict[str, Any]:
    """A broken variant is caught if a case that passes on the known-good tool fails on the variant."""
    good = set(sound)
    caught = {v: sorted(good & set(failed)) for v, failed in failed_by_variant.items()}
    return {"caught": {v: bool(names) for v, names in caught.items()}, "caught_by": caught,
            "sharpness": sum(bool(n) for n in caught.values()) / len(caught) if caught else 0.0}


def _rate(num: float, den: float) -> float | None:
    return round(num / den, 3) if den else None


# ====================================================================== schemas for grammars
def write_tests_schema(tool: str) -> dict[str, Any]:
    schema = copy.deepcopy(WriteTests.model_json_schema())
    schema["properties"]["tool"] = {"type": "string", "const": tool}
    # 3-6 cases (test_writer.md). The cap also makes the 0.8B's "same case until the token cap" loop impossible.
    schema["properties"]["cases"] = {**schema["properties"]["cases"], "minItems": 3, "maxItems": 6}
    return schema


def inline_defs(schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve `$ref`s into the schema and drop `$defs` / `discriminator` (a fallback for grammar compilers)."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].rsplit("/", 1)[-1]]))
            return {k: walk(v) for k, v in node.items() if k not in ("$defs", "discriminator", "title")}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


# ====================================================================== LLM calls
async def ask(llm: CompletionClient, system: str, user: str, schema: dict[str, Any] | None, phase: Phase) -> LLMResult:
    """One call through LLMClient (every call is an `llm.call` event). A transport error is an empty reply."""
    try:
        return await llm.complete([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                  schema, phase=phase)
    except LLMError as exc:
        return LLMResult(text="", model="error", finish_reason=f"error: {exc}"[:200])


def call_info(res: LLMResult) -> dict[str, Any]:
    return {"finish_reason": res.finish_reason, "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens, "latency_ms": res.latency_ms}


def make_factory(config: ModelsConfig, key: str, events: EventBus) -> ClientFactory:
    """Clients on one model key; `max_tokens` overrides the budget of that client only."""

    def factory(agent_id: str, max_tokens: int | None = None, repeat_penalty: float | None = None) -> CompletionClient:
        cfg = config
        update: dict[str, Any] = {k: v for k, v in (("max_tokens", max_tokens), ("repeat_penalty", repeat_penalty))
                                  if v is not None}
        if update:
            cfg = ModelsConfig(models={**config.models, key: config.models[key].model_copy(update=update)})
        return _LLMClient(cfg, key, events=events, agent_id=agent_id)

    return factory


# ====================================================================== builder eval
def code_action(res: LLMResult, tool: str, slot: SlotName) -> WriteCode | None:
    """The harness builds the write_code action from a plain-code reply (the step fixes the slot).
    A transport error, or an empty reply cut off by the token cap, is a parse failure."""
    if res.model == "error" or (res.finish_reason == "length" and not extract_code(res.text).strip()):
        return None
    return WriteCode(type="write_code", tool=tool, slot=slot, content=extract_code(res.text))


def _words(text: str, limit: int) -> str:
    words = text.split()
    return " ".join(words[:limit])


async def write_slot_step(llm_for: ClientFactory, wb: Workbench, spec: ToolSpec, notes: ResearchNotes,
                          slot: SlotName, written: dict[str, str], *, brief: str = "",
                          last_check: list[StaticFinding] | None = None, phase: Phase = Phase.BUILD) -> dict[str, Any]:
    """One builder step: ask for the slot, write it, retry once with the findings if its check has any."""
    tool = spec.tool_name
    menu = slot == "imports_extra"  # a grammar-constrained choice, not free code (prompting.IMPORT_CHOICES)
    llm = llm_for(f"builder:{tool}:{slot}", SLOT_MAX_TOKENS[slot],
                  None if menu else builder_config().code_repeat_penalty)
    attempts: list[dict[str, Any]] = []
    findings = last_check
    final: list[StaticFinding] = []
    for _attempt in range(2):
        system = builder_prompt(spec, notes, written, last_check=findings, brief=brief)
        if menu:
            res = await ask(llm, system, imports_step(written), imports_schema(), phase)
        else:
            res = await ask(llm, system, builder_step(spec, slot), None, phase)  # plain code, no grammar
        info: dict[str, Any] = {**call_info(res), "parse_ok": False, "findings": [], "written": False}
        attempts.append(info)
        if menu:
            content = imports_content(res.text)
            action = None if content is None else WriteCode(type="write_code", tool=tool, slot=slot, content=content)
        else:
            action = code_action(res, tool, slot)
        if action is None:
            break  # a parse failure: the slot stays empty
        info["parse_ok"] = True
        if not action.content.strip():
            written[slot] = ""  # the slot says "nothing to add" (the Workbench rejects empty slots)
            info["empty"] = True
            final = []
            break
        try:
            check = await wb.write_slot(tool, slot, action.content)
        except WorkbenchError as exc:
            info["error"] = str(exc)[:200]
            break
        before = {k: v for k, v in written.items() if k != slot}
        written[slot] = action.content
        info["written"] = True
        own = [f for f in check.findings if f.slot in (None, slot)] + contract_findings(slot, action.content, before)
        info["findings"] = [f"{f.rule}: {f.message}"[:160] for f in own]
        final = own
        if not own:
            break
        findings = own  # retry once with the findings in LAST CHECK
    first = attempts[0]
    return {"slot": slot, "attempts": attempts, "parse_ok": first["parse_ok"],
            "check_ok_first": first["parse_ok"] and not first["findings"] and "error" not in first,
            "check_ok_final": attempts[-1]["parse_ok"] and not final and "error" not in attempts[-1],
            "written": any(a["written"] for a in attempts), "final_findings": final}


async def diagnose(llm_for: ClientFactory, agent: str, spec: ToolSpec, slots: Mapping[str, str], report: TestReport,
                   wb: Workbench, phase: Phase) -> tuple[Diagnosis | None, dict[str, Any]]:
    llm = llm_for(agent, None)
    system = debugger_prompt(spec, slots, report, history=wb.history(spec.tool_name))
    res = await ask(llm, system, DEBUGGER_USER, Diagnosis.model_json_schema(), phase)
    try:
        diag: Diagnosis | None = Diagnosis.model_validate_json(res.text)
    except ValidationError:
        diag = None
    return diag, call_info(res)


def repair_brief(changes: list[str], report: TestReport) -> str:
    fail_lines = failures_block(report).replace("\n", " ")
    return _words("Repair: " + " ".join(changes) + " Failures: " + fail_lines, REPAIR_BRIEF_WORDS)


async def run_tests_safe(wb: Workbench, tool: str) -> tuple[TestReport | None, str | None]:
    try:
        return await wb.run_tests(tool), None
    except WorkbenchError as exc:
        return None, str(exc)[:200]


def report_row(report: TestReport | None, error: str | None = None) -> dict[str, Any]:
    if report is None:
        return {"passed": 0, "total": 0, "all_passed": False, "static_ok": None, "error": error, "failing": []}
    row = {"passed": report.passed_count, "total": report.total, "all_passed": report.passed,
           "static_ok": report.static_ok, "error": error,
           "failing": [r.name for r in report.results if not r.passed][:8],
           "messages": [f"{r.name}: {r.message}"[:200] for r in report.results if not r.passed][:8]}
    if not report.static_ok:
        row["failing"] = [f.rule for f in report.static_findings][:8]
        row["messages"] = [f"{f.slot}:{f.line} {f.rule}: {f.message}"[:200] for f in report.static_findings][:8]
    return row


async def eval_builder_tool(make_wb: WorkbenchFactory, llm_for: ClientFactory, spec: ToolSpec, notes: ResearchNotes,
                            cases: list[TestCase], repairs: int) -> dict[str, Any]:
    wb = make_wb()
    tool = spec.tool_name
    await wb.write_spec(spec)
    written: dict[str, str] = {}
    steps = [await write_slot_step(llm_for, wb, spec, notes, slot, written) for slot in BUILD_ORDER]
    await wb.write_tests(tool, cases)
    report, error = await run_tests_safe(wb, tool)
    rounds = [{"round": 0, **report_row(report, error)}]
    latest = steps[-1]["final_findings"]
    repair_steps: list[dict[str, Any]] = []
    diagnoses: list[dict[str, Any]] = []
    for n in range(1, repairs + 1):
        if report is None or report.passed:
            break
        diag, info = await diagnose(llm_for, f"debugger:{tool}:{n}", spec, written, report, wb, Phase.REPAIR)
        diagnoses.append({"round": n, **info, "parse_ok": diag is not None,
                          "fix_slots": [s.slot for s in diag.fix_plan] if diag else []})
        if diag is None:
            break
        plan: dict[str, list[str]] = {}
        for step in diag.fix_plan:
            plan.setdefault(step.slot, []).append(step.change)
        wrote = False
        for slot, changes in plan.items():
            rec = await write_slot_step(llm_for, wb, spec, notes, slot, written, brief=repair_brief(changes, report),
                                        last_check=latest, phase=Phase.REPAIR)
            rec["round"] = n
            repair_steps.append(rec)
            latest = rec["final_findings"]
            wrote = wrote or rec["written"]
        if not wrote:
            rounds.append({"round": n, "skipped": "no slot was rewritten", **report_row(report)})
            break
        report, error = await run_tests_safe(wb, tool)
        rounds.append({"round": n, **report_row(report, error)})
    clean = [{k: v for k, v in s.items() if k != "final_findings"} for s in steps]
    clean_repairs = [{k: v for k, v in s.items() if k != "final_findings"} for s in repair_steps]
    calls = [a for s in [*steps, *repair_steps] for a in s["attempts"]]
    tokens = sum(a["completion_tokens"] or 0 for a in calls) + sum(d["completion_tokens"] or 0 for d in diagnoses)
    return {"tool": tool, "slots": clean, "rounds": rounds, "repair_steps": clean_repairs, "diagnoses": diagnoses,
            "first_pass": rounds[0]["all_passed"], "final_pass": rounds[-1]["all_passed"],
            "completion_tokens": tokens}


# ====================================================================== sandbox helper
class Sandbox:
    """One shared environment: staging app + broker. Launch once, `close()` in a finally."""

    def __init__(self, mgr: Any, env_id: str) -> None:
        self.mgr, self.env_id = mgr, env_id
        self.staging = mgr.broker(env_id, "staging", expose_on_host=True)

    @classmethod
    async def launch(cls) -> Sandbox:
        from agentos.env import DockerEnvManager
        from agentos.env.manager import AppRequest

        mgr = DockerEnvManager()
        status = await mgr.launch_app(AppRequest())
        if status.state != "APP_READY":
            await mgr.teardown(status.env_id)
            raise RuntimeError(f"app did not start: {status.error}")
        return cls(mgr, status.env_id)

    def workbench(self) -> Workbench:
        from agentos.builder.sandboxed import SandboxWorkbench

        return SandboxWorkbench(self.env_id, self.staging, via_host=True)

    async def run_cases(self, spec: ToolSpec, slots: Mapping[str, str], cases: list[TestCase]) -> TestReport:
        """Run cases on staging against these slots (no repair rules: a plain suite run)."""
        from agentos.builder.runner import run_suite
        from agentos.sandbox.target import BrokerSuiteTarget

        return await run_suite(spec, dict(slots), cases, BrokerSuiteTarget(self.staging, self.env_id, via_host=True))

    async def close(self) -> list[str]:
        return await self.mgr.teardown(self.env_id)


def case_results(report: TestReport) -> dict[str, bool]:
    return {r.name: r.passed for r in report.results if r.source == "case"}


# ====================================================================== test_writer eval
SuiteRunner = Callable[[ToolSpec, Mapping[str, str], list[TestCase]], Awaitable[TestReport]]


async def eval_test_writer_tool(run_cases: SuiteRunner, llm_for: ClientFactory, spec: ToolSpec, notes: ResearchNotes,
                                reference_slots: Mapping[str, str], variants: Mapping[str, Mapping[str, str]]
                                ) -> dict[str, Any]:
    tool = spec.tool_name
    llm = llm_for(f"test_writer:{tool}", TEST_WRITER_MAX_TOKENS)
    system = test_writer_prompt(spec, notes)
    schema, variant = write_tests_schema(tool), "raw"
    res = await ask(llm, system, TEST_WRITER_USER, schema, Phase.TEST)
    if not res.text and (res.finish_reason or "").startswith("error"):  # the grammar was rejected: inline the $defs
        schema, variant = inline_defs(schema), "inlined"
        res = await ask(llm, system, TEST_WRITER_USER, schema, Phase.TEST)
    metrics, cases = score_tests(spec, res.text)
    out: dict[str, Any] = {"tool": tool, "schema": variant, **call_info(res), **metrics,
                           "cases_written": [c.model_dump(mode="json") for c in cases]}
    if not cases:
        return {**out, "soundness": None, "sound_cases": [], "sharpness": None}
    good = case_results(await run_cases(spec, reference_slots, cases))
    sound = [n for n, ok in good.items() if ok]
    out |= {"soundness": _rate(len(sound), len(cases)), "sound_cases": sound,
            "false_alarms": [n for n, ok in good.items() if not ok], "sharpness": None}
    if variants:
        failed: dict[str, list[str]] = {}
        for name, overrides in variants.items():
            res_v = case_results(await run_cases(spec, {**reference_slots, **overrides}, cases))
            failed[name] = [n for n, ok in res_v.items() if not ok]
        out |= score_sharpness(sound, failed)
    return out


# ====================================================================== debugger eval
async def eval_debug_case(make_wb: WorkbenchFactory, llm_for: ClientFactory, spec: ToolSpec,
                          reference_slots: Mapping[str, str], reference_cases: list[TestCase], name: str,
                          overrides: Mapping[str, str], fix_slots: Iterable[str], keywords: Iterable[str]
                          ) -> dict[str, Any]:
    tool = spec.tool_name
    slots = {**reference_slots, **overrides}
    wb = make_wb()
    await wb.write_spec(spec)
    for slot in SLOT_NAMES:
        if slot in slots:
            await wb.write_slot(tool, slot, slots[slot])
    await wb.write_tests(tool, reference_cases)
    report, error = await run_tests_safe(wb, tool)
    row: dict[str, Any] = {"tool": tool, "case": name, "report": report_row(report, error)}
    if report is None or report.passed:
        return {**row, "invalid_case": True, **score_diagnosis(None, fix_slots, keywords)}
    diag, info = await diagnose(llm_for, f"debugger:{tool}:{name}", spec, slots, report, wb, Phase.REPAIR)
    return {**row, **info, **score_diagnosis(diag, fix_slots, keywords),
            "diagnosis": diag.model_dump(mode="json") if diag else None}


# ====================================================================== aggregation and summary
def aggregate(results: Mapping[str, Any]) -> dict[str, Any]:
    rates: dict[str, Any] = {}
    b = list(results.get("builder", {}).values())
    if b:
        steps = [s for t in b for s in t["slots"]]
        rates["builder"] = {
            "tools": len(b),
            "first_build_pass": _rate(sum(t["first_pass"] for t in b), len(b)),
            "pass_after_repair": _rate(sum(t["final_pass"] for t in b), len(b)),
            "slot_parse": _rate(sum(s["parse_ok"] for s in steps), len(steps)),
            "slot_check_ok": _rate(sum(s["check_ok_first"] for s in steps), len(steps)),
            "slot_check_ok_after_retry": _rate(sum(s["check_ok_final"] for s in steps), len(steps)),
        }
    t = list(results.get("test_writer", {}).values())
    if t:
        sound = [x["soundness"] for x in t if x["soundness"] is not None]
        sharp = [x["sharpness"] for x in t if x.get("sharpness") is not None]
        rates["test_writer"] = {
            "tools": len(t), "valid": _rate(sum(x["fully_valid"] for x in t), len(t)),
            "case_valid": _rate(sum(x["valid_cases"] for x in t), sum(x["cases"] for x in t)),
            "soundness": _rate(sum(sound), len(sound)), "sharpness": _rate(sum(sharp), len(sharp)),
        }
    d = list(results.get("debugger", {}).values())
    if d:
        rates["debugger"] = {
            "cases": len(d), "parse": _rate(sum(x["parse_ok"] for x in d), len(d)),
            "slot_hit": _rate(sum(x["slot_hit"] for x in d), len(d)),
            "cause_hit": _rate(sum(x["cause_hit"] for x in d), len(d)),
            "touches_tests_or_spec": _rate(sum(x["touches_tests_or_spec"] for x in d), len(d)),
        }
    return rates


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v * 100:.0f}%"


def _yn(v: bool | None) -> str:
    return "-" if v is None else ("yes" if v else "no")


def summarize(results: Mapping[str, Any]) -> str:
    rates = results["rates"]
    cfg = results["settings"]
    lines = [f"# Prompt eval: {results['model']} ({cfg['checkpoint']}, temp {cfg['temperature']}, seed {cfg['seed']})", ""]
    if b := results["evals"].get("builder"):
        lines += ["## builder", "",
                  "| tool | slots parse/check | first build | after repair | repairs | tokens |", "|---|---|---|---|---|---|"]
        for tool, t in b.items():
            parse = sum(s["parse_ok"] for s in t["slots"])
            ok = sum(s["check_ok_first"] for s in t["slots"])
            first, last = t["rounds"][0], t["rounds"][-1]
            lines.append(f"| {tool} | {parse}/5, {ok}/5 | {first['passed']}/{first['total']} | "
                         f"{last['passed']}/{last['total']} | {len(t['rounds']) - 1} | {t['completion_tokens']} |")
        r = rates["builder"]
        lines += ["", f"first-build pass {_pct(r['first_build_pass'])}, pass after repair {_pct(r['pass_after_repair'])}, "
                      f"slot parse {_pct(r['slot_parse'])}, slot check-ok {_pct(r['slot_check_ok'])} "
                      f"({_pct(r['slot_check_ok_after_retry'])} after the retry)", ""]
        fix = [f"{tool}: " + " > ".join(",".join(d["fix_slots"]) or "-" for d in t["diagnoses"])
               for tool, t in b.items() if t["diagnoses"]]
        if fix:
            lines += ["Debugger fix_plan slots per repair round: " + "; ".join(fix), ""]
    if t_ := results["evals"].get("test_writer"):
        lines += ["## test_writer", "",
                  "| tool | parse | cases (valid) | args ok | idempotent | soundness | sharpness |", "|---|---|---|---|---|---|---|"]
        for tool, x in t_.items():
            idem = _yn(x["has_idempotent"]) if x["needs_idempotent"] else "n/a"
            lines.append(f"| {tool} | {_yn(x['parse_ok'])} | {x['cases']} ({x['valid_cases']}) | "
                         f"{x['args_valid']}/{x['valid_cases']} | {idem} | {_pct(x['soundness'])} | {_pct(x['sharpness'])} |")
        r = rates["test_writer"]
        lines += ["", f"fully valid {_pct(r['valid'])}, case valid {_pct(r['case_valid'])}, soundness {_pct(r['soundness'])}, "
                      f"sharpness {_pct(r['sharpness'])}", ""]
    if d_ := results["evals"].get("debugger"):
        lines += ["## debugger", "", "| case | fails | parse | slot_hit | cause_hit | tests/spec | fix slots |",
                  "|---|---|---|---|---|---|---|"]
        for key, x in d_.items():
            rep = x["report"]
            lines.append(f"| {key} | {rep['total'] - rep['passed']}/{rep['total']} | {_yn(x['parse_ok'])} | "
                         f"{_yn(x['slot_hit'])} | {_yn(x['cause_hit'])} | {_yn(x['touches_tests_or_spec'])} | "
                         f"{','.join(x['fix_slots']) or '-'} |")
        r = rates["debugger"]
        lines += ["", f"parse {_pct(r['parse'])}, slot_hit {_pct(r['slot_hit'])}, cause_hit {_pct(r['cause_hit'])}, "
                      f"suggests changing tests/spec {_pct(r['touches_tests_or_spec'])}", ""]
    lines.append(f"leftover containers after teardown: {results['leftovers'] or 'none'}")
    return "\n".join(lines) + "\n"


# ====================================================================== orchestration
async def run_evals(*, evals: list[str], tools: list[str] | None, repairs: int, sandbox: Sandbox,
                    llm_for: ClientFactory) -> tuple[dict[str, Any], dict[str, float]]:
    from hidden.shopsim.prompt_eval import DEBUG_CASES, NOTES, REFERENCE_BY_TOOL
    from hidden.shopsim.tools import BROKEN, CASES

    names = [t for t in NOTES if tools is None or t in tools]
    out: dict[str, Any] = {}
    seconds: dict[str, float] = {}

    def ref_cases(tool: str) -> list[TestCase]:
        raw = CASES["count_customers"] if tool == "count_customers" else REFERENCE_BY_TOOL[tool].cases
        return [TestCase.model_validate(c) for c in raw]

    if "builder" in evals:
        started, out["builder"] = time.perf_counter(), {}
        for tool in names:
            ref = REFERENCE_BY_TOOL[tool]
            out["builder"][tool] = await eval_builder_tool(sandbox.workbench, llm_for, ref.spec, NOTES[tool],
                                                           ref_cases(tool), repairs)
        seconds["builder"] = round(time.perf_counter() - started, 1)
    if "test_writer" in evals:
        started, out["test_writer"] = time.perf_counter(), {}
        for tool in names:
            ref = REFERENCE_BY_TOOL[tool]
            variants = {n: ov for n, (ov, _) in BROKEN.items()} if tool == "count_customers" else {}
            out["test_writer"][tool] = await eval_test_writer_tool(sandbox.run_cases, llm_for, ref.spec, NOTES[tool],
                                                                   ref.slots, variants)
        seconds["test_writer"] = round(time.perf_counter() - started, 1)
    if "debugger" in evals:
        started, out["debugger"] = time.perf_counter(), {}
        for case in DEBUG_CASES:
            if tools is not None and case.tool not in tools:
                continue
            ref = REFERENCE_BY_TOOL[case.tool]
            out["debugger"][f"{case.tool}/{case.name}"] = await eval_debug_case(
                sandbox.workbench, llm_for, ref.spec, ref.slots, ref_cases(case.tool), case.name, case.slots,
                case.fix_slots, case.cause_keywords)
        seconds["debugger"] = round(time.perf_counter() - started, 1)
    return out, seconds


async def verify_debug_cases(sandbox: Sandbox) -> dict[str, dict[str, Any]]:
    """Each broken variant must fail at least one reference case (and the unbroken tool must pass them all)."""
    from hidden.shopsim.prompt_eval import DEBUG_CASES, REFERENCE_BY_TOOL
    from hidden.shopsim.tools import CASES

    out: dict[str, dict[str, Any]] = {}
    for case in DEBUG_CASES:
        ref = REFERENCE_BY_TOOL[case.tool]
        raw = CASES["count_customers"] if case.tool == "count_customers" else ref.cases
        cases = [TestCase.model_validate(c) for c in raw]
        report = await sandbox.run_cases(ref.spec, {**ref.slots, **case.slots}, cases)
        out[f"{case.tool}/{case.name}"] = {"failing": [r.name for r in report.results if not r.passed],
                                           "case_failures": [n for n, ok in case_results(report).items() if not ok]}
    return out


async def main_async(args: argparse.Namespace) -> Path:
    config = ModelsConfig.load(ROOT / "config" / "models.yaml")
    settings = config.models[args.model]
    out_dir = Path(args.out) if args.out else ROOT / "data" / "prompt_eval" / args.model / args.name
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "events.jsonl").unlink(missing_ok=True)
    events = EventBus(uuid4(), JsonlSink(out_dir / "events.jsonl"))
    llm_for = make_factory(config, args.model, events)
    evals = [e for e in args.evals.split(",") if e]
    unknown = set(evals) - set(EVALS)
    if unknown:
        raise SystemExit(f"unknown evals {sorted(unknown)}; choose from {EVALS}")
    tools = [t for t in args.tools.split(",") if t] if args.tools else None

    sandbox = await Sandbox.launch()
    results: dict[str, Any] = {}
    try:
        started = time.perf_counter()
        evals_out, seconds = await run_evals(evals=evals, tools=tools, repairs=args.repairs, sandbox=sandbox,
                                             llm_for=llm_for)
        seconds["total"] = round(time.perf_counter() - started, 1)
    finally:
        leftovers = await sandbox.close()
    results = {"model": args.model, "evals_run": evals, "repairs": args.repairs,
               "settings": {"checkpoint": settings.checkpoint, "temperature": settings.temperature,
                            "seed": settings.seed, "max_tokens": settings.max_tokens,
                            "slot_max_tokens": SLOT_MAX_TOKENS},
               "evals": evals_out, "leftovers": leftovers, "durations_s": seconds}
    results["rates"] = aggregate(evals_out)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "summary.md").write_text(summarize(results), encoding="utf-8")
    return out_dir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default="builder-small", help="a key of config/models.yaml")
    parser.add_argument("--evals", default=",".join(EVALS))
    parser.add_argument("--tools", default="", help="comma separated tool names (default: all with notes)")
    parser.add_argument("--repairs", type=int, default=2)
    parser.add_argument("--name", default="latest")
    parser.add_argument("--out", default="", help="output directory (default data/prompt_eval/<model>/<name>)")
    out_dir = asyncio.run(main_async(parser.parse_args(argv)))
    print((out_dir / "summary.md").read_text(encoding="utf-8"))
    print(f"wrote {out_dir}")


if __name__ == "__main__":
    main()
