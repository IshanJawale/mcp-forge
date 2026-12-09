"""Research scope, collection, cancellation and budget tests (TEAM.md S8)."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from agentos.controller import BudgetLeft
from agentos.events import EventBus
from agentos.llm import FakeLLM, LLMClient, LLMResult, ModelsConfig
from agentos.rag.fake import FakeDocs
from agentos.schemas.actions import Phase, SubagentTask, parse_write_action, write_action_schema
from agentos.subagents import SubagentManager
from agentos.subagents.researcher import ResearchError

BUDGET = BudgetLeft(steps=30, generated_tokens=2500, probes=12)


class Probe:
    def __init__(self):
        self.paths = []

    async def get(self, path, params):
        self.paths.append(path)
        return {"status": 200, "data": {"id": "sample"}}


def task(scope, *, steps=6):
    return SubagentTask(archetype="researcher", scope=scope, brief="Confirm documented fields.", budget_steps=steps)


def reply(**data):
    return LLMResult(text=json.dumps(data), model="script", completion_tokens=1)


def test_worker_may_only_probe_and_submit_evidence_from_its_scope():
    events = []
    probes = Probe()
    docs = FakeDocs()
    chunk = next(chunk for chunk in docs.search("orders", 30) if chunk.page == "orders.md")

    class Model:
        def __init__(self):
            self.actions = iter([
                reply(type="read_doc", chunk_id="refunds.md#refunds"),
                reply(type="api_probe", path="/refunds"),
                reply(type="read_doc", chunk_id=chunk.chunk_id),
                reply(type="api_probe", path="/v1/orders"),
            ])

        async def complete(self, messages, schema, *, phase):
            assert "spawn_subagents" not in schema["discriminator"]["mapping"]
            action = next(self.actions, None)
            if action is not None:
                return action
            event = next(e for e in events if e.type == "api.probe")
            return reply(type="submit", notes={
                "endpoints": [{"method": "GET", "path": "/orders", "params": [], "response_fields": ["id"]}],
                "auth": "", "pagination": "", "limits": "", "conventions": "",
                "gotchas": [], "contradictions": [], "sources": [f"event:{event.seq}", f"doc:{chunk.chunk_id}"],
            })

    async def scenario():
        manager = SubagentManager(lambda _: Model(), docs, lambda: probes, EventBus(uuid4(), events.append))
        jobs = manager.plan([task("docs:orders")], BUDGET, 40)
        ids = manager.spawn(jobs, "Look at orders")
        assert manager.committed.steps == 6
        results = await manager.wait(ids)
        assert manager.open_count == 0 and manager.committed.steps == 5
        assert manager.committed.probes == 1
        await manager.close()
        return results[ids[0]]

    result = asyncio.run(scenario())
    assert probes.paths == ["/v1/orders"]
    assert result.partial is False
    assert result.notes.endpoints[0].path == "/orders"
    assert len([event for event in events if event.type == "action.rejected"]) == 2
    assert all(event.agent_id == "researcher-1" for event in events)


def test_workers_start_in_parallel_and_release_scopes_and_unused_budget_on_wait():
    entered = set()

    async def scenario():
        gate = asyncio.Event()

        class Model:
            def __init__(self, agent_id):
                self.agent_id = agent_id

            async def complete(self, messages, schema, *, phase):
                entered.add(self.agent_id)
                if len(entered) == 2:
                    gate.set()
                await gate.wait()
                return reply(type="give_up", reason="No further evidence")

        manager = SubagentManager(Model, FakeDocs(), Probe, EventBus(uuid4(), lambda _: None))
        with pytest.raises(ResearchError, match="overlap"):
            manager.plan([task("docs:orders,refunds"), task("docs:refunds")], BUDGET, 40)
        with pytest.raises(ResearchError, match="30%"):
            manager.plan([task("docs:orders")], BUDGET, 120)
        ids = manager.spawn(manager.plan([task("docs:orders"), task("docs:refunds")], BUDGET, 40), "Two resources")
        with pytest.raises(ResearchError, match="overlap"):
            manager.plan([task("docs:orders")], BUDGET, 40)
        with pytest.raises(ResearchError, match="distinct"):
            await manager.wait([ids[0], ids[0]])
        results = await asyncio.wait_for(manager.wait(ids), timeout=2)
        assert all(result.partial for result in results.values())
        assert manager.committed.steps == 2
        assert manager.plan([task("docs:orders")], BUDGET, 40)

    asyncio.run(scenario())


def test_timeout_returns_partial_notes_and_close_cancels_uncollected_work():
    async def scenario():
        entered = asyncio.Event()
        cancelled = asyncio.Event()

        class HungModel:
            async def complete(self, messages, schema, *, phase):
                entered.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()

        manager = SubagentManager(lambda _: HungModel(), FakeDocs(), Probe, EventBus(uuid4(), lambda _: None),
                                  timeout_s=0.04)
        ids = manager.spawn(manager.plan([task("docs:orders")], BUDGET, 40), "Timed test")
        result = (await manager.wait(ids))[ids[0]]
        assert result.partial and result.reason == "Research timed out."
        assert cancelled.is_set()
        entered.clear()
        cancelled.clear()
        manager.spawn(manager.plan([task("docs:orders")], BUDGET, 40), "Cleanup test")
        await entered.wait()
        await manager.close()
        assert not manager.pending_ids and cancelled.is_set()

    asyncio.run(scenario())


def test_write_subagent_actions_are_opt_in_research_only():
    spawn = {"type": "spawn_subagents", "tasks": [task("docs:orders").model_dump()]}
    with pytest.raises(ValidationError):
        parse_write_action(json.dumps(spawn), Phase.RESEARCH)
    with pytest.raises(ValidationError):
        parse_write_action(json.dumps(spawn), Phase.BUILD, research_subagents=True)
    spawn["tasks"][0]["archetype"] = "builder"
    with pytest.raises(ValidationError):
        parse_write_action(json.dumps(spawn), Phase.RESEARCH, research_subagents=True)


def test_dangling_and_invented_sources_are_rejected():
    model = FakeLLM([reply(type="submit", notes={
        "endpoints": [], "auth": "", "pagination": "", "limits": "", "conventions": "",
        "gotchas": [], "contradictions": [], "sources": ["event:99"],
    })])

    async def scenario():
        manager = SubagentManager(lambda _: model, FakeDocs(), Probe, EventBus(uuid4(), lambda _: None))
        ids = manager.spawn(manager.plan([task("docs:orders")], BUDGET, 40), "Source test")
        return (await manager.wait(ids))[ids[0]]

    assert asyncio.run(scenario()).partial


def test_tool_workers_render_i10_prompts_without_leaking_code():
    from agentos.schemas.results import ResearchNotes
    from agentos.schemas.tools import ToolExample, ToolSpec
    from agentos.subagents.tool_workers import WorkInput, _system_prompt

    spec = ToolSpec(
        tool_name="find_orders", server_name="shopsim", description="List orders.",
        input_schema={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
        output_schema={"type": "object"}, endpoints_used=["GET /orders"],
        examples=[ToolExample(description="a", args={"city": "Pune"}), ToolExample(description="b", args={"city": "Delhi"})],
    )
    base = dict(endpoints=[], auth="", pagination="", limits="", conventions="", gotchas=[], contradictions=[], sources=[])
    inputs = WorkInput(
        spec=spec,
        research=[ResearchNotes(**{**base, "auth": "Bearer token"}), ResearchNotes(**{**base, "pagination": "cursor"})],
        slots={"tool_body": "SECRET_IMPL_MARKER = 1"},
        failure="FAIL count_all: expected 2, got 1",
        evidence=["event:4"],
    )
    tw_prompt = _system_prompt("test_writer", SubagentTask(archetype="test_writer", scope="tool:find_orders", brief="Write tests"), inputs)
    dbg_prompt = _system_prompt("debugger", SubagentTask(archetype="debugger", scope="tool:find_orders", brief="Diagnose"), inputs)
    assert "TEST WRITER of FORGE" in tw_prompt
    assert "Bearer token" in tw_prompt and "cursor" in tw_prompt
    assert "SECRET_IMPL_MARKER" not in tw_prompt
    assert "DEBUGGER of FORGE" in dbg_prompt
    assert "SECRET_IMPL_MARKER" in dbg_prompt
    assert "expected 2, got 1" in dbg_prompt


@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_LLM") != "1", reason="requires a running local llama-server")
def test_local_model_compiles_research_schemas():
    from agentos.subagents.researcher import _ACTION_SCHEMA, _ACTIONS

    root = Path(__file__).resolve().parents[2]
    model = LLMClient(ModelsConfig.load(root / "config/models.yaml"), "builder-small",
                      events=EventBus(uuid4(), lambda _: None))

    async def run():
        spawn = {"type": "spawn_subagents", "tasks": [task("docs:orders").model_dump()]}
        lead = await model.complete(
            [{"role": "user", "content": f"Output this JSON action: {json.dumps(spawn)}"}],
            write_action_schema(Phase.RESEARCH, research_subagents=True), phase=Phase.RESEARCH,
        )
        assert parse_write_action(lead.text, Phase.RESEARCH, research_subagents=True)
        child = await model.complete(
            [{"role": "user", "content": 'Output {"type":"api_probe","path":"/orders","params":{}}'}],
            _ACTION_SCHEMA, phase=Phase.RESEARCH,
        )
        assert _ACTIONS.validate_json(child.text)

    asyncio.run(run())


@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_LLM") != "1", reason="requires a running local llama-server")
def test_local_model_compiles_tool_worker_result_schemas():
    from agentos.schemas.results import CodeDraft, Diagnosis, TestSuite

    root = Path(__file__).resolve().parents[2]
    model = LLMClient(ModelsConfig.load(root / "config/models.yaml"), "builder-small",
                      events=EventBus(uuid4(), lambda _: None))
    examples = [
        (CodeDraft, {"tool": "find_orders", "version": "0.1.0", "slots": {"tool_body": "return {}"}}),
        (TestSuite, {"tool": "find_orders", "cases": [], "spec_issues": ["Missing filter"]}),
        (Diagnosis, {"symptom": "Wrong count", "suspected_cause": "Pagination was skipped", "evidence": ["event:1"],
                     "fix_plan": [{"slot": "request_logic", "change": "Follow the next cursor"}]}),
    ]

    async def run():
        for schema, sample in examples:
            result = await model.complete(
                [{"role": "user", "content": f"Output exactly this JSON object: {json.dumps(sample)}"}],
                schema.model_json_schema(),
            )
            assert schema.model_validate_json(result.text)

    asyncio.run(run())
