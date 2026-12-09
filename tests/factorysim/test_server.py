"""FactorySim server contract: public/admin split, auth, idempotency, pagination, clock, scenario, snapshots."""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from agentos.env.simenv import AppStats, ResetResult
from factorysim import fresh_snapshot
from factorysim.admin import create_admin_app
from factorysim.config import API_KEY, FactoryConfig
from factorysim.state import FactoryState
from tests.factorysim.conftest import M2_OVERHEAT, PREFIX, TOKEN, make_plant


def digest(snapshot: dict) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------------- auth and the public/admin split
def test_health_needs_no_key_and_everything_else_does(plant):
    bare = TestClient(plant.api.app)
    assert bare.get("/health").json() == {"status": "ok"}
    for path in ("/state", "/machines", "/batches", "/metrics", "/nope"):
        r = bare.get(PREFIX + path)
        assert r.status_code == 401
        assert r.json() == {"error": {"code": "invalid_api_key", "message": "missing or invalid X-API-Key header"}}
    assert bare.get(PREFIX + "/metrics", headers={"X-API-Key": "wrong"}).status_code == 401
    assert bare.post(PREFIX + "/machines/M1-SMT-A/repair", headers={"Idempotency-Key": "k"}).status_code == 401


def test_the_public_api_has_no_admin_or_sim_routes(plant):
    for method, path in [("get", "/admin/snapshot"), ("post", "/admin/reset"),
                         ("post", PREFIX + "/sim/tick"), ("post", PREFIX + "/sim/reset"),
                         ("post", PREFIX + "/sim/control"), ("post", PREFIX + "/machines/M2-REFLOW-A/fail")]:
        r = getattr(plant.api, method)(path, json={}, headers={"Idempotency-Key": "k"}) if method == "post" \
            else plant.api.get(path)
        assert r.status_code in (404, 405), path


def test_admin_requires_the_token(plant):
    bare = TestClient(plant.admin.app)
    for method, path in [("get", "/admin/health"), ("get", "/admin/config"), ("get", "/admin/snapshot"),
                         ("get", "/admin/stats"), ("post", "/admin/reset"), ("post", "/admin/tick")]:
        assert getattr(bare, method)(path).status_code == 401
        assert getattr(bare, method)(path, headers={"X-Admin-Token": "bad"}).status_code == 401
    assert plant.admin.get("/admin/health").json() == {"ok": True, "status": "ok", "app": "factorysim", "role": "live"}


def test_unknown_routes_and_bad_input_use_the_error_envelope(plant):
    assert plant.get("/nope").json()["error"]["code"] == "not_found"
    assert plant.api.delete(PREFIX + "/metrics").json()["error"]["code"] == "method_not_allowed"
    assert plant.get("/machines/M9").json()["error"]["code"] == "unknown_machine"
    assert plant.get("/batches", cursor="garbage").json()["error"]["code"] == "invalid_cursor"
    assert plant.get("/conveyors", jammed="maybe").status_code == 422
    bad = plant.post("/lines/LINE-A/throttle", {"feed_rate": 9})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "validation_error"
    assert plant.post("/lines/LINE-X/throttle", {"feed_rate": 1.0}).json()["error"]["code"] == "unknown_line"
    assert plant.post("/lines/LINE-A/throttle", {"feed_rate": 1.0, "extra": 1}).status_code == 422
    raw = plant.api.post(PREFIX + "/lines/LINE-A/throttle", content="{oops", headers={"Idempotency-Key": "k9"})
    assert raw.status_code == 400 and raw.json()["error"]["code"] == "invalid_json"


