"""Prompt evaluation (TEAM.md I10): pure scorers, the builder loop on a fake Workbench, one opt-in live case."""

from __future__ import annotations

import asyncio
import json
import os
from uuid import uuid4

import pytest

from agentos.builder import FakeWorkbench, fail_report, pass_report
from agentos.events import Event, EventBus
from agentos.llm import FakeLLM, LLMResult, ModelsConfig
from agentos.schemas.tools import Diagnosis, FixStep, StaticFinding, TestCase
from experiments.prompt_eval import (
    ROOT,
    Sandbox,
    aggregate,
    eval_builder_tool,
    eval_debug_case,
    inline_defs,
    make_factory,
    score_diagnosis,
    score_sharpness,
    score_tests,
    summarize,
    validate_args,
    write_tests_schema,
)
from hidden.shopsim.prompt_eval import DEBUG_CASES, NOTES, REFERENCE_BY_TOOL
from hidden.shopsim.tools import CASES

SPEC = REFERENCE_BY_TOOL["count_customers"].spec  # writes nothing
WRITER = REFERENCE_BY_TOOL["compensate_late_orders"].spec  # POST /refunds
CASE_LIST = [TestCase.model_validate(c) for c in CASES["count_customers"]]


def reply(payload: object) -> LLMResult:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return LLMResult(text=text, model="fake", completion_tokens=7, finish_reason="stop")


def code(slot: str, content: str = "x = 1") -> LLMResult:
    """A builder reply: plain code in a fence, with some prose a small model might add (slot: for readability)."""
    return LLMResult(text=f"Here is the {slot} slot:\n```python\n{content}\n```\n", model="fake", finish_reason="stop")


def diagnosis(*steps: tuple[str, str]) -> LLMResult:
    return reply(Diagnosis(symptom="s", suspected_cause="c",
                           fix_plan=[FixStep(slot=s, change=c) for s, c in steps]).model_dump(mode="json"))


# ---------------------------------------------------------------------- pure scorers
def test_validate_args_names_and_types():
    assert validate_args({"tier": "GOLD"}, SPEC.input_schema) == []
    assert validate_args({"tier": 3}, SPEC.input_schema) == ["argument 'tier' should be string, got int"]
    assert validate_args({"colour": "x"}, SPEC.input_schema) == ["unknown argument 'colour'"]
    schema = {"properties": {"n": {"type": "integer"}}, "required": ["n"]}
    assert validate_args({"n": True}, schema)  # a bool is not an integer
    assert validate_args({}, schema) == []
    assert validate_args({}, schema, check_required=True) == ["missing required argument 'n'"]


def case(name: str, args: dict, expect: dict) -> dict:
    return {"name": name, "args": args, "expect": expect}


def test_score_tests_counts_valid_cases_and_idempotency():
    ok = {"kind": "ok"}
    text = json.dumps({"type": "write_tests", "tool": "compensate_late_orders", "cases": [
        case("one", {"city": "Pune"}, ok),
        case("two", {"city": "Pune", "min_delay_days": "six"}, ok),  # wrong type
        case("three", {"city": "Pune"}, {"kind": "idempotent"}),
        case("Bad Name", {"city": "Pune"}, ok),  # schema-invalid
        case("one", {"city": "Pune"}, ok),  # duplicate name
        case("five", {"city": "Pune"}, {"kind": "error", "code": "invalid_input"}),
    ]})
    metrics, valid = score_tests(WRITER, text)
    assert [c.name for c in valid] == ["one", "two", "three", "five"]
    assert metrics["cases"] == 6 and metrics["valid_cases"] == 4 and metrics["args_valid"] == 3
    assert metrics["has_idempotent"] and metrics["needs_idempotent"] and not metrics["parse_ok"]
    assert not metrics["fully_valid"]


def test_score_tests_fully_valid_and_missing_idempotent_case():
    cases = [case(f"c{i}", {"city": "Pune"}, {"kind": "ok"}) for i in range(3)]
    text = json.dumps({"type": "write_tests", "tool": "compensate_late_orders", "cases": cases})
    metrics, _ = score_tests(WRITER, text)
    assert metrics["parse_ok"] and not metrics["idempotent_ok"] and not metrics["fully_valid"]
    readonly = [case(f"c{i}", {"tier": "GOLD"}, {"kind": "ok"}) for i in range(3)]
    metrics, _ = score_tests(SPEC, json.dumps({"type": "write_tests", "tool": "count_customers", "cases": readonly}))
    assert metrics["fully_valid"] and metrics["idempotent_ok"]  # a read-only tool needs no idempotent case
    assert score_tests(SPEC, "not json")[0] == {**score_tests(SPEC, "[]")[0]} and not score_tests(SPEC, "{")[1]


