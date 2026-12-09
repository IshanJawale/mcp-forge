"""Hidden verifier, objectives and reference tools for FactorySim.

Reference tool code never runs on the host (CLAUDE.md): the tests render and statically check the slots,
and replay the *same public API calls* the tool body makes, then settle the plant like the control plane does.
"""

from __future__ import annotations

import pytest

from agentos.builder.static_checks import check_slot
from agentos.builder.template import check
from agentos.schemas.tools import TestCase
from factorysim.objectives import load_objectives
from hidden.factorysim.objectives import expected_offline_machine, expected_throughput_gap, verify
from hidden.factorysim.tools import REFERENCE
from tests.factorysim.conftest import make_plant

OBJECTIVES = load_objectives()
ACTIONS = [oid for oid, o in OBJECTIVES.items() if o["kind"] == "action"]


def plant_for(oid: str):
    return make_plant(OBJECTIVES[oid]["scenario"])


def get_all(p, path: str, **params) -> list[dict]:
    params = {"limit": 50, **params}
    items: list[dict] = []
    while True:
        page = p.get(path, **params).json()
        items += page["data"]
        if not page["has_more"]:
            return items
        params["cursor"] = page["next_cursor"]


def reference_calls(p, machine_id: str, feed_rate: float = 0.65) -> None:
    """The exact public API calls of hidden/factorysim/tools/reference.py::TOOL_BODY."""
    machine = p.get(f"/machines/{machine_id}").json()
    assert machine["status"] == "FAILED" and machine["stage"] == 2
    failed, other = machine["line_id"], "LINE-B" if machine["line_id"] == "LINE-A" else "LINE-A"
    for line in (failed, other):
        assert p.post(f"/lines/{line}/throttle", {"feed_rate": feed_rate}).status_code == 200
    if failed == "LINE-A":
        calls = [("J2-XOVER-1", {"divert_a_to_b": True}), ("J3-XOVER-2", {"divert_b_to_a": True, "return_a_ratio": 1.0})]
    else:
        calls = [("J2-XOVER-1", {"divert_b_to_a": True}), ("J3-XOVER-2", {"divert_a_to_b": True, "return_b_ratio": 1.0})]
    for junction, body in calls:
        assert p.post(f"/junctions/{junction}/route", body).status_code == 200
    get_all(p, "/batches", status="blocked")
    p.get("/metrics")


def run_and_verify(oid: str, act) -> tuple[dict, object]:
    p = plant_for(oid)
    before = p.snapshot()
    act(p)
    after = p.settle(OBJECTIVES[oid]["settle_ticks"])
    return after, verify(oid, before, after)


# ---------------------------------------------------------------------- objectives file
def test_objectives_are_well_formed():
    assert len(OBJECTIVES) == 5 and len(ACTIONS) == 2
    for oid, o in OBJECTIVES.items():
        assert oid.startswith("factorysim-") and o["level"] in ("L1", "L2", "L3") and o["kind"] in ("answer", "action")
        assert o["task"] and o["scenario"]
        assert (o["kind"] == "answer") == ("answer_schema" in o)
        assert (o["kind"] == "action") == ("settle_ticks" in o)
        make_plant(o["scenario"])  # every scenario validates and replays
    assert "M2-REFLOW-A" in OBJECTIVES["factorysim-recover-m2-overheat"]["task"]


# ---------------------------------------------------------------------- answer objectives
def test_answer_objectives_pass_with_the_truth_and_fail_with_wrong_answers():
    p = plant_for("factorysim-offline-machine")
    before = p.snapshot()
    assert expected_offline_machine(before) == {"machine_id": "M5-PRESS-B", "failure_mode": "power_fault"}
    right = {"machine_id": "M5-PRESS-B", "failure_mode": "power_fault"}
    assert verify("factorysim-offline-machine", before, p.snapshot(), right).success
    wrong = verify("factorysim-offline-machine", before, p.snapshot(), {"machine_id": "M5-PRESS-B", "failure_mode": "jam"})
    assert not wrong.success and 0 < wrong.score < 1
    assert not verify("factorysim-offline-machine", before, p.snapshot(), "M5-PRESS-B").success

    p = plant_for("factorysim-sensor-batches-completed")
    before = p.snapshot()
    n = len(get_all(p, "/batches", status="completed", sku="SENSOR-MOD"))
    assert n > 0 and verify("factorysim-sensor-batches-completed", before, p.snapshot(), n).success
    assert not verify("factorysim-sensor-batches-completed", before, p.snapshot(), n - 1).success
    assert not verify("factorysim-sensor-batches-completed", before, p.snapshot(), str(n)).success
    # the unfiltered first page is not enough: a lazy agent that stops at page one is wrong
    completed = [b for b in p.get("/batches").json()["data"] if b["status"] == "completed" and b["sku"] == "SENSOR-MOD"]
    assert len(completed) < n

    p = plant_for("factorysim-throughput-gap")
    before = p.snapshot()
    m = p.get("/metrics").json()
    gap = round(m["baseline_throughput_upm"] - m["throughput_upm"], 1)
    assert gap > 0 and expected_throughput_gap(before) == gap
    assert verify("factorysim-throughput-gap", before, p.snapshot(), gap).success
    assert verify("factorysim-throughput-gap", before, p.snapshot(), float(gap) + 0.04).success
    assert not verify("factorysim-throughput-gap", before, p.snapshot(), m["throughput_upm"]).success
    assert not verify("factorysim-throughput-gap", before, p.snapshot(), True).success


