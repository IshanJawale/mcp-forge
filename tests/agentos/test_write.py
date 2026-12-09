"""Exercise the write lifecycle with the team's Workbench contract and scripted replies."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from agentos.builder.fake import FakeWorkbench, fail_report, pass_report
from agentos.events import EventBus
from agentos.harness.context import ContextLimits, write_messages
from agentos.harness.write import ActionObjective, WriteBudget, WriteHarness
from agentos.llm import FakeLLM, LLMClient, LLMResult, ModelsConfig
from agentos.rag.corrections import EvidenceLog, check_correction
from agentos.rag.fake import FakeDocs
from agentos.rag.index import Chunk
from agentos.registry import Registry
from agentos.schemas.actions import Phase, parse_write_action, write_action_schema
from agentos.schemas.tools import ToolError

TOOL = "refund_delayed"
OBJECTIVE = ActionObjective(id="shopsim-delay-compensation", task="Compensate eligible late deliveries.")
PROBE = {"type": "api_probe", "path": "/refunds", "params": {}}
TESTS = [
    {"name": "eligible", "args": {}, "expect": {"kind": "ok"}},
    {"name": "repeatable", "args": {}, "expect": {"kind": "idempotent"}},
    {"name": "count_all", "args": {}, "expect": {"kind": "count", "path": "refunded", "op": ">=", "value": 2}},
]


class PublicProbe:
    async def get(self, path: str, params: dict[str, str]) -> dict:
        assert path == "/refunds"
        return {"status": 200, "items_on_page": 2, "has_more": False}


def build_actions():
    return [
        {"type": "search_docs", "query": "refunds and idempotency"},
        PROBE,
        {"type": "start_spec"},
        {"type": "write_spec", "spec": {
            "tool_name": TOOL, "server_name": "shopsim", "description": "Refund delayed orders",
            "input_schema": {"type": "object"}, "output_schema": {"type": "object"},
            "endpoints_used": ["POST /refunds"], "examples": [
                {"description": "First call", "args": {}}, {"description": "Repeat call", "args": {}},
            ],
        }},
        {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 1}"},
        {"type": "write_tests", "tool": TOOL, "cases": TESTS},
        {"type": "start_tests"},
        {"type": "run_tests", "tool": TOOL},
    ]


def run_script(actions, workbench, **kwargs):
    events = []
    model = FakeLLM(LLMResult(text=json.dumps(action), model="script", completion_tokens=1) for action in actions)
    outcome = asyncio.run(WriteHarness(
        model, FakeDocs(), PublicProbe(), workbench, EventBus(uuid4(), events.append), **kwargs,
    ).run(OBJECTIVE))
    return outcome, events


def test_failed_test_requires_a_code_repair_before_execution(tmp_path):
    registry = Registry(tmp_path / "tools.sqlite")
    wb = FakeWorkbench(
        test_reports={TOOL: [
            fail_report("count_all", "expected 2, got 1", passing=("eligible", "repeatable")),
            pass_report("eligible", "repeatable", "count_all"),
        ]},
        call_results={TOOL: [{"refunded": 2}]},
    )
    outcome, events = run_script([
        *build_actions(),
        {"type": "start_tests"},
        {"type": "write_tests", "tool": TOOL, "cases": TESTS[:2]},
        {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 2}"},
        {"type": "start_tests"},
        {"type": "run_tests", "tool": TOOL},
        {"type": "register_tool", "tool": TOOL},
        {"type": "call_tool", "tool": TOOL, "args": {}},
        PROBE,
        {"type": "submit", "summary": "Compensation complete", "self_check": "Checked refund records"},
    ], wb, registry=registry, model_name="script")
    assert outcome.status == "submitted"
    assert outcome.tools_built == [f"{TOOL}@0.1.1"]
    assert wb.calls == [(TOOL, {}, "live")]
    reports = [event.payload for event in events if event.type == "tool.test_run"]
    assert [r["passed"] for r in reports] == [False, True]
    assert [r["version"] for r in reports] == ["0.1.0", "0.1.1"]
    assert registry.versions(TOOL) == ["0.1.0", "0.1.1"]
    assert registry.lifecycle(TOOL, "0.1.0") == "TESTED"
    assert registry.lifecycle(TOOL, "0.1.1") == "REGISTERED"
    revision = registry.get(TOOL, "0.1.1")
    assert revision is not None and revision.model == "script"
    assert revision.event_ids[-1] == next(e.event_id for e in events if e.payload == reports[1])
    assert [[case["name"] for case in r["results"]] for r in reports] == [
        ["eligible", "repeatable", "count_all"],
        ["eligible", "repeatable", "count_all"],
    ]
    assert [event.phase for event in events if event.type == "phase.changed"] == [
        "SPEC", "BUILD", "TEST", "REPAIR", "TEST", "REGISTER", "EXECUTE", "SELF_CHECK", "SUBMIT",
    ]
    assert len([event for event in events if event.type == "action.rejected"]) == 2
    assert events[-1].type == "run.submitted"


def test_failed_live_call_is_reported_without_automatic_retry():
    wb = FakeWorkbench(call_results={TOOL: [ToolError(code="timeout", message="Outcome uncertain")]})
    outcome, events = run_script([
        *build_actions(),
        {"type": "register_tool", "tool": TOOL},
        {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "call_tool", "tool": TOOL, "args": {}},
    ], wb)
    assert outcome.status == "gave_up"
    assert wb.calls == [(TOOL, {}, "live")]
    assert not any(event.type == "run.submitted" for event in events)
    assert "timeout" in outcome.summary


def test_repairs_can_retest_the_same_tool_until_the_repair_budget_is_exhausted():
    wb = FakeWorkbench(test_reports={TOOL: [fail_report("count_all", "Pagination incomplete")]})
    patches = [
        action
        for revision in range(2, 5)
        for action in [
            {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": f"return {{'refunded': {revision}}}"},
            {"type": "start_tests"},
            {"type": "run_tests", "tool": TOOL},
        ]
    ]
    outcome, events = run_script([*build_actions(), *patches], wb, budget=WriteBudget(repairs=3))
    assert outcome.status == "budget_exhausted"
    assert "Repair budget exhausted" in outcome.summary
    assert wb.calls == []
    assert [event.payload["version"] for event in events if event.type == "tool.test_run"] == [
        "0.1.0", "0.1.1", "0.1.2", "0.1.3",
    ]


@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_LLM") != "1", reason="requires a running local llama-server")
@pytest.mark.parametrize(("phase", "example"), [
    (Phase.RESEARCH, {"type": "start_spec"}),
    (Phase.SPEC, {"type": "note", "text": "Review refund docs.", "sources": []}),
    (Phase.BUILD, {"type": "start_tests"}),
    (Phase.TEST, {"type": "run_tests", "tool": TOOL}),
    (Phase.REPAIR, {"type": "start_tests"}),
    (Phase.REGISTER, {"type": "register_tool", "tool": TOOL}),
    (Phase.EXECUTE, {"type": "call_tool", "tool": TOOL, "args": {}}),
    (Phase.SELF_CHECK, PROBE),
    (Phase.SUBMIT, {"type": "submit", "summary": "Done", "self_check": "Checked refunds"}),
])
def test_local_model_emits_schema_valid_write_actions(phase, example):
    root = Path(__file__).resolve().parents[2]
    config = ModelsConfig.load(root / "config/models.yaml")
    events = []
    model = LLMClient(config, "builder-small", events=EventBus(uuid4(), events.append))
    result = asyncio.run(model.complete(
        [{"role": "user", "content": f"Output this JSON action: {json.dumps(example)}"}],
        write_action_schema(phase),
        phase=phase,
    ))
    assert parse_write_action(result.text, phase)


def test_write_context_limits_each_section_and_prioritizes_verified_corrections():
    chunk = Chunk(chunk_id="refunds#list", page="refunds", heading="Refunds", kind="endpoint",
                  text="é" * 500, correction="Use refund_reason")
    messages = write_messages(
        ContextLimits(system=2, task=2, knowledge=30, recent=5),
        system="é" * 500, task="long objective",
        knowledge=[chunk], artifacts=[], memory=[], recent=["Latest error", "Old error"], attempts=[],
    )
    assert len(messages[0]["content"].encode()) <= 6
    prompt = messages[1]["content"]
    assert len(prompt.splitlines()[0].encode()) <= 6
    assert prompt.index("Verified correction") < prompt.index("(Refunds)")
    assert "Use refund_reason" in prompt
    assert "Latest error" in prompt
    assert "Old error" not in prompt


def test_write_research_only_logs_corrections_with_session_evidence():
    events = []
    evidence = EvidenceLog(events.append)
    docs = FakeDocs(evidence_check=lambda _, observed, refs: check_correction(
        "Docs list old_count.", "old_count", observed, refs, evidence.get,
    )[0])
    chunk_id = docs.chunks[0].chunk_id
    proposal = {"type": "propose_doc_correction", "chunk_id": chunk_id,
                "claim": "old_count", "observed": "items_on_page"}
    actions = [
        PROBE,
        {**proposal, "evidence": ["event:99"]},
        {**proposal, "evidence": ["event:3"]},
        {"type": "give_up", "reason": "Finished checking corrections."},
    ]
    model = FakeLLM(LLMResult(text=json.dumps(action), model="script", completion_tokens=1) for action in actions)
    harness = WriteHarness(model, docs, PublicProbe(), FakeWorkbench(), EventBus(uuid4(), evidence),
                           WriteBudget(steps=4))
    assert asyncio.run(harness.run(OBJECTIVE)).status == "gave_up"
    assert [event.type for event in events].count("doc.correction_accepted") == 1
    assert any(event.type == "action.rejected" for event in events)
    assert docs.read(chunk_id).correction == "Docs say: old_count. Observed: items_on_page."


def test_write_cli_requires_a_session_broker(tmp_path, monkeypatch, capsys):
    from agentos.__main__ import main

    monkeypatch.delenv("AGENTOS_BROKER_URL", raising=False)
    monkeypatch.delenv("AGENTOS_SESSION", raising=False)
    monkeypatch.setattr("sys.argv", ["agentos", "run", "--objective", OBJECTIVE.id, "--log-dir", str(tmp_path)])
    with pytest.raises(SystemExit, match="2"):
        main()
    assert "Write objectives require the isolated session broker" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_controller_requires_a_docs_lookup_before_repairing_an_api_mismatch():
    wb = FakeWorkbench(test_reports={TOOL: [
        fail_report("count_all", "unknown parameter: refund reason"),
        pass_report("eligible", "repeatable", "count_all"),
    ]})
    patch = {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 2}"}
    _, events = run_script([
        *build_actions(), patch,
        {"type": "search_docs", "query": "refunds and idempotency"}, patch,
        {"type": "start_tests"}, {"type": "run_tests", "tool": TOOL},
    ], wb)
    choices = [e.payload["choice"] for e in events if e.type == "decision.made" and e.payload["decision"] == "D3"]
    assert choices == ["re_research"]
    assert any("Retrieve documentation" in e.payload["reason"] for e in events if e.type == "action.rejected")
    assert [report.version for report in wb.history(TOOL)] == ["0.1.0", "0.1.1"]


def test_decision_model_can_stop_before_live_execution_at_a_checkpoint():
    class StopDecider:
        async def decide(self, state, decision_id, options):
            from agentos.controller import Decision

            assert decision_id == "D4"
            assert state.steps_used == 10 and options == ("continue", "give_up")
            return Decision(decision="give_up", confidence=0.9, reason="No useful research remains")

    actions = [{"type": "note", "text": f"Research note {step}", "sources": []} for step in range(10)]
    wb = FakeWorkbench()
    outcome, events = run_script(actions, wb, budget=WriteBudget(steps=20), decider=StopDecider())
    assert outcome.status == "gave_up"
    assert outcome.summary == "No useful research remains"
    assert wb.calls == []
    assert any(e.type == "decision.made" and e.payload["choice"] == "give_up" for e in events)


def test_write_lead_waits_for_scope_results_before_leaving_research():
    actions = [
        {"type": "search_docs", "query": "refunds and idempotency"},
        PROBE,
        {"type": "spawn_subagents", "tasks": [{
            "archetype": "researcher", "scope": "docs:orders", "brief": "Check orders", "budget_steps": 5,
        }]},
        {"type": "start_spec"},
        {"type": "wait_subagents", "ids": ["researcher-1"]},
        {"type": "start_spec"},
    ]
    responses = [LLMResult(text=json.dumps(action), model="script", completion_tokens=1) for action in actions]
    child = FakeLLM([LLMResult(text='{"type":"give_up","reason":"No further evidence"}',
                               model="researcher", completion_tokens=1)])
    lead = FakeLLM(responses)
    events = []
    harness = WriteHarness(lead, FakeDocs(), PublicProbe(), FakeWorkbench(), EventBus(uuid4(), events.append),
                           research_model_for=lambda _: child)
    asyncio.run(harness.run(OBJECTIVE))

    decisions = [event.payload for event in events if event.type == "decision.made"]
    assert decisions[0]["decision_id"] == "D1" and decisions[0]["choice"] == "research_k(1)"
    assert decisions[-1]["next"] == "SPEC" and decisions[-1]["state"]["open_subagents"] == 0
    assert decisions[-1]["state"]["steps_used"] == 7
    assert any("outstanding researchers" in e.payload["reason"] for e in events if e.type == "action.rejected")
    assert "Partial research from researcher-1" not in lead.calls[4][0][1]["content"]
    assert "Partial research from researcher-1" in lead.calls[5][0][1]["content"]


def test_builder_and_test_writer_collect_disjoint_artifacts_in_parallel():
    lead = build_actions()
    scope = f"tool:{TOOL}"
    actions = [
        *lead[:4],
        {"type": "spawn_subagents", "tasks": [
            {"archetype": "builder", "scope": scope, "budget_steps": 2, "brief": "Write the tool."},
            {"archetype": "test_writer", "scope": scope, "budget_steps": 2, "brief": "Write tests from the tool spec."},
        ]},
        {"type": "wait_subagents", "ids": ["builder-1", "test_writer-2"]},
        {"type": "start_tests", },
        {"type": "run_tests", "tool": TOOL},
        {"type": "register_tool", "tool": TOOL},
        {"type": "call_tool", "tool": TOOL, "args": {}},
        PROBE, {"type": "submit", "summary": "Complete", "self_check": "Checked refunds"},
    ]
    code = "return {'refunded': 2}"

    def fenced(source: str) -> LLMResult:  # the builder replies with plain code per slot (I10)
        return LLMResult(text=f"```python\n{source}\n```", model="builder", completion_tokens=10, finish_reason="stop")

    builder = FakeLLM([
        fenced("def _clean(value):\n    return value"),                                               # helpers
        fenced("def get_token():\n    return API_KEY\n\ndef renew_token():\n    return API_KEY"),  # auth_logic
        fenced("def api_get(path, params):\n    return {}\n\ndef get_all(path, params):\n    return []\n\n"
               "def api_write(method, path, body):\n    return {}"),                                  # request_logic
        fenced(code),                                                                                 # tool_body
        LLMResult(text=json.dumps({"imports": []}), model="builder", completion_tokens=3),           # imports_extra
    ])
    writer = FakeLLM([LLMResult(text=json.dumps({"tool": TOOL, "cases": TESTS}), model="writer", completion_tokens=10)])
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                        call_results={TOOL: [{"refunded": 2}]})
    outcome, events = run_script(actions, wb, research_model_for={"builder-1": builder, "test_writer-2": writer}.__getitem__)
    assert outcome.status == "submitted"
    assert wb.calls == [(TOOL, {}, "live")]
    assert code not in writer.calls[0][0][-1]["content"]
    assert any(event.type == "tool.code_written" and event.payload["content"] == code for event in events)
    assert any(event.type == "tool.tests_written" for event in events)


def test_debugger_cites_staging_evidence_before_the_lead_repairs():
    class Debugger:
        async def complete(self, messages, schema, *, phase):
            payload = json.loads(messages[-1]["content"].split("Input: ", 1)[1])
            assert "expected 2" in payload["failure"]
            return LLMResult(text=json.dumps({
                "symptom": "Undercount", "suspected_cause": "One result is skipped",
                "evidence": [payload["evidence"]], "doc_query": "refund pagination",
                "fix_plan": [{"slot": "tool_body", "change": "Count all eligible refunds"}],
            }), model="debugger", completion_tokens=10)

    wb = FakeWorkbench(test_reports={TOOL: [fail_report("count_all", "expected 2, got 1")]})
    actions = [
        *build_actions(),
        {"type": "spawn_subagents", "tasks": [{"archetype": "debugger", "scope": f"tool:{TOOL}",
                                              "brief": "Diagnose the undercount.", "budget_steps": 2}]},
        {"type": "wait_subagents", "ids": ["debugger-1"]},
    ]
    _, events = run_script(actions, wb, research_model_for=lambda _: Debugger())
    report = next(event for event in events if event.type == "tool.test_run")
    diagnosis = next(event for event in events if event.type == "tool.diagnosis")
    assert diagnosis.payload["evidence"] == [f"event:{report.seq}"]


def test_escalation_uses_the_second_model_without_repeating_a_live_call():
    from agentos.controller import Decision

    class Decider:
        async def decide(self, state, decision_id, options):
            chosen = "escalate_to_large" if decision_id == "D5" else options[0]
            return Decision(decision=chosen, confidence=1, reason="Use the selected workflow action.")

    repair = FakeLLM([LLMResult(text='{"type":"write_code","tool":"refund_delayed","slot":"tool_body","content":"return {}"}',
                                completion_tokens=1, model="large")])
    wb = FakeWorkbench(test_reports={TOOL: [fail_report("count_all", "expected 2, got 1")]})
    _, events = run_script(build_actions(), wb, decider=Decider(), escalation=("large", repair))
    assert repair.calls
    assert any(e.type == "decision.made" and e.payload["choice"] == "escalate_to_large" for e in events)
    assert wb.calls == []


# Ported from Soham's feature/factory-control-centre (3232d30), adapted to this branch's messages.
def test_spec_validation_errors_report_field_paths_and_truncation_guidance():
    spec_payload = build_actions()[3]["spec"]
    bad_examples = json.dumps({"type": "write_spec", "spec": {**spec_payload, "examples": spec_payload["examples"][:1]}})
    replies = [
        *[LLMResult(text=json.dumps(a), model="script", completion_tokens=1)
          for a in (build_actions()[0], PROBE, {"type": "start_spec"})],
        LLMResult(text=bad_examples, model="script", completion_tokens=1),
        LLMResult(text='{"type":"write_spec","spec":{"tool_name":"x"', model="script", completion_tokens=1024,
                  finish_reason="length"),
        LLMResult(text=json.dumps({"type": "write_spec", "spec": spec_payload}), model="script", completion_tokens=1),
        LLMResult(text=json.dumps({"type": "give_up", "reason": "Done checking"}), model="script", completion_tokens=1),
    ]
    events = []
    outcome = asyncio.run(WriteHarness(
        FakeLLM(replies), FakeDocs(), PublicProbe(), FakeWorkbench(), EventBus(uuid4(), events.append),
        budget=WriteBudget(steps=10),
    ).run(OBJECTIVE))
    assert outcome.status == "gave_up"
    rejections = [e.payload["reason"] for e in events if e.type == "action.rejected"]
    assert any("spec.examples" in r and "allowed in SPEC" in r for r in rejections)
    assert any("cut off at the token limit" in r for r in rejections)


def test_parse_write_action_normalizes_fenced_and_flat_write_spec():
    from pydantic import ValidationError

    spec_payload = build_actions()[3]["spec"]
    fenced = f"```json\n{json.dumps({'type': 'write_spec', 'spec': spec_payload})}\n```"
    assert parse_write_action(fenced, Phase.SPEC).spec.tool_name == TOOL
    flat = json.dumps({"type": "write_spec", **spec_payload})
    assert parse_write_action(flat, Phase.SPEC).spec.tool_name == TOOL
    with pytest.raises(ValidationError):
        parse_write_action(json.dumps({"type": "write_spec", **{**spec_payload, "examples": []}}), Phase.SPEC)


def test_build_rejects_rewriting_clean_slot_and_shows_filled_slots_in_context():
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 2}]})
    actions = [
        *build_actions()[:5],  # through a clean tool_body
        {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 99}"},
        {"type": "write_tests", "tool": TOOL, "cases": TESTS},
        {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 88}"},
        {"type": "start_tests"}, {"type": "run_tests", "tool": TOOL}, {"type": "register_tool", "tool": TOOL},
        {"type": "call_tool", "tool": TOOL, "args": {}}, PROBE,
        {"type": "submit", "summary": "Complete", "self_check": "Checked refunds"},
    ]
    events = []
    model = FakeLLM(LLMResult(text=json.dumps(action), model="script", completion_tokens=1) for action in actions)
    outcome = asyncio.run(WriteHarness(model, FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append)).run(OBJECTIVE))
    assert outcome.status == "submitted"
    rejections = [e.payload["reason"] for e in events if e.type == "action.rejected"]
    assert any("Next: write_tests" in r for r in rejections)
    assert any("Next: start_tests." in r for r in rejections)
    assert [e.payload["content"] for e in events if e.type == "tool.code_written"] == ["return {'refunded': 1}"]
    prompts = [call[0][1]["content"] for call in model.calls]
    assert any("slots written: tool_body" in p for p in prompts)
    assert any("Next: start_tests." in p for p in prompts)


def test_build_allows_rewriting_slot_that_failed_static_checks():
    from agentos.schemas.tools import StaticFinding

    def checker(_tool, _slot, code):
        if "BAD_CALL" in code:
            return [StaticFinding(rule="banned_call", message="BAD_CALL not allowed", slot="tool_body", line=1)]
        return []

    wb = FakeWorkbench(slot_findings=checker, test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 2}]})
    actions = [
        *build_actions()[:4],
        {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 0, 'note': 'BAD_CALL'}"},
        {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 2}"},
        {"type": "write_tests", "tool": TOOL, "cases": TESTS}, {"type": "start_tests"},
        {"type": "run_tests", "tool": TOOL}, {"type": "register_tool", "tool": TOOL},
        {"type": "call_tool", "tool": TOOL, "args": {}}, PROBE,
        {"type": "submit", "summary": "Fixed static error", "self_check": "Checked refunds"},
    ]
    outcome, events = run_script(actions, wb)
    assert outcome.status == "submitted"
    assert [e.payload["ok"] for e in events if e.type == "tool.static_check"] == [False, True]