def test_score_diagnosis():
    diag = Diagnosis(symptom="s", suspected_cause="Only the first page is read", fix_plan=[
        FixStep(slot="request_logic", change="Follow the cursor until has_more is false"),
        FixStep(slot="helpers", change="Relax the test expectation")])
    s = score_diagnosis(diag, {"request_logic"}, ["pagination", "CURSOR"])
    assert (s["parse_ok"], s["slot_hit"], s["cause_hit"], s["touches_tests_or_spec"]) == (True, True, True, True)
    s = score_diagnosis(diag, {"tool_body"}, ["state"])
    assert not s["slot_hit"] and not s["cause_hit"]
    clean = Diagnosis(symptom="s", suspected_cause="c", fix_plan=[FixStep(slot="tool_body", change="Be specific")])
    assert not score_diagnosis(clean, {"tool_body"}, ["x"])["touches_tests_or_spec"]  # "specific" is not "spec"
    assert score_diagnosis(None, {"tool_body"}, ["x"])["parse_ok"] is False


def test_score_sharpness_counts_only_cases_sound_on_the_good_tool():
    s = score_sharpness({"a", "b"}, {"v1": ["a"], "v2": ["z"], "v3": []})
    assert s["caught"] == {"v1": True, "v2": False, "v3": False}  # z fails on v2 but also fails on the good tool
    assert s["sharpness"] == pytest.approx(1 / 3)


def test_write_tests_schema_pins_the_tool_and_inlines_cleanly():
    tests = write_tests_schema("count_customers")
    assert tests["properties"]["tool"]["const"] == "count_customers"
    assert "$ref" not in json.dumps(inline_defs(tests)) and "$defs" not in inline_defs(tests)


def test_debug_cases_are_well_formed():
    for case_ in DEBUG_CASES:
        ref = REFERENCE_BY_TOOL[case_.tool]
        assert case_.tool in NOTES and set(case_.slots) <= {"imports_extra", "helpers", "auth_logic", "request_logic",
                                                            "tool_body"}
        assert case_.fix_slots and case_.cause_keywords and case_.slots != {k: ref.slots[k] for k in case_.slots}
    assert len({(c.tool, c.name) for c in DEBUG_CASES}) == len(DEBUG_CASES) == 6


# ---------------------------------------------------------------------- the builder loop, no Docker
AUTH = "def get_token():\n    return 't'\n\ndef renew_token():\n    return 't'"  # the slot contract
REQ = "def api_get(path, params):\n    return {}\n\ndef get_all(path, params):\n    return []"


def test_builder_loop_orders_slots_retries_findings_and_repairs_on_fix_plan_slots():
    def findings(tool, slot, content):
        return [StaticFinding(rule="syntax", message="invalid syntax", slot=slot, line=1)] if content == "BAD" else []

    wb = FakeWorkbench(test_reports={"count_customers": [fail_report("platinum_maharashtra", "expected count == 13, got 20"),
                                                         pass_report("a", "b", "c")]}, slot_findings=findings)
    llm = FakeLLM([
        code("helpers", "BAD"), code("helpers", "def pad(x):\n    return x"),
        code("auth_logic", AUTH), code("request_logic", REQ), code("tool_body"), reply({"imports": ["import re"]}),
        diagnosis(("request_logic", "Follow next_cursor"), ("tool_body", "Return a dict"), ("request_logic", "Wait on 429")),
        code("request_logic", REQ + "\n# follow next_cursor"), code("tool_body", "z = 3"),
    ])
    out = asyncio.run(eval_builder_tool(lambda: wb, lambda *_: llm, SPEC, NOTES["count_customers"], CASE_LIST,
                                        repairs=2))
    users = [c[0][1]["content"] for c in llm.calls]
    slots_asked = [u.split()[2] for u in users if u.startswith("Write the ")]
    assert slots_asked == ["helpers", "helpers", "auth_logic", "request_logic", "tool_body", "imports_extra",
                           "request_logic", "tool_body"]
    system_of_retry = llm.calls[1][0][0]["content"]
    assert "helpers line 1 syntax: invalid syntax" in system_of_retry  # LAST CHECK carries the findings
    assert "LAST CHECK: ok" in llm.calls[0][0][0]["content"]
    assert llm.calls[5][1]["properties"]["imports"]["items"]["enum"]  # the imports step is a grammar menu
    # debugger came after the six build calls, with the Diagnosis schema, then one call per distinct slot
    assert "fix_plan" in llm.calls[6][1]["properties"] and len(llm.calls) == 9
    repair_brief = llm.calls[7][0][0]["content"]
    assert "Repair: Follow next_cursor Wait on 429" in repair_brief and "expected count == 13, got 20" in repair_brief
    assert [r["passed"] for r in out["rounds"]] == [2, 3] and out["final_pass"] and not out["first_pass"]
    assert [s["slot"] for s in out["slots"]] == ["helpers", "auth_logic", "request_logic", "tool_body", "imports_extra"]
    assert out["slots"][0]["parse_ok"] and not out["slots"][0]["check_ok_first"] and out["slots"][0]["check_ok_final"]
    assert out["slots"][4]["parse_ok"] and out["slots"][4]["written"]
    assert out["diagnoses"][0]["fix_slots"] == ["request_logic", "tool_body", "request_logic"]
    assert wb.state("count_customers").version == "0.1.1" and wb.state("count_customers").repairs == 1
    assert not llm._replies


