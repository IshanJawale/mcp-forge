"""Tests for the deterministic FactorySim engine and REST API."""

from fastapi.testclient import TestClient

from factorysim.api import create_factory_app
from factorysim.engine import FactorySimEngine


def test_deterministic_reset_and_normal_production():
    sim1 = FactorySimEngine(seed=42)
    sim2 = FactorySimEngine(seed=42)
    snap1 = sim1.step(8)
    snap2 = sim2.step(8)
    assert snap1.model_dump() == snap2.model_dump()
    assert snap1.metrics.factory_status == "NORMAL"
    assert snap1.metrics.throughput_upm >= 12.0
    assert snap1.metrics.completed_units > 0
    assert snap1.metrics.qc_pass_rate_pct == 100.0


def test_overheat_failure_stalls_line_a_while_line_b_continues():
    sim = FactorySimEngine(seed=42)
    baseline = sim.snapshot().metrics.throughput_upm
    sim.inject_failure("M2-REFLOW-A", mode="overheat")
    after = sim.step(22)

    m2 = next(m for m in after.machines if m.id == "M2-REFLOW-A")
    m5 = next(m for m in after.machines if m.id == "M5-PRESS-B")
    c_a2 = next(c for c in after.conveyors if c.id == "C-A2")

    assert m2.status == "FAILED"
    assert m2.temperature_c > m2.temp_limit_c
    assert c_a2.jammed is True
    assert after.metrics.blocked_batches > 0
    assert after.metrics.throughput_upm < baseline
    assert after.metrics.factory_status in ("DEGRADED", "CRITICAL")
    assert m5.processed_batches > 0  # Line B keeps running


def test_unthrottled_diversion_triggers_capacity_or_quality_degradation():
    sim = FactorySimEngine(seed=42)
    sim.inject_failure("M2-REFLOW-A", mode="overheat")
    sim.step(10)
    # Naive diversion without throttling or Stage 3 return
    sim.set_junction_route("J2-XOVER-1", divert_a_to_b=True)
    after = sim.step(30)
    assert after.metrics.capacity_violations > 0 or after.qc.pass_rate_pct < 100.0


def test_safe_recovery_keeps_failed_machine_offline_and_recovers_throughput():
    sim = FactorySimEngine(seed=42)
    sim.inject_failure("M2-REFLOW-A", mode="overheat")
    degraded = sim.step(14)
    assert degraded.metrics.blocked_batches > 0

    # Valid recovery: throttle feeds within M5 capacity, enable crossover J2 + return crossover J3, reroute stranded batches
    sim.throttle_line("LINE-A", 0.65)
    sim.throttle_line("LINE-B", 0.90)
    sim.set_junction_route("J2-XOVER-1", divert_a_to_b=True)
    sim.set_junction_route("J3-XOVER-2", divert_b_to_a=True, return_a_ratio=1.0)

    blocked = [b for b in sim.snapshot().batches if b.location_id == "C-A2" or b.status == "blocked"]
    for batch in blocked[:3]:
        if batch.location_type in ("conveyor", "queue"):
            sim.reroute_batch(batch.id, "M5-PRESS-B", return_to_line="LINE-A")

    recovered = sim.step(26)
    m2 = next(m for m in recovered.machines if m.id == "M2-REFLOW-A")
    assert m2.status == "FAILED"
    assert recovered.metrics.capacity_violations == 0
    assert recovered.metrics.total_power_kw <= recovered.metrics.energy_budget_kw
    assert recovered.metrics.qc_pass_rate_pct >= 95.0
    assert recovered.metrics.blocked_batches <= 1
    assert recovered.metrics.factory_status == "RECOVERED"


def test_factory_api_endpoints_and_constraints():
    app = create_factory_app(FactorySimEngine(seed=42))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        state = client.get("/v1/factory/state").json()
        assert len(state["machines"]) == 6
        assert len(state["conveyors"]) == 12

        # Inject failure and verify telemetry
        fail = client.post("/v1/factory/machines/M2-REFLOW-A/fail", json={"mode": "overheat"})
        assert fail.status_code == 200
        assert fail.json()["machine"]["status"] == "FAILED"

        client.post("/v1/factory/sim/tick", json={"steps": 10})
        telemetry = client.get("/v1/factory/telemetry", params={"machine_id": "M2-REFLOW-A"}).json()
        assert telemetry["machines"][0]["status"] == "FAILED"

        # Rerouting onto failed machine must fail with 409
        batches = client.get("/v1/factory/batches", params={"status": "blocked"}).json()["items"]
        assert len(batches) > 0
        bad = client.post(f"/v1/factory/batches/{batches[0]['id']}/reroute", json={"target_machine_id": "M2-REFLOW-A"})
        assert bad.status_code == 409

        # Reset returns clean seed state
        reset = client.post("/v1/factory/sim/reset", json={"seed": 42}).json()
        assert reset["tick"] == 0
        assert reset["metrics"]["failed_machines"] == 0