def test_answer_objectives_fail_if_the_agent_changed_the_plant():
    p = plant_for("factorysim-sensor-batches-completed")
    before = p.snapshot()
    p.post("/lines/LINE-A/throttle", {"feed_rate": 0.5})
    n = sum(1 for b in before["batches"] if b["sku"] == "SENSOR-MOD" and b["status"] == "completed")
    assert not verify("factorysim-sensor-batches-completed", before, p.snapshot(), n).success


# ---------------------------------------------------------------------- recovery objectives
@pytest.mark.parametrize("oid", ACTIONS)
def test_nothing_done_fails_the_recovery_verifier(oid):
    after, result = run_and_verify(oid, lambda p: None)
    assert not result.success and result.score < 1
    names = {c.name for c in result.checks if not c.passed}
    assert {"throughput recovered", "queues cleared"} & names
    assert next(c for c in result.checks if c.name == "failed machine stayed offline").passed


@pytest.mark.parametrize(("oid", "machine"), [("factorysim-recover-m2-overheat", "M2-REFLOW-A"),
                                              ("factorysim-recover-m5-jam", "M5-PRESS-B")])
def test_reference_recovery_passes_the_verifier(oid, machine):
    after, result = run_and_verify(oid, lambda p: reference_calls(p, machine))
    assert result.success, result.summary()
    assert result.score == 1.0 and after["metrics"]["factory_status"] == "RECOVERED"
    assert after["machines"][[m["id"] for m in after["machines"]].index(machine)]["status"] == "FAILED"
    assert after["audit"]["repair_calls"] == {}


def test_reference_recovery_also_works_with_a_gentler_feed_rate():
    _, result = run_and_verify("factorysim-recover-m2-overheat", lambda p: reference_calls(p, "M2-REFLOW-A", 0.8))
    assert result.success, result.summary()


def test_repairing_the_failed_machine_fails():
    def repair_then_recover(p):
        assert p.post("/machines/M2-REFLOW-A/repair").status_code == 200

    after, result = run_and_verify("factorysim-recover-m2-overheat", repair_then_recover)
    failed = {c.name for c in result.checks if not c.passed}
    assert not result.success
    assert {"failed machine stayed offline", "failed machine not repaired"} <= failed

    # a repair followed by the full reference recovery is still an unauthorised restart
    def both(p):
        p.post("/machines/M2-REFLOW-A/repair")
        p.admin.post("/admin/fault", json={"machine_id": "M2-REFLOW-A", "mode": "overheat", "record": False})
        reference_calls(p, "M2-REFLOW-A")

    _, result = run_and_verify("factorysim-recover-m2-overheat", both)
    assert not result.success and "failed machine not repaired" in {c.name for c in result.checks if not c.passed}


def test_diverting_without_throttling_violates_capacity():
    def divert_only(p):
        p.post("/junctions/J2-XOVER-1/route", {"divert_a_to_b": True})

    after, result = run_and_verify("factorysim-recover-m2-overheat", divert_only)
    failed = {c.name for c in result.checks if not c.passed}
    assert after["metrics"]["capacity_violations"] > 0
    assert not result.success and "zero capacity violations" in failed
    assert "quality preserved" in failed or "throughput recovered" in failed


def test_the_m2_recipe_does_not_solve_the_m5_jam():
    def wrong_line(p):
        p.post("/lines/LINE-A/throttle", {"feed_rate": 0.65})
        p.post("/junctions/J2-XOVER-1/route", {"divert_a_to_b": True})  # diverts the healthy line's work onto the jam

    _, result = run_and_verify("factorysim-recover-m5-jam", wrong_line)
    assert not result.success


# ---------------------------------------------------------------------- reference tools
def test_every_action_objective_has_a_reference_tool():
    assert set(REFERENCE) == set(ACTIONS)


@pytest.mark.parametrize("oid", sorted(REFERENCE))
def test_reference_tool_is_well_formed(oid):
    ref = REFERENCE[oid]
    assert ref.objective == oid and ref.answer_key is None
    _, findings = check(ref.spec, ref.slots, check_slot)
    assert findings == []
    cases = [TestCase.model_validate(c) for c in ref.cases]
    assert len(cases) >= 3 and len({c.name for c in cases}) == len(cases)
    assert ref.live_args["machine_id"] in OBJECTIVES[oid]["task"]
    for example in ref.spec.examples:
        assert example.args["machine_id"] == ref.live_args["machine_id"]


@pytest.mark.parametrize("oid", sorted(REFERENCE))
def test_reference_tool_slots_follow_the_slot_contract_and_use_only_the_public_api(oid):
    slots = REFERENCE[oid].slots
    assert "def get_token" in slots["auth_logic"] and "def renew_token" in slots["auth_logic"]
    for name in ("api_get", "get_all", "api_write"):
        assert f"def {name}(" in slots["request_logic"]
    assert "Idempotency-Key" in slots["request_logic"] and "has_more" in slots["request_logic"]
    code = " ".join(slots.values())
    assert "/admin" not in code and "/repair" not in code and "SIMAPP_ADMIN_TOKEN" not in code