# ---------------------------------------------------------------------- reads
def test_read_shapes(plant):
    state = plant.get("/state").json()
    assert "batches" not in state and "seed" not in state and state["batch_count"] > 20
    assert len(plant.get("/machines").json()["data"]) == 6
    assert [m["id"] for m in plant.get("/machines", line_id="LINE-B").json()["data"]] == [
        "M4-SMT-B", "M5-PRESS-B", "M6-TEST-B"]
    machine = plant.get("/machines/M2-REFLOW-A").json()
    assert "x" not in machine and machine["max_queue"] == 3
    tel = plant.get("/telemetry", machine_id="M2-REFLOW-A").json()
    assert [m["machine_id"] for m in tel["machines"]] == ["M2-REFLOW-A"] and "alarms" in tel
    assert plant.get("/telemetry", machine_id="X").status_code == 404
    assert len(plant.get("/conveyors").json()["data"]) == 12
    assert len(plant.get("/junctions").json()["data"]) == 4
    assert set(plant.get("/inventory").json()) == {"raw_units", "wip_units", "wip_batches", "finished_units",
                                                   "scrapped_units"}
    assert plant.get("/qc").json()["bypass_allowed"] is False
    assert plant.get("/metrics").json()["factory_status"] == "NORMAL"


def test_batches_are_paginated_with_stable_cursors(plant):
    first = plant.get("/batches").json()
    assert len(first["data"]) == 20 and first["has_more"] and first["next_cursor"]
    assert len(plant.get("/batches", limit=500).json()["data"]) == 38  # fresh plant: all batches fit in one page
    plant.admin.post("/admin/tick", json={"steps": 40})
    capped = plant.get("/batches", limit=500).json()
    assert len(capped["data"]) == 50 and capped["has_more"]  # larger limits are reduced to 50
    first = plant.get("/batches").json()
    assert plant.get("/batches", limit=0).status_code == 422
    seen, page = [], first
    while True:
        seen += [b["id"] for b in page["data"]]
        if not page["has_more"]:
            break
        page = plant.get("/batches", cursor=page["next_cursor"]).json()
    assert page["next_cursor"] is None
    assert len(seen) == len(set(seen)) == plant.get("/state").json()["batch_count"]
    assert seen == sorted(seen, key=lambda i: int(i.split("-")[1]))
    done = plant.get("/batches", status="completed", limit=50).json()
    assert done["data"] and all(b["status"] == "completed" for b in done["data"])


# ---------------------------------------------------------------------- idempotency
def test_posts_require_an_idempotency_key(plant):
    r = plant.api.post(PREFIX + "/lines/LINE-A/throttle", json={"feed_rate": 0.5})
    assert r.status_code == 400 and r.json()["error"]["code"] == "idempotency_key_required"
    assert plant.get("/state").json()["lines"][0]["feed_rate"] == 1.0


def test_same_key_same_body_replays_without_reapplying(plant):
    first = plant.post("/lines/LINE-A/throttle", {"feed_rate": 0.5}, key="abc")
    tick = plant.get("/state").json()["tick"]
    again = plant.post("/lines/LINE-A/throttle", {"feed_rate": 0.5}, key="abc")
    assert again.status_code == 200 and again.json() == first.json()
    assert again.headers["Idempotent-Replay"] == "true" and "Idempotent-Replay" not in first.headers
    assert plant.get("/state").json()["tick"] == tick  # a replay does not advance the plant
    assert plant.admin.get("/admin/stats").json()["stats"]["writes_replayed"] == 1


def test_same_key_different_body_or_path_conflicts(plant):
    plant.post("/lines/LINE-A/throttle", {"feed_rate": 0.5}, key="abc")
    for path, body in [("/lines/LINE-A/throttle", {"feed_rate": 0.6}), ("/lines/LINE-B/throttle", {"feed_rate": 0.5})]:
        r = plant.post(path, body, key="abc")
        assert r.status_code == 409 and r.json()["error"]["code"] == "idempotency_conflict"
    assert plant.get("/state").json()["lines"][0]["feed_rate"] == 0.5


