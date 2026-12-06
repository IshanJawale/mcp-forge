"""Recorded live runs replay without a model (TEAM.md I16).

`experiments/record.py` records runs on Ishan's GPU laptop into tests/fixtures/llm/. Each manifest entry
is replayed here through the same read-only harness against an in-process ShopSim (same seed), with
`FakeLLM` serving the recorded replies: status, answer and verifier verdict must match the live run.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from agentos.__main__ import load_objective
from agentos.events import EventBus
from agentos.harness.readonly import ReadOnlyHarness
from agentos.harness.shop_probe import ShopProbe
from agentos.llm import FakeLLM
from agentos.llm.recorded import recorded_replies
from agentos.rag import FakeDocs
from hidden.shopsim.objectives import verify
from simapp.api.app import create_app
from simapp.config import SimAppConfig
from simapp.state import SimState

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "tests" / "fixtures" / "llm" / "manifest.json"
ALL_ENTRIES = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else []
# ShopSim read-only recordings replay through the harness; FactorySim ones are whole Control API sessions.
ENTRIES = [e for e in ALL_ENTRIES if e["objective"].startswith("shopsim-")]
SESSIONS = [e for e in ALL_ENTRIES if e["objective"].startswith("factorysim-")]


def test_recorded_replies_skip_errors_and_filter_by_agent(tmp_path):
    def call(agent, payload):
        return json.dumps({"type": "llm.call", "agent_id": agent, "payload": payload})

    log = tmp_path / "run.jsonl"
    log.write_text("\n".join([
        json.dumps({"type": "session.started", "agent_id": "lead", "payload": {}}),
        call("lead", {"text": "a", "model": "m", "latency_ms": 5}),
        call("lead", {"model": "m", "latency_ms": 9, "error": "ReadTimeout"}),
        call("researcher-1", {"text": "b", "model": "m"}),
        "",
    ]), encoding="utf-8")
    assert [r.text for r in recorded_replies(log)] == ["a", "b"]
    assert [r.text for r in recorded_replies(log, agent_id="researcher-1")] == ["b"]


@pytest.mark.parametrize("entry", ENTRIES, ids=[f"{e['model']}:{e['objective']}" for e in ENTRIES])
def test_recorded_run_replays_to_the_same_outcome(entry):
    assert entry["sha256"], "recordings must name a checksummed checkpoint"

    async def replay():
        state = SimState(SimAppConfig(seed=entry["seed"], version=entry["version"]))
        before = state.snapshot()
        llm = FakeLLM(recorded_replies(ROOT / entry["log"]))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(state)),
                                     base_url="http://simapp-live") as client:
            outcome = await ReadOnlyHarness(llm, FakeDocs(), ShopProbe(client, state.config),
                                            EventBus(uuid4(), lambda e: None)).run(load_objective(entry["objective"]))
        return before, state.snapshot(), outcome

    before, after, outcome = asyncio.run(replay())
    answer = json.loads(outcome.answer_json) if outcome.answer_json is not None else None
    assert (outcome.status, answer) == (entry["status"], entry["answer"])
    assert verify(entry["objective"], before, after, answer).success == entry["verifier_success"]
    assert before == after  # read-only runs never write


@pytest.mark.parametrize("entry", SESSIONS, ids=[f"{e['model']}:{e['objective']}" for e in SESSIONS])
def test_session_recording_matches_its_manifest_entry(entry):
    """A recorded Control API session (experiments.record_session): valid events, one terminal event,
    the verifier verdict the manifest claims, and twin snapshots for the replayed plant."""
    from agentos.events import Event

    events = [Event.model_validate_json(line) for line in (ROOT / entry["log"]).read_text(encoding="utf-8").splitlines()]
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert sum(e.type in {"run.submitted", "run.gave_up"} for e in events) == 1
    verdicts = [e for e in events if e.type == "verifier.result"]
    assert len(verdicts) == 1 and verdicts[0].payload["success"] == entry["verifier_success"]
    assert any(e.type == "env.twin" for e in events)
    assert sum(e.type == "llm.call" for e in events) == entry["llm_calls"]
