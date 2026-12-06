"""The write harness's hard progress rules (stall watchdog) and the opt-in demo playbook (TASK I19)."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from agentos.builder.fake import FakeWorkbench, pass_report
from agentos.events import EventBus
from agentos.harness.playbook import Playbook, PlaybookCursor, load_playbook
from agentos.harness.write import WriteBudget, WriteHarness
from agentos.llm import LLMResult
from agentos.rag.fake import FakeDocs
from agentos.schemas.actions import Phase, parse_write_action
from tests.agentos.test_write import OBJECTIVE, PROBE, TESTS, TOOL, PublicProbe, build_actions

SPEC_ACTION = build_actions()[3]
AUTH = "def get_token():\n    return API_KEY\n\n\ndef renew_token():\n    return API_KEY"
NOTE = {"type": "note", "text": "Thinking about the next step.", "sources": []}


class StuckLead:
    """Sends its script, then only notes (or, where notes are not allowed, nothing valid). Slot drafts (plain code,
    no schema) get a tool body that works, or nothing for the optional slots."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    async def complete(self, messages, schema=None, *, phase=None):
        self.calls += 1
        if schema is None:  # a plain-code slot draft
            wanted = messages[-1]["content"]
            code = "return {'refunded': 1}" if "tool_body" in wanted.split("SLOT", 1)[-1][:200] else ""
            return LLMResult(text=code, model="lead", completion_tokens=5)
        reply = self.script.pop(0) if self.script else NOTE
        return LLMResult(text=json.dumps(reply), model="lead", completion_tokens=1)


def _run(lead, *, playbook=None, steps=200, reports=None):
    events = []
    wb = FakeWorkbench(test_reports={TOOL: reports or [pass_report("example_1", "example_2", "example_1_repeatable")]},
                       call_results={TOOL: [{"refunded": 1}]})
    harness = WriteHarness(lead, FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append),
                           WriteBudget(steps=steps, generated_tokens=100000), research_probe_path="/refunds",
                           playbook=playbook)
    return asyncio.run(harness.run(OBJECTIVE)), events


def _forced(events):
    return [e.payload["type"] for e in events if e.type == "action.proposed" and e.agent_id == "harness"]


def test_a_stuck_lead_is_carried_through_every_phase_by_the_watchdog():
    outcome, events = _run(StuckLead([build_actions()[0], PROBE, {"type": "start_spec"}, SPEC_ACTION]))
    assert outcome.status == "submitted"
    stalls = [e for e in events if e.type == "decision.made" and e.payload["decision_id"] == "STALL"]
    assert stalls, "the watchdog never took over"
    phases = [e.payload["next"] for e in events if e.type == "phase.changed"]
    assert phases[-5:] == ["TEST", "REGISTER", "EXECUTE", "SELF_CHECK", "SUBMIT"]
    saved = next(e for e in events if e.type == "tool.tests_written")
    assert [c["name"] for c in saved.payload["cases"]] == ["example_1", "example_2", "example_1_repeatable"]


def test_a_stuck_lead_never_gives_up_on_invalid_replies_in_a_write_run():
    outcome, events = _run(StuckLead([build_actions()[0], PROBE, {"type": "start_spec"}, SPEC_ACTION]))
    assert not any(e.type == "run.gave_up" for e in events)
    assert outcome.status == "submitted"


def _playbook() -> Playbook:
    return Playbook.model_validate({"objective": OBJECTIVE.id, "steps": {
        "SPEC": [{"say": "Write the spec.", "action": SPEC_ACTION}],
        "BUILD": [
            {"say": "Write the tool body.", "action": {"type": "write_code", "tool": TOOL, "slot": "tool_body",
                                                       "content": "return {'refunded': 1}"}},
            {"say": "Save the tests.", "action": {"type": "write_tests", "tool": TOOL, "cases": TESTS}},
            {"say": "Run them.", "action": {"type": "start_tests"}},
        ],
        "TEST": [{"say": "Run the tests.", "action": {"type": "run_tests", "tool": TOOL}}],
        "REGISTER": [{"say": "Register.", "action": {"type": "register_tool", "tool": TOOL}}],
        "EXECUTE": [{"say": "Call it.", "action": {"type": "call_tool", "tool": TOOL, "args": {}}}],
        "SELF_CHECK": [{"say": "Check.", "action": PROBE}],
        "SUBMIT": [{"say": "Report.", "authored": True,
                    "action": {"type": "submit", "summary": "Refunded.", "self_check": "Checked."}}],
    }})


