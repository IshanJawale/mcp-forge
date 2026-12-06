"""The slot-by-slot plain-code builder in the harness (TEAM I10 prompts, AGENT.md §4.2)."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import httpx

from agentos.builder.fake import FakeWorkbench, pass_report
from agentos.builder.static_checks import check_slot
from agentos.events import EventBus
from agentos.harness.write import WriteHarness
from agentos.llm import FakeLLM, LLMClient, LLMResult, ModelsConfig
from agentos.rag.fake import FakeDocs
from agentos.schemas.tools import StaticFinding, ToolSpec
from agentos.subagents.builder import write_slot, write_slots
from agentos.subagents.tool_workers import repair_slots
from tests.agentos.test_write import OBJECTIVE, TOOL, PublicProbe, build_actions

SPEC = ToolSpec(tool_name="count_things", server_name="app", description="Count things",
                input_schema={"type": "object", "properties": {}}, output_schema={"type": "object"},
                endpoints_used=["GET /things"], examples=[{"description": "all", "args": {}},
                                                                {"description": "again", "args": {}}])
AUTH = "def get_token():\n    return API_KEY\n\ndef renew_token():\n    return API_KEY"
REQ = "def api_get(path, params):\n    return {}\n\ndef get_all(path, params):\n    return []"


def fenced(source: str) -> LLMResult:
    return LLMResult(text=f"Sure:\n```python\n{source}\n```", model="fake", completion_tokens=5, finish_reason="stop")


async def no_findings(slot, content):
    return []


def test_a_slot_with_findings_is_retried_once_with_them():
    model = FakeLLM([fenced("def api_get(path, params):\n    return {}"), fenced(REQ)])
    outcome = asyncio.run(write_slot(model, SPEC, None, "request_logic", {"auth_logic": AUTH}, check=no_findings))
    assert outcome.ok and outcome.attempts == 2 and outcome.content == REQ
    retry_system = model.calls[1][0][0]["content"]
    assert "get_all" in retry_system  # the contract finding is in LAST CHECK


def test_write_slots_follows_build_order_and_uses_the_imports_menu():
    replies = [fenced("def _n(x):\n    return x"), fenced(AUTH), fenced(REQ),
               fenced("return {'count': len(get_all('/things', {}))}"),
               LLMResult(text=json.dumps({"imports": ["import re"]}), model="fake", completion_tokens=2)]
    model = FakeLLM(replies)
    slots, outcomes = asyncio.run(write_slots(model, SPEC, None))
    assert [o.slot for o in outcomes] == ["helpers", "auth_logic", "request_logic", "tool_body", "imports_extra"]
    assert all(o.ok for o in outcomes)
    assert slots["imports_extra"] == "import re"
    assert model.calls[4][1] is not None and model.calls[0][1] is None  # menu has a grammar; code has none


def test_repair_rewrites_only_the_slots_the_brief_names():
    assert repair_slots("Fix request_logic: page through results", {"request_logic": "x"}) == ["request_logic"]
    assert repair_slots("Fix it", {"request_logic": "x"}) is None
    assert repair_slots("Fix request_logic", None) is None


def test_tuned_client_overrides_budget_and_penalty_only():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model": "m", "choices": [{"message": {"content": "x"}}]})

    config = ModelsConfig.model_validate({"models": {"m": {
        "model": "m", "base_url": "http://127.0.0.1:8080/v1", "checkpoint": "m.gguf", "quantization": "Q8_0"}}})
    client = LLMClient(config, "m", events=EventBus(uuid4(), lambda e: None), transport=httpx.MockTransport(handler))
    asyncio.run(client.tuned(max_tokens=96, repeat_penalty=1.1).complete([{"role": "user", "content": "hi"}]))
    asyncio.run(client.complete([{"role": "user", "content": "hi"}]))
    assert seen[0]["max_tokens"] == 96 and seen[0]["repeat_penalty"] == 1.1
    assert seen[1]["max_tokens"] == 1024 and "repeat_penalty" not in seen[1]


def test_lead_write_code_without_content_is_drafted_as_plain_code():
    actions = build_actions()
    index = next(i for i, a in enumerate(actions) if a["type"] == "write_code")
    actions[index] = {"type": "write_code", "tool": TOOL, "slot": "tool_body"}  # no content
    script = [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in actions]
    script.insert(index + 1, fenced("return {'refunded': 1}"))  # the follow-up plain-code call
    script += [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in (
        {"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "api_probe", "path": "/refunds", "params": {}},
        {"type": "submit", "summary": "Done", "self_check": "Checked"})]
    events = []
    bus = EventBus(uuid4(), events.append)
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 1}]})
    outcome = asyncio.run(WriteHarness(FakeLLM(script), FakeDocs(), PublicProbe(), wb, bus).run(OBJECTIVE))
    written = [e for e in events if e.type == "tool.code_written"]
    assert written and written[0].payload["content"] == "return {'refunded': 1}"
    assert outcome.status == "submitted"


def test_a_static_finding_on_the_other_slot_is_not_this_slots_problem():
    async def other(slot, content):
        return [StaticFinding(rule="syntax", message="bad", slot="helpers", line=1)]

    outcome = asyncio.run(write_slot(FakeLLM([fenced(AUTH)]), SPEC, None, "auth_logic", {}, check=other))
    assert outcome.ok and outcome.attempts == 1


def _run_lead(replace_with, extra_reply=None, insert_after=None):
    actions = build_actions()
    index = next(i for i, a in enumerate(actions) if a["type"] == "write_code")
    actions[index:index + 1] = replace_with
    script = [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in actions]
    if extra_reply is not None:
        script.insert(index + (insert_after or 0) + 1, extra_reply)
    script += [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in (
        {"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "api_probe", "path": "/refunds", "params": {}},
        {"type": "submit", "summary": "Done", "self_check": "Checked"})]
    events = []
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 1}]})
    asyncio.run(WriteHarness(FakeLLM(script), FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append))
                .run(OBJECTIVE))
    return events


def test_lead_code_that_fails_the_checks_is_redrafted_as_plain_code():
    js = {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "import { x } from './y';"}
    events = _run_lead([js], fenced("return {'refunded': 1}"))
    written = [e.payload["content"] for e in events if e.type == "tool.code_written"]
    assert written[0] == "return {'refunded': 1}"  # the JavaScript never reached the Workbench


def test_a_slot_that_passed_its_checks_is_not_rewritten_in_build():
    body = {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 2}"}
    again = {**body, "content": "return {'refunded': 3}"}
    events = _run_lead([body, again])
    reasons = [e.payload["reason"] for e in events if e.type == "action.rejected"]
    assert any("already passed its checks" in r for r in reasons)
    assert [e.payload["content"] for e in events if e.type == "tool.code_written"] == ["return {'refunded': 2}"]


def test_a_cut_off_reply_is_rejected_with_a_shorter_reply_hint():
    actions = build_actions()
    index = next(i for i, a in enumerate(actions) if a["type"] == "write_spec")
    script = [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in actions]
    script.insert(index, LLMResult(text='{"type": "write_spec", "spec": {"tool_name": "x', model="lead",
                                   completion_tokens=1024, finish_reason="length"))
    script += [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in (
        {"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "api_probe", "path": "/refunds", "params": {}},
        {"type": "submit", "summary": "Done", "self_check": "Checked"})]
    events = []
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 1}]})
    outcome = asyncio.run(WriteHarness(FakeLLM(script), FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append))
                          .run(OBJECTIVE))
    reasons = [e.payload["reason"] for e in events if e.type == "action.rejected"]
    assert any("cut off at the token limit" in r for r in reasons)
    assert outcome.status == "submitted"


def test_an_unchanged_redraft_points_to_the_next_slot():
    again = {"type": "write_code", "tool": TOOL, "slot": "helpers"}
    body = {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 1}"}
    actions = build_actions()
    index = next(i for i, a in enumerate(actions) if a["type"] == "write_code")
    actions[index:index + 1] = [again, again, body]
    script = [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in actions]
    script.insert(index + 1, fenced("import os\nX = 1"))  # first redraft: fails the import check
    script.insert(index + 3, fenced("import os\nX = 1"))  # second redraft: the same code again
    script += [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in (
        {"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "api_probe", "path": "/refunds", "params": {}},
        {"type": "submit", "summary": "Done", "self_check": "Checked"})]
    events = []
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       slot_findings=lambda tool, slot, code: check_slot(tool, slot, code),
                       call_results={TOOL: [{"refunded": 1}]})
    asyncio.run(WriteHarness(FakeLLM(script), FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append))
                .run(OBJECTIVE))
    reasons = [e.payload["reason"] for e in events if e.type == "action.rejected"]
    assert any("already contains this code. Next: write_code for" in r for r in reasons)


def test_once_slots_and_tests_are_saved_the_next_step_is_start_tests():
    body = {"type": "write_code", "tool": TOOL, "slot": "tool_body", "content": "return {'refunded': 1}"}
    actions = build_actions()
    tests = next(a for a in actions if a["type"] == "write_tests")
    index = next(i for i, a in enumerate(actions) if a["type"] == "write_code")
    actions[index:index + 1] = [body]
    at = next(i for i, a in enumerate(actions) if a["type"] == "write_tests")
    actions.insert(at + 1, tests)  # the 4B rewrote saved tests instead of starting them
    events = _run_lead_actions(actions)
    reasons = [e.payload["reason"] for e in events if e.type == "action.rejected"]
    assert any("tests are already saved. Next: start_tests." in r for r in reasons)


def _run_lead_actions(actions):
    script = [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in actions]
    script += [LLMResult(text=json.dumps(a), model="lead", completion_tokens=1) for a in (
        {"type": "register_tool", "tool": TOOL}, {"type": "call_tool", "tool": TOOL, "args": {}},
        {"type": "api_probe", "path": "/refunds", "params": {}},
        {"type": "submit", "summary": "Done", "self_check": "Checked"})]
    events = []
    wb = FakeWorkbench(test_reports={TOOL: [pass_report("eligible", "repeatable", "count_all")]},
                       call_results={TOOL: [{"refunded": 1}]})
    asyncio.run(WriteHarness(FakeLLM(script), FakeDocs(), PublicProbe(), wb, EventBus(uuid4(), events.append))
                .run(OBJECTIVE))
    return events


def test_a_wrapped_tool_body_is_closed_with_a_return():
    from agentos.harness.write import close_wrapped_body

    wrapped = "def tool_body(order_ids=None, extra=1):\n    return {'n': len(order_ids or [])}\n"
    closed = close_wrapped_body(wrapped, ["order_ids"])
    assert closed.rstrip().endswith("return tool_body(order_ids=order_ids)")
    assert check_slot(TOOL, "tool_body", closed) == []
    assert close_wrapped_body("return {'a': 1}", ["x"]) == "return {'a': 1}"  # already returns
    assert close_wrapped_body("def f():\n    return 1\n", ["x"]) == "def f():\n    return 1\n"  # no wrapper