def test_failed_writes_are_not_remembered_and_do_not_advance_time(broken_plant):
    p = broken_plant
    tick = p.get("/state").json()["tick"]
    bad = p.post("/machines/M2-REFLOW-A/reroute-nothing", {}, key="k1")
    assert bad.status_code == 404
    r = p.post("/machines/M1-SMT-A/repair", key="k2")  # healthy machine
    assert r.status_code == 409 and r.json()["error"]["code"] == "machine_not_failed"
    assert p.get("/state").json()["tick"] == tick
    assert p.post("/junctions/J4-QC-MERGE/route", {"divert_a_to_b": True}).json()["error"]["code"] == \
        "unsupported_junction_option"
    assert p.post("/junctions/J2-XOVER-1/route", {}).status_code == 422
    assert p.post("/junctions/J9/route", {"divert_a_to_b": True}).status_code == 404
    again = p.post("/lines/LINE-A/throttle", {"feed_rate": 0.5}, key="k2")  # key from a failed request is free
    assert again.status_code == 200


# ---------------------------------------------------------------------- clock
def test_gets_never_advance_time_and_writes_advance_ticks_per_write():
    p = make_plant()
    before = p.snapshot()
    for path in ("/state", "/machines", "/telemetry", "/batches", "/metrics", "/conveyors", "/junctions"):
        p.get(path)
    assert digest(p.snapshot()) == digest(before)
    r = p.post("/lines/LINE-A/throttle", {"feed_rate": 0.8})
    assert r.json()["tick"] == before["tick"] + 1
    assert p.post("/lines/LINE-B/throttle", {"feed_rate": 0.8}).json()["tick"] == before["tick"] + 2

    p3 = make_plant(ticks_per_write=3)
    assert p3.post("/lines/LINE-A/throttle", {"feed_rate": 0.8}).json()["tick"] == 3


def test_same_seed_and_requests_give_identical_snapshots():
    def run() -> str:
        p = make_plant(M2_OVERHEAT)
        p.post("/lines/LINE-A/throttle", {"feed_rate": 0.65})
        p.get("/batches")
        p.post("/junctions/J2-XOVER-1/route", {"divert_a_to_b": True})
        p.admin.post("/admin/tick", json={"steps": 10})
        return digest(p.snapshot())

    assert run() == run()
    assert make_plant(seed=7).snapshot() != make_plant(seed=8).snapshot()


# ---------------------------------------------------------------------- admin
def test_reset_validates_as_simenv_models_and_clears_state(broken_plant):
    p = broken_plant
    p.post("/lines/LINE-A/throttle", {"feed_rate": 0.5}, key="abc")
    p.get("/metrics")
    stats = AppStats.model_validate(p.admin.get("/admin/stats").json())
    assert stats.request_seq == 2 and stats.stats["writes"] == 1 and stats.stats["reads"] == 1
    result = ResetResult.model_validate(p.admin.post("/admin/reset", json={"seed": 7}).json())
    assert result.config["seed"] == 7 and result.config["app"] == "factorysim"
    assert result.row_counts["machines"] == 6 and result.row_counts["conveyors"] == 12
    assert result.row_counts["junctions"] == 4 and result.row_counts["batches"] > 0
    stats = AppStats.model_validate(p.admin.get("/admin/stats").json())
    assert stats.request_seq == 0 and not any(stats.stats.values()) and stats.flaky_counts == {}
    assert p.post("/lines/LINE-A/throttle", {"feed_rate": 0.9}, key="abc").status_code == 200  # store cleared
    assert p.admin.post("/admin/reset", json={"version": "v3"}).status_code == 422
    assert p.admin.post("/admin/reset", json={"scenario": [{"action": "explode"}]}).status_code == 422


def test_config_version_and_clock(plant):
    cfg = plant.admin.get("/admin/config").json()
    assert cfg == {"app": "factorysim", "seed": 42, "version": "v1", "role": "live", "ticks_per_write": 1,
                   "clock": {"running": False, "speed": 1.0}, "scenario": []}
    assert plant.admin.post("/admin/version", json={"version": "v2"}).json() == {"version": "v2"}
    assert plant.admin.post("/admin/version", json={"version": "v9"}).status_code == 422
    assert plant.admin.get("/admin/config").json()["version"] == "v2"
    assert plant.admin.post("/admin/clock", json={"speed": 2.0}).json() == {"clock": {"running": False, "speed": 2.0}}
    ticked = plant.admin.post("/admin/tick", json={"steps": 5}).json()
    assert ticked["throughput_upm"] >= 0 and plant.get("/state").json()["tick"] == 5