def test_the_playbook_step_is_sent_by_the_harness_when_the_lead_ignores_it():
    lead = StuckLead([build_actions()[0], PROBE, {"type": "start_spec"}])
    outcome, events = _run(lead, playbook=_playbook(), reports=[pass_report("eligible", "repeatable", "count_all")])
    assert outcome.status == "submitted"
    assert _forced(events) == ["write_spec", "write_code", "write_tests", "start_tests", "run_tests",
                               "register_tool", "call_tool", "api_probe", "submit"]
    started = next(e for e in events if e.type == "session.started")
    assert started  # the run config records the playbook (checked below through the harness)


def test_a_lead_that_follows_the_playbook_is_never_overridden():
    script = [build_actions()[0], PROBE, {"type": "start_spec"}, *build_actions()[3:],
              {"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}}, PROBE,
              {"type": "submit", "summary": "Refunded one order.", "self_check": "GET /refunds showed it."}]
    outcome, events = _run(StuckLead(script), playbook=_playbook(),
                           reports=[pass_report("eligible", "repeatable", "count_all")])
    assert outcome.status == "submitted"
    assert _forced(events) == []
    assert outcome.summary == "Refunded one order."


def test_the_lead_sees_the_playbook_direction():
    cursor = PlaybookCursor(_playbook())
    cursor.sync(Phase.SPEC)
    text = cursor.direction(Phase.SPEC, [])
    assert "DEMO DIRECTIONS: Write the spec." in text and '"write_spec"' in text


def test_every_factorysim_playbook_step_is_a_legal_action_in_its_phase():
    for objective, machine in (("factorysim-recover-m2-overheat", "M2-REFLOW-A"),
                               ("factorysim-recover-m5-jam", "M5-PRESS-B")):
        playbook = load_playbook("factorysim", objective)
        assert playbook is not None and len(playbook.research_questions()) == 4
        cursor = PlaybookCursor(playbook)
        for phase, steps in playbook.steps.items():
            cursor.sync(phase)
            for _ in steps:
                raw = cursor.action_json(phase, ["builder-1"])
                parse_write_action(raw, phase, research_subagents=True)
                assert "${" not in raw
                cursor.advance(phase)
        assert machine in json.dumps(playbook.steps[Phase.EXECUTE][0].action)
        # the endpoint templates in the spec keep their path parameters
        spec = playbook.steps[Phase.SPEC][0].action["spec"]
        assert "GET /v1/factory/machines/{machine_id}" in spec["endpoints_used"]
        assert "throttle" in playbook.guide(Phase.REPAIR)["tool_body"]
        assert "auth_logic" in playbook.guide(Phase.REPAIR)  # the repair stage keeps the first stage's guides
    assert load_playbook("factorysim", "factorysim-throughput-gap") is None
    assert load_playbook("shopsim", "shopsim-delay-compensation") is None


def test_a_lead_that_varies_the_directed_action_gets_the_playbook_version():
    """The lead's own spec had an example with a machine that does not exist (TASK I19): send the playbook's."""
    own_spec = json.loads(json.dumps(SPEC_ACTION))
    own_spec["spec"]["description"] = "My own description"
    script = [build_actions()[0], PROBE, {"type": "start_spec"}, own_spec]
    outcome, events = _run(StuckLead(script), playbook=_playbook(),
                           reports=[pass_report("eligible", "repeatable", "count_all")])
    assert outcome.status == "submitted"
    exact = [e for e in events if e.type == "action.proposed" and e.payload.get("forced") == "playbook_exact"]
    assert [e.payload["type"] for e in exact] == ["write_spec"]
    written = next(e for e in events if e.type == "tool.spec_written")
    assert written.payload["spec"]["description"] == SPEC_ACTION["spec"]["description"]


def test_plumbing_slots_get_the_playbook_code_and_tool_body_stays_the_models():
    playbook = _playbook().model_copy(update={"guides": {"first": {
        "auth_logic": "Copy:\n```python\n" + AUTH + "\n```",
        "tool_body": "Copy:\n```python\nreturn {'refunded': 2}\n```"}}})
    bearer = AUTH.replace("API_KEY", "'Bearer x'")  # passes its checks, but is not the documented auth
    build = [{"type": "write_code", "tool": TOOL, "slot": "auth_logic", "content": bearer},
             {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 1}"},
             {"type": "write_tests", "tool": TOOL, "cases": TESTS}, {"type": "start_tests"}]
    script = [build_actions()[0], PROBE, {"type": "start_spec"}, SPEC_ACTION, *build]
    _, events = _run(StuckLead(script), playbook=playbook, reports=[pass_report("eligible", "repeatable", "count_all")])
    code = {}
    for e in events:
        if e.type == "tool.code_written":
            code[e.payload["slot"]] = e.payload["content"]
    assert code["auth_logic"].strip() == AUTH
    assert code["tool_body"] == "return {'refunded': 1}"  # passed its checks: the model's own code stays
