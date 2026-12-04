"""Exercise the first objective through the harness using scripted model outputs."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from agentos.__main__ import load_objective
from agentos.events import EventBus
from agentos.harness.readonly import AnswerObjective, ReadOnlyHarness, RunBudget
from agentos.harness.shop_probe import ProbeError, ShopProbe
from agentos.llm import FakeLLM, LLMClient, LLMResult, ModelsConfig
from agentos.rag.fake import FakeDocs
from hidden.shopsim.objectives import verify
from simapp.api.app import create_app
from simapp.config import SimAppConfig
from simapp.state import SimState

TASK = AnswerObjective(
    id="test-count", task="Count matching customers.", answer_schema={"type": "integer"},
)


def test_readonly_run_turns_docs_and_probes_into_a_checked_answer():
    objective = load_objective("shopsim-platinum-maharashtra")
    probe = {"type": "api_probe", "path": "/customers", "params": {"tier": "PLATINUM", "state": "MH", "limit": "50"}}
    scripted = [
        {"type": "search_docs", "query": "List customers state tier"},
        probe,
        {"type": "start_self_check"},
        probe,
        {"type": "submit", "summary": "Counted matching customers", "self_check": "Repeated the filter",
         "answer_json": "13"},
    ]
    model = FakeLLM(LLMResult(text=json.dumps(action), model="fake") for action in scripted)

    async def run():
        state = SimState()
        before = state.snapshot()
        events = []
        transport = httpx.ASGITransport(app=create_app(state))
        async with httpx.AsyncClient(transport=transport, base_url="http://simapp-live") as client:
            result = await ReadOnlyHarness(
                model, FakeDocs(), ShopProbe(client, SimAppConfig()), EventBus(uuid4(), events.append),
            ).run(objective)
        assert verify(objective.id, before, state.snapshot(), json.loads(result.answer_json)).success
        return result, events

    result, events = asyncio.run(run())
    assert result.status == "submitted"
    assert result.answer_json == "13"
    assert [e.phase for e in events if e.type == "phase.changed"] == ["SELF_CHECK", "SUBMIT"]
    assert [e.type for e in events].count("api.probe") == 2
    assert events[-1].type == "run.submitted"


def test_invalid_actions_count_against_the_step_budget():
    events = []
    model = FakeLLM([LLMResult(text='{"type":"submit","summary":"guessed","self_check":"none"}', model="fake")])
    result = asyncio.run(ReadOnlyHarness(
        model, FakeDocs(), None, EventBus(uuid4(), events.append), RunBudget(steps=1),
    ).run(TASK))
    assert result.status == "budget_exhausted"
    assert any(e.type == "action.rejected" for e in events)
    assert not any(e.type == "run.submitted" for e in events)


@pytest.mark.parametrize("path", ["/admin/snapshot", "/auth/token", "//somewhere/customers", "/%2e%2e/customers",
                                  "/v2/customers", "/customers/../admin/snapshot"])
def test_probe_rejects_non_public_paths_before_any_network_request(path):
    async def run():
        async with httpx.AsyncClient(base_url="http://simapp-live") as client:
            with pytest.raises(ProbeError):
                await ShopProbe(client, SimAppConfig()).get(path, {})

    asyncio.run(run())


@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_LLM") != "1", reason="requires a running local llama-server")
def test_small_model_supplies_verifiable_l1_answer():
    async def run():
        state = SimState()
        before = state.snapshot()
        events = []
        bus = EventBus(uuid4(), events.append)
        root = Path(__file__).resolve().parents[2]
        model = LLMClient(ModelsConfig.load(root / "config/models.yaml"), "builder-small", events=bus)
        objective = load_objective("shopsim-platinum-maharashtra")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(state)), base_url="http://simapp-live",
        ) as client:
            result = await ReadOnlyHarness(model, FakeDocs(), ShopProbe(client, state.config), bus).run(objective)
        assert result.status == "submitted", [(e.phase, e.type, e.payload) for e in events if e.type != "llm.call"]
        verdict = verify(objective.id, before, state.snapshot(), json.loads(result.answer_json))
        assert verdict.success, verdict
        assert [e.phase for e in events if e.type == "phase.changed"] == ["SELF_CHECK", "SUBMIT"]

    asyncio.run(run())
