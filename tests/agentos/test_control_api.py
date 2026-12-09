"""Operator API lifecycle, gated verdicts, and persistent replay."""

import asyncio
import json
from pathlib import Path
from uuid import UUID

import httpx
from fastapi.testclient import TestClient

from agentos.api import OperatorResult, create_app
from agentos.env.fake_manager import FakeEnvManager
from agentos.events import EventBus


def test_control_api_persists_and_resumes_run_events(tmp_path):
    async def scenario():
        manager = FakeEnvManager()
        ready = asyncio.Event()
        release = asyncio.Event()
        finished = asyncio.Event()

        async def run(request, session_id, emit):
            bus = EventBus(session_id, emit)
            bus.emit("session.started")
            ready.set()
            await release.wait()
            bus.emit("run.submitted", payload={"answer": 13})
            finished.set()
            return OperatorResult(outcome="submitted", answer=13, verifier={"success": True})

        app = create_app(manager, run, data_dir=tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control") as client:
            objectives = (await client.get("/apps/shopsim/objectives")).json()
            objective = objectives[0]["id"]
            env = (await client.post("/environments", json={})).json()["env_id"]
            assert (await client.post(f"/environments/{env}/agent", json={})).status_code == 200
            result = await client.post("/sessions", json={"env_id": env, "objective_id": objective})
            assert result.status_code == 202
            identifier = result.json()["session_id"]
            await asyncio.wait_for(ready.wait(), 2)
            assert (await client.get(f"/sessions/{identifier}/result")).status_code == 403
            assert (await client.delete(f"/environments/{env}")).status_code == 409
            assert (await client.post("/sessions", json={"env_id": env, "objective_id": objective})).status_code == 409
            release.set()
            await asyncio.wait_for(finished.wait(), 2)
            path = f"/sessions/{identifier}"
            replay = await client.get(path + "/events", headers={"Last-Event-ID": "1"})
            events = [json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")]
            assert [event["type"] for event in events[:-1]] == ["run.submitted", "verifier.result"]
            assert events[-1]["status"] == "VERIFIED"
            assert (await client.get(path + "/result")).json()["answer"] == 13
            assert (await client.delete(f"/environments/{env}")).json() == {"leftovers": []}

        restored = create_app(manager, run, data_dir=tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restored), base_url="http://control") as client:
            assert (await client.get(f"/sessions/{identifier}/result")).json()["verifier"] == {"success": True}
            assert UUID((await client.get("/sessions")).json()[0]["session_id"]) == UUID(identifier)

    asyncio.run(scenario())


def test_only_public_catalogue_and_known_grids_are_served(tmp_path):
    async def run(*args):
        raise AssertionError("No objective should run")

    results = tmp_path / "results"
    (results / "smoke").mkdir(parents=True)
    (results / "smoke" / "summary.json").write_text('{"trials": 5}', encoding="utf-8")
    api = create_app(FakeEnvManager(), run, data_dir=tmp_path / "sessions", results_dir=results)
    with TestClient(api) as client:
        assert "orders.md" in client.get("/apps/shopsim/docs").json()
        assert client.get("/apps/shopsim/docs/orders.md").status_code == 200
        assert client.get("/apps/shopsim/docs/%2e%2e/%2e%2e/README.md").status_code == 404
        assert client.get("/apps/unknown/objectives").status_code == 404
        assert client.get("/results").json() == ["smoke"]
        assert client.get("/results/smoke").json() == {"trials": 5}
        assert client.get("/results/unknown").status_code == 404
    assert not list(Path(tmp_path / "sessions").glob("*/session.json"))


def test_completed_registry_exposes_versions_and_slot_diffs(tmp_path):
    from agentos.registry import Registry
    from tests.agentos.test_registry import revision

    registry_path = tmp_path / "tools.sqlite"
    registry = Registry(registry_path)
    old = revision("0.1.0", passed=False)
    new = revision("0.1.1", body="return {'count': 2}")
    registry.save(old)
    registry.save(new)
    registry.register(new.spec.tool_name, new.spec.version)

    async def run(request, session_id, emit):
        EventBus(session_id, emit).emit("run.submitted")
        return OperatorResult(outcome="submitted", registry_path=registry_path)

    app = create_app(FakeEnvManager(), run, data_dir=tmp_path / "sessions")
    with TestClient(app) as client:
        env = client.post("/environments", json={}).json()["env_id"]
        client.post(f"/environments/{env}/agent", json={})
        session_id = client.post("/sessions", json={"env_id": env, "objective_id": "shopsim-platinum-maharashtra"}).json()["session_id"]
        stream = client.get(f"/sessions/{session_id}/events")
        assert "event: finished" in stream.text
        assert client.get("/tools", params={"session_id": session_id}).json() == [old.spec.tool_name]
        versions = client.get(f"/tools/{old.spec.tool_name}/versions", params={
            "session_id": session_id, "before": "0.1.0", "after": "0.1.1",
        }).json()
        assert [entry["lifecycle"] for entry in versions["versions"]] == ["TESTED", "REGISTERED"]
        assert "+return {'count': 2}" in versions["diff"]["tool_body"]


def test_an_agent_launched_without_budgets_gets_the_recording_budgets(tmp_path):
    """The Control Centre sends no budgets; the harness defaults (12k tokens) cannot finish a 4B write run."""
    from agentos.api import DEFAULT_AGENT_BUDGETS

    async def scenario():
        app = create_app(FakeEnvManager(), None, data_dir=tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control") as client:
            env = (await client.post("/environments", json={})).json()["env_id"]
            plain = (await client.post(f"/environments/{env}/agent", json={})).json()
            assert plain["agent"]["budgets"] == DEFAULT_AGENT_BUDGETS
            env2 = (await client.post("/environments", json={})).json()["env_id"]
            chosen = (await client.post(f"/environments/{env2}/agent", json={"budgets": {"steps": 30}})).json()
            assert chosen["agent"]["budgets"] == {**DEFAULT_AGENT_BUDGETS, "steps": 30}

    asyncio.run(scenario())
