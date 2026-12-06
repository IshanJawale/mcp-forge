"""Guided research (agentos/harness/guided.py) and the RESEARCH limits of the write harness (TASK I19)."""

from __future__ import annotations

import asyncio
import json
import re
from uuid import uuid4

from agentos.builder.fake import FakeWorkbench, pass_report
from agentos.events import EventBus
from agentos.harness.guided import questions_for
from agentos.harness.write import RESEARCH_STEP_CAP, WriteHarness
from agentos.llm import FakeLLM, LLMResult
from agentos.rag.fake import FakeDocs
from tests.agentos.test_write import OBJECTIVE, PROBE, TOOL, PublicProbe, build_actions

TAIL = ({"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "api_probe", "path": "/refunds", "params": {}},
        {"type": "submit", "summary": "Done", "self_check": "Checked"})


class Researcher:
    """A question subagent: answers from the first doc it was shown, or says the docs do not answer."""

    def __init__(self, answer: bool = True) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    async def complete(self, messages, schema, *, phase):
        user = messages[-1]["content"]
        self.prompts.append(user)
        docs = re.findall(r"\[(doc:[^\]]+)\]", user)
        note = ({"type": "note", "text": "POST /refunds with an Idempotency-Key header.", "sources": docs[:1]}
                if self.answer and docs else {"type": "note", "text": "not in docs", "sources": []})
        return LLMResult(text=json.dumps(note), model="researcher", completion_tokens=12)


def _run(lead_actions, *, researcher=None):
    script = [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in (*lead_actions, *TAIL)]
    lead, events = FakeLLM(script), []
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 1}]})
    harness = WriteHarness(lead, FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append),
                           research_model_for=(lambda agent_id: researcher) if researcher else None,
                           research_probe_path="/refunds" if researcher else None)
    outcome = asyncio.run(harness.run(OBJECTIVE))
    return outcome, events, lead


def _types(events, kind):
    return [e for e in events if e.type == kind]


def test_guided_research_answers_each_question_with_a_scoped_researcher_then_moves_to_spec():
    researcher = Researcher()
    outcome, events, lead = _run(build_actions()[3:], researcher=researcher)  # the lead starts at write_spec
    assert outcome.status == "submitted"
    spawned = _types(events, "subagent.spawned")
    assert [e.agent_id for e in spawned] == [f"researcher-{n}" for n in range(1, len(questions_for("x")) + 1)]
    assert all(e.payload["scope"].startswith("question:") for e in spawned)
    # each researcher saw only its own question and docs
    assert len(researcher.prompts) == len(spawned)
    assert len({p.split("Question: ")[1].split("\n")[0] for p in researcher.prompts}) == len(spawned)
    changed = _types(events, "phase.changed")[0].payload
    assert changed["next"] == "SPEC" and changed["reason"].startswith("Guided research")
    assert len(_types(events, "note.added")) == len(spawned)
    assert lead.calls[0][2] == "SPEC"  # the lead never had to research or choose start_spec


def test_without_answers_the_lead_researches_as_before():
    outcome, events, lead = _run(build_actions(), researcher=Researcher(answer=False))
    assert outcome.status == "submitted"
    assert lead.calls[0][2] == "RESEARCH"
    assert not any(e.payload["reason"].startswith("Guided research") for e in _types(events, "phase.changed"))


def test_a_near_duplicate_research_note_is_rejected():
    note = {"type": "note", "text": "Refunds need POST /refunds with an Idempotency-Key header.", "sources": []}
    again = {**note, "text": "Refunds need POST /refunds with the Idempotency-Key header."}
    actions = build_actions()
    _, events, _ = _run([actions[0], PROBE, note, again, *actions[2:]])
    reasons = [e.payload["reason"] for e in _types(events, "action.rejected")]
    assert any(r.startswith("You already noted this") for r in reasons)
    assert len(_types(events, "note.added")) == 1


def test_research_moves_to_spec_at_the_step_cap():
    searches = [{"type": "search_docs", "query": f"refunds topic {n}"} for n in range(RESEARCH_STEP_CAP - 1)]
    outcome, events, _ = _run([searches[0], PROBE, *searches[1:], *build_actions()[3:]])
    assert outcome.status == "submitted"
    reason = next(e.payload["reason"] for e in _types(events, "phase.changed") if e.payload["next"] == "SPEC")
    assert reason.startswith("Research limit reached")
