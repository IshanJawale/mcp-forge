"""FactorySim control plane: twin view, operator actions, chat -> objective, env.twin events, replay."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx

from agentos.api import OperatorResult, create_app
from agentos.api.factory import match_objective, twin_compact
from agentos.apps import load_objectives
from agentos.env.fake_manager import FakeEnvManager
from agentos.events import Event, EventBus
from experiments.control import build_app

M2 = [{"action": "fault", "machine_id": "M2-REFLOW-A", "mode": "overheat", "at_tick": 0},
      {"action": "tick", "steps": 12}]


async def finish_run(request, session_id, emit):
    bus = EventBus(session_id, emit)
    bus.emit("session.started")
    bus.emit("run.submitted", payload={"answer": None})
    return OperatorResult(outcome="submitted", verifier={"success": True})


def run_with(tmp_path, body, run=finish_run, **kwargs):
    manager = FakeEnvManager()
    app = create_app(manager, run, data_dir=tmp_path, **kwargs)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control") as client:
            env = (await client.post("/environments", json={"app": "factorysim", "scenario": M2})).json()["env_id"]
            await client.post(f"/environments/{env}/agent", json={})
            return await body(client, manager, env)

    return asyncio.run(go())


def machine(view, machine_id):
    return next(m for m in view["machines"] if m["id"] == machine_id)


def test_twin_view_has_layout_clock_and_the_launch_scenario(tmp_path):
    async def body(client, manager, env):
        view = (await client.get(f"/factory/{env}/state")).json()
        assert machine(view, "M2-REFLOW-A")["status"] == "FAILED"
        assert all(isinstance(m["x"], float | int) for m in view["machines"])
        assert all("x" in j and "y" in j for j in view["junctions"])
        assert view["running"] is False and view["speed_multiplier"] == 1.0
        assert "audit" not in view and "scenario" not in view

    run_with(tmp_path, body)


def test_the_twin_pump_emits_only_when_the_plant_changes(tmp_path):
    from agentos.api.factory import FactoryControl

    async def body(client, manager, env):
        control = FactoryControl(manager, lambda _env: False)
        seen: list[dict] = []
        task = asyncio.create_task(control.pump(env, seen.append, interval=0.01))
        await asyncio.sleep(0.15)
        assert len(seen) == 1
        await manager.simenv(env, "live").tick(3)
        await asyncio.sleep(0.15)
        task.cancel()
        assert [e["tick"] for e in seen] == [seen[0]["tick"], seen[0]["tick"] + 3]

    run_with(tmp_path, body)


def test_fault_is_mirrored_to_staging_and_tools_start_empty(tmp_path):
    async def body(client, manager, env):
        response = await client.post(f"/factory/{env}/fault", json={"machine_id": "M5-PRESS-B", "mode": "jam"})
        assert response.status_code == 200 and machine(response.json(), "M5-PRESS-B")["status"] == "FAILED"
        live, staging = manager.simenv(env, "live"), manager.simenv(env, "staging")
        assert (await live.config())["scenario"] == (await staging.config())["scenario"]
        assert await live.snapshot() == await staging.snapshot()
        bad = await client.post(f"/factory/{env}/fault", json={"machine_id": "M9", "mode": "jam"})
        assert bad.status_code == 404
        assert (await client.get(f"/factory/{env}/tools")).json() == {"generated": []}
        reset = (await client.post(f"/factory/{env}/reset")).json()
        assert machine(reset, "M5-PRESS-B")["status"] != "FAILED" and machine(reset, "M2-REFLOW-A")["status"] == "FAILED"
        assert await live.snapshot() == await staging.snapshot()

    run_with(tmp_path, body)


def test_operator_actions_are_locked_during_a_run_and_the_clock_is_stopped_first(tmp_path):
    release = asyncio.Event()
    seen = {}

    async def slow(request, session_id, emit):
        seen["clock"] = (await seen["live"].config())["clock"]["running"]
        EventBus(session_id, emit).emit("session.started")
        await release.wait()
        EventBus(session_id, emit).emit("run.submitted", payload={})
        return OperatorResult(outcome="submitted", verifier={"success": True})

    async def body(client, manager, env):
        seen["live"] = manager.simenv(env, "live")
        assert (await client.post(f"/factory/{env}/clock", json={"running": True, "speed": 2})).json()["running"]
        started = await client.post("/sessions", json={"env_id": env, "objective_id": "factorysim-recover-m2-overheat"})
        assert started.status_code == 202
        for path, payload in (("fault", {"machine_id": "M5-PRESS-B", "mode": "jam"}), ("clock", {"running": True}),
                              ("reset", None)):
            assert (await client.post(f"/factory/{env}/{path}", json=payload)).status_code == 409
        release.set()
        for _ in range(100):
            if (await client.get(f"/sessions/{started.json()['session_id']}")).json()["status"] != "RUNNING":
                break
            await asyncio.sleep(0.05)
        assert seen["clock"] is False
        assert (await client.post(f"/factory/{env}/clock", json={"running": False})).status_code == 200

    run_with(tmp_path, body, run=slow)


def test_chat_maps_messages_to_public_objectives():
    objectives = load_objectives("factorysim")
    cases = {
        "M2 overheated, recover the line": "factorysim-recover-m2-overheat",
        "the press jammed on M5 - restore production": "factorysim-recover-m5-jam",
        "Which machine is offline?": "factorysim-offline-machine",
        "how many SENSOR-MOD batches are completed": "factorysim-sensor-batches-completed",
        "by how much is throughput below baseline": "factorysim-throughput-gap",
        "hello there": None,
        "recover production": None,
    }
    for message, want in cases.items():
        assert match_objective(message, objectives, []) == want, message
    assert match_objective("recover production", objectives, ["M5-PRESS-B"]) == "factorysim-recover-m5-jam"


def test_chat_starts_a_normal_session_or_lists_objectives(tmp_path):
    async def body(client, manager, env):
        none = (await client.post(f"/factory/{env}/chat", json={"message": "tell me a joke"})).json()
        assert none["matched"] is None and len(none["objectives"]) == 5
        hit = (await client.post(f"/factory/{env}/chat", json={"message": "M2 overheated, recover the line"})).json()
        assert hit["matched"] == "factorysim-recover-m2-overheat"
        assert hit["session"]["status"] == "RUNNING" and hit["session"]["env_id"] == env
        sid = hit["session"]["session_id"]
        for _ in range(100):
            if (await client.get(f"/sessions/{sid}")).json()["status"] != "RUNNING":
                break
            await asyncio.sleep(0.05)
        text = (await client.get(f"/sessions/{sid}/events")).text
        types = [json.loads(line[6:]).get("type") for line in text.splitlines() if line.startswith("data: ")]
        assert "run.submitted" in types and "env.twin" in types

    run_with(tmp_path, body)


def test_session_events_contain_twin_snapshots_with_contiguous_seq(tmp_path):
    async def body(client, manager, env):
        started = await client.post("/sessions", json={"env_id": env, "objective_id": "factorysim-recover-m2-overheat"})
        sid = started.json()["session_id"]
        for _ in range(100):
            if (await client.get(f"/sessions/{sid}")).json()["status"] != "RUNNING":
                break
            await asyncio.sleep(0.05)
        text = (await client.get(f"/sessions/{sid}/events")).text
        events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        assert [e["seq"] for e in events[:-1]] == list(range(1, len(events)))
        twin = [e for e in events if e.get("type") == "env.twin"]
        assert twin and twin[0]["payload"]["tick"] >= 12
        assert {"machines", "lines", "junctions", "metrics", "alarms"} <= set(twin[0]["payload"])

    run_with(tmp_path, body)


def test_twin_compact_is_small():
    manager = FakeEnvManager()

    async def go():
        status = await manager.launch_app(__import__("agentos.env.manager", fromlist=["AppRequest"]).AppRequest(
            app="factorysim", scenario=M2))
        from agentos.api.factory import twin_view
        live = manager.simenv(status.env_id, "live")
        return twin_view(await live.snapshot(), await live.config())

    compact = twin_compact(asyncio.run(go()))
    assert len(json.dumps(compact)) < 6000 and len(compact["machines"]) == 6


def test_replay_of_a_factorysim_recording_drives_the_twin(tmp_path):
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    sid = uuid4()
    bus_events: list[Event] = []
    bus = EventBus(sid, bus_events.append)
    bus.emit("session.started")
    base = twin_compact_sample()
    for tick in (12, 20, 32):
        bus.emit("env.twin", agent_id="control", payload={**base, "tick": tick})
    bus.emit("run.submitted", payload={"answer": None})
    log = fixtures / "run.jsonl"
    log.write_text("\n".join(e.model_dump_json() for e in bus_events) + "\n", encoding="utf-8")
    manifest = [{"objective": "factorysim-recover-m2-overheat", "model": "builder-small", "log": str(log),
                 "status": "submitted", "answer": None, "verifier_success": True}]
    (fixtures / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    app = build_app(tmp_path / "data", replay_demo=True, fixtures=fixtures)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control") as client:
            env = (await client.post("/environments", json={"app": "factorysim", "scenario": M2})).json()["env_id"]
            await client.post(f"/environments/{env}/agent", json={})
            started = await client.post("/sessions", json={"env_id": env, "objective_id": "factorysim-recover-m2-overheat"})
            sid = started.json()["session_id"]
            for _ in range(200):
                if (await client.get(f"/sessions/{sid}")).json()["status"] != "RUNNING":
                    break
                await asyncio.sleep(0.05)
            text = (await client.get(f"/sessions/{sid}/events")).text
            return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]

    events = asyncio.run(go())
    assert [e["payload"]["tick"] for e in events if e.get("type") == "env.twin"] == [12, 20, 32]
    assert events[-1]["status"] == "VERIFIED"


def twin_compact_sample() -> dict:
    manager = FakeEnvManager()

    async def go():
        from agentos.api.factory import twin_view
        from agentos.env.manager import AppRequest
        status = await manager.launch_app(AppRequest(app="factorysim", scenario=M2))
        live = manager.simenv(status.env_id, "live")
        return twin_view(await live.snapshot(), await live.config())

    return twin_compact(asyncio.run(go()))


def test_tools_listing_reads_the_session_registry(tmp_path):
    from agentos.registry import Registry

    path = tmp_path / "empty.sqlite"
    Registry(path)  # an empty registry is a valid file

    async def with_registry(request, session_id, emit):
        result = await finish_run(request, session_id, emit)
        return result.model_copy(update={"registry_path": Path(path)})

    async def body(client, manager, env):
        started = await client.post("/sessions", json={"env_id": env, "objective_id": "factorysim-recover-m2-overheat"})
        for _ in range(100):
            if (await client.get(f"/sessions/{started.json()['session_id']}")).json()["status"] != "RUNNING":
                break
            await asyncio.sleep(0.05)
        assert (await client.get(f"/factory/{env}/tools")).json() == {"generated": []}

    run_with(tmp_path / "data", body, run=with_registry)


def test_staging_catches_up_with_a_live_plant_the_clock_ran_on(tmp_path):
    seen = {}

    def plant(snapshot):
        return {k: v for k, v in snapshot.items() if k != "scenario"}

    async def body(client, manager, env):
        live, staging = manager.simenv(env, "live"), manager.simenv(env, "staging")
        await live.tick(1234)  # what the realtime clock does between operator actions

        async def run(request, session_id, emit):
            seen["live"], seen["staging"] = await live.snapshot(), await staging.snapshot()
            return await finish_run(request, session_id, emit)

        app = create_app(manager, run, data_dir=tmp_path / "second")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://control") as second:
            objective = "factorysim-recover-m2-overheat"
            session = (await second.post("/sessions", json={"env_id": env, "objective_id": objective})).json()
            for _ in range(200):
                if (await second.get(f"/sessions/{session['session_id']}")).json()["status"] != "RUNNING":
                    break
                await asyncio.sleep(0.02)

    run_with(tmp_path, body)
    assert seen["live"]["tick"] > 1234 and plant(seen["staging"]) == plant(seen["live"])
