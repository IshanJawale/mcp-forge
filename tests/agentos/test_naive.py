"""Compare the plain-text baseline with the shared sandbox contracts."""

import asyncio
import json
from uuid import uuid4

import pytest

from agentos.builder.fake import FakeWorkbench, pass_report
from agentos.events import EventBus
from agentos.harness.readonly import AnswerObjective
from agentos.harness.session import RunBudget
from agentos.llm import FakeLLM, LLMResult
from agentos.naive import NaiveHarness, parse_reply, source_slots
from agentos.rag.fake import FakeDocs
from tests.agentos.test_write import OBJECTIVE, TOOL, PublicProbe, build_actions


def response(action, **data):
    return LLMResult(text=f"Thought: choose an action\nAction: {action}\nAction Input: {json.dumps(data)}", model="fake")


def test_source_is_mapped_as_data_without_executing_it():
    mapped = source_slots("demo", "import math\nhelper = 4\ndef demo(): value = 1; return {'count': value}")
    assert mapped["imports_extra"] == "import math"
    assert mapped["helpers"] == "helper = 4"
    assert "return" in mapped["tool_body"]
    with pytest.raises(ValueError, match="one plain function"):
        source_slots("demo", "def other(): return {}")
    with pytest.raises(ValueError, match="without a type"):
        parse_reply('Action: give_up\nAction Input: {"type":"give_up","reason":"Done"}')


def test_read_only_baseline_calls_the_model_without_a_grammar(tmp_path):
    (tmp_path / "public.md").write_text("Public document.", encoding="utf-8")
    objective = AnswerObjective(id="sample", task="Count rows", answer_schema={"type": "integer"})
    events = []
    model = FakeLLM([LLMResult(text="failed format", model="fake"),
                     response("submit", summary="One", self_check="Checked", answer_json="1")])
    result = asyncio.run(NaiveHarness(
        model, FakeDocs(), PublicProbe(), EventBus(uuid4(), events.append), corpus=tmp_path, budget=RunBudget(steps=2),
    ).run(objective))
    assert result.status == "submitted" and result.answer_json == "1"
    assert all(schema is None and phase is None for _, schema, phase in model.calls)
    assert any(event.type == "action.rejected" for event in events)


def test_write_baseline_uses_the_same_test_and_live_workbench(tmp_path):
    actions = build_actions()
    model = FakeLLM([
        response("write_spec", spec=actions[3]["spec"]),
        response("write_file", tool=TOOL, source=f"def {TOOL}():\n    return {{'refunded': 2}}"),
        response("write_tests", tool=TOOL, cases=actions[5]["cases"]),
        response("run_tests", tool=TOOL),
        response("register_tool", tool=TOOL),
        response("call_tool", tool=TOOL, args={}),
        response("submit", summary="Done", self_check="Checked"),
    ])
    workbench = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                              call_results={TOOL: [{"refunded": 2}]})
    result = asyncio.run(NaiveHarness(model, FakeDocs(), PublicProbe(), EventBus(uuid4(), lambda _: None),
                                      corpus=tmp_path, budget=RunBudget(), workbench=workbench).run(OBJECTIVE))
    assert result.status == "submitted"
    assert workbench.calls == [(TOOL, {}, "live")]