def test_realtime_clock_ticks_only_when_started():
    import asyncio

    state = FactoryState(FactoryConfig())
    admin = create_admin_app(state, TOKEN)

    async def go() -> int:
        import httpx

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=admin), base_url="http://a",
                                     headers={"X-Admin-Token": TOKEN}) as c:
            await c.post("/admin/clock", json={"running": True, "speed": 8.0})
            await asyncio.sleep(0.5)
            await c.post("/admin/clock", json={"running": False})
            stopped = state.engine.tick_count
            await asyncio.sleep(0.3)
            assert state.engine.tick_count == stopped
            return stopped

    assert asyncio.run(go()) >= 1


def test_fault_is_recorded_in_the_scenario_and_replayed_by_reset(plant):
    staging = make_plant()
    plant.admin.post("/admin/tick", json={"steps": 6})
    r = plant.admin.post("/admin/fault", json={"machine_id": "M5-PRESS-B", "mode": "jam"})
    assert r.json()["machine"]["status"] == "FAILED"
    recorded = plant.admin.get("/admin/scenario").json()["scenario"]
    assert recorded == [{"action": "fault", "machine_id": "M5-PRESS-B", "mode": "jam", "at_tick": 6}]
    assert plant.admin.post("/admin/fault", json={"machine_id": "M5-PRESS-B", "mode": "jam", "record": False}).status_code == 200
    assert plant.admin.post("/admin/fault", json={"machine_id": "X", "mode": "jam"}).status_code == 404
    assert len(plant.admin.get("/admin/scenario").json()["scenario"]) == 1

    # staging copies the recorded scenario, and a reset reproduces the live fault
    assert staging.admin.post("/admin/scenario", json={"scenario": recorded}).json() == {"scenario": recorded}
    staging.admin.post("/admin/reset")
    plant.admin.post("/admin/reset")
    live, stage = plant.snapshot(), staging.snapshot()
    assert [m["status"] for m in stage["machines"]].count("FAILED") == 1
    assert live == stage
    # and the replay happens on every reset, not just the first
    staging.post("/lines/LINE-A/throttle", {"feed_rate": 0.5})
    staging.admin.post("/admin/reset")
    assert staging.snapshot() == stage


def test_fresh_snapshot_equals_admin_snapshot_after_reset(broken_plant):
    assert make_plant().snapshot() == fresh_snapshot(42)
    p = broken_plant
    p.post("/lines/LINE-A/throttle", {"feed_rate": 0.5})
    p.admin.post("/admin/reset")
    assert p.snapshot() == fresh_snapshot(42, M2_OVERHEAT)
    assert digest(p.snapshot()) == digest(fresh_snapshot(42, M2_OVERHEAT))
    p.admin.post("/admin/reset", json={"seed": 9})
    assert p.snapshot() == fresh_snapshot(9, M2_OVERHEAT)
    assert fresh_snapshot(9, M2_OVERHEAT) != fresh_snapshot(42, M2_OVERHEAT)


def test_snapshot_contains_what_the_verifier_needs(broken_plant):
    s = broken_plant.snapshot()
    assert {"tick", "machines", "batches", "metrics", "qc", "alarms", "audit", "scenario"} <= set(s)
    assert s["audit"] == {"writes": 0, "repair_calls": {}}
    assert s["metrics"]["failed_machines"] == 1 and s["metrics"]["blocked_batches"] > 0
    broken_plant.post("/machines/M2-REFLOW-A/repair")
    assert broken_plant.snapshot()["audit"] == {"writes": 1, "repair_calls": {"M2-REFLOW-A": 1}}


def test_the_default_api_key_constant():
    assert API_KEY == "sk_test_factorysim_7d41c2e9"


@pytest.mark.parametrize("seed", [1, 2])
def test_app_factories_are_independent(seed):
    a, b = make_plant(seed=seed), make_plant(seed=seed)
    a.post("/lines/LINE-A/throttle", {"feed_rate": 0.5})
    assert b.get("/state").json()["tick"] == 0