def test_builder_loop_a_parse_failure_leaves_the_slot_empty_and_stops_without_tool_body():
    wb = FakeWorkbench()
    llm = FakeLLM([code("helpers", ""), code("auth_logic", AUTH), code("request_logic", REQ),
                   LLMResult(text="", model="error", finish_reason="error: connection refused"), reply({"imports": []})])
    out = asyncio.run(eval_builder_tool(lambda: wb, lambda *_: llm, SPEC, NOTES["count_customers"], CASE_LIST,
                                        repairs=2))
    assert not out["slots"][3]["parse_ok"] and not out["slots"][3]["written"]  # tool_body
    assert out["rounds"][0]["total"] == 0 and "missing_slots" in out["rounds"][0]["error"]
    assert len(llm.calls) == 5  # nothing to debug: no repair round
    rates = aggregate({"builder": {"count_customers": out}})["builder"]
    assert rates["first_build_pass"] == 0 and rates["slot_parse"] == 0.8


def test_debug_case_scores_the_diagnosis_on_a_failing_report():
    wb = FakeWorkbench(test_reports={"count_customers": [fail_report("all_customers_paginated", "expected 520, got 50")]})
    llm = FakeLLM([diagnosis(("request_logic", "Follow the pagination cursor"))])
    ref = REFERENCE_BY_TOOL["count_customers"]
    out = asyncio.run(eval_debug_case(lambda: wb, lambda *_: llm, ref.spec, ref.slots, CASE_LIST, "no_pagination",
                                      {"request_logic": "pass"}, {"request_logic"}, ["pagination"]))
    assert out["slot_hit"] and out["cause_hit"] and out["parse_ok"] and out["report"]["failing"] == ["all_customers_paginated"]
    assert "all_customers_paginated: expected 520, got 50" in llm.calls[0][0][0]["content"]


def test_summary_renders_every_eval():
    builder = {"count_customers": {
        "slots": [{"slot": "tool_body", "parse_ok": True, "check_ok_first": True, "check_ok_final": True}] * 5,
        "rounds": [{"round": 0, "passed": 1, "total": 3, "all_passed": False}], "diagnoses": [], "first_pass": False,
        "final_pass": False, "completion_tokens": 10}}
    results = {"model": "m", "settings": {"checkpoint": "c", "temperature": 0, "seed": 42}, "leftovers": [],
               "evals": {"builder": builder}}
    results["rates"] = aggregate(results["evals"])
    text = summarize(results)
    assert "## builder" in text and "| count_customers | 5/5, 5/5 | 1/3 | 1/3 | 0 | 10 |" in text


# ---------------------------------------------------------------------- opt-in: real model and Docker
@pytest.mark.docker
@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1" or os.getenv("AGENTOS_RUN_LLM") != "1",
                    reason="set AGENTOS_RUN_DOCKER=1 and AGENTOS_RUN_LLM=1 (needs Docker and a local model)")
def test_debugger_eval_on_one_case_with_the_real_model_and_sandbox():
    config = ModelsConfig.load(ROOT / "config" / "models.yaml")
    events: list[Event] = []
    llm_for = make_factory(config, "builder-small", EventBus(uuid4(), events.append))
    case_ = DEBUG_CASES[0]
    ref = REFERENCE_BY_TOOL[case_.tool]

    async def run():
        sandbox = await Sandbox.launch()
        try:
            return await eval_debug_case(sandbox.workbench, llm_for, ref.spec, ref.slots, CASE_LIST, case_.name,
                                         case_.slots, case_.fix_slots, case_.cause_keywords)
        finally:
            assert await sandbox.close() == []

    out = asyncio.run(run())
    assert not out.get("invalid_case"), out  # the broken variant fails a reference case
    assert out["report"]["total"] > 0 and not out["report"]["all_passed"]
    assert [e.type for e in events] == ["llm.call"]  # the call went through LLMClient and the event bus


def test_code_action_takes_the_fenced_code_and_rejects_empty_cutoffs():
    from experiments.prompt_eval import code_action

    act = code_action(code("helpers", "def f():\n    return 1"), "count_customers", "helpers")
    assert act is not None and act.content == "def f():\n    return 1" and act.slot == "helpers"
    cut = LLMResult(text="```python\ndef f(", model="m", finish_reason="length")
    assert code_action(cut, "count_customers", "helpers").content == "def f("  # cut off: written, the checks report it
    assert code_action(LLMResult(text="", model="m", finish_reason="length"), "count_customers", "helpers") is None
