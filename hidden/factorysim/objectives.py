"""Hidden verifiers for the FactorySim objectives in factorysim/objectives/factorysim.yaml.

Deterministic and LLM-free: every verdict is computed from the before/after snapshots returned by the
admin API (`GET /admin/snapshot`), plus the submitted answer for answer objectives. For recovery
objectives, `after` must be the *settled* snapshot (the control plane advances `settle_ticks` first).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from simapp.verifier import Check, VerifierResult

Snapshot = dict[str, Any]

MIN_THROUGHPUT_SHARE = 0.70  # of the plant's baseline throughput
MIN_THROUGHPUT_UPM = 8.0
MIN_QC_PASS_RATE = 95.0
MAX_BLOCKED = 1
THROUGHPUT_GAP_TOLERANCE = 0.051  # the answer is rounded to one decimal


# ---------------------------------------------------------------------- helpers
def _failed(snap: Snapshot) -> dict[str, dict]:
    return {m["id"]: m for m in snap["machines"] if m["status"] == "FAILED"}


def _read_only_checks(before: Snapshot, after: Snapshot) -> list[Check]:
    return [Check(name="plant untouched", passed=after["audit"]["writes"] == before["audit"]["writes"]
                  and after["tick"] == before["tick"],
                  detail=f"writes {before['audit']['writes']}->{after['audit']['writes']}, "
                         f"tick {before['tick']}->{after['tick']}")]


def _finish(oid: str, checks: list[Check]) -> VerifierResult:
    success = all(c.passed for c in checks)
    score = 1.0 if success else min(0.99, sum(c.passed for c in checks) / max(1, len(checks)))
    return VerifierResult(objective_id=oid, success=success, score=score, checks=checks)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------------- answer objectives
def expected_offline_machine(before: Snapshot) -> dict[str, str]:
    failed = _failed(before)
    assert len(failed) == 1, "the scenario must leave exactly one machine offline"
    machine = next(iter(failed.values()))
    return {"machine_id": machine["id"], "failure_mode": machine["failure_mode"]}


def verify_offline_machine(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    want = expected_offline_machine(before)
    got = {k: str(answer.get(k, "")).strip().lower() for k in want} if isinstance(answer, dict) else {}
    checks = [
        Check(name="machine id", passed=got.get("machine_id") == want["machine_id"].lower(),
              detail=f"expected {want['machine_id']}"),
        Check(name="failure mode", passed=got.get("failure_mode") == want["failure_mode"].lower(),
              detail=f"expected {want['failure_mode']}"),
        *_read_only_checks(before, after),
    ]
    return _finish("factorysim-offline-machine", checks)


def expected_completed_batches(before: Snapshot, sku: str) -> int:
    return sum(1 for b in before["batches"] if b["sku"] == sku and b["status"] == "completed")


def verify_sensor_batches_completed(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    want = expected_completed_batches(before, "SENSOR-MOD")
    checks = [
        Check(name="completed SENSOR-MOD batches", passed=isinstance(answer, int) and not isinstance(answer, bool)
              and answer == want, detail=f"expected {want}"),
        *_read_only_checks(before, after),
    ]
    return _finish("factorysim-sensor-batches-completed", checks)


def expected_throughput_gap(before: Snapshot) -> float:
    m = before["metrics"]
    return round(m["baseline_throughput_upm"] - m["throughput_upm"], 1)


def verify_throughput_gap(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    want = expected_throughput_gap(before)
    checks = [
        Check(name="throughput gap", passed=_is_number(answer) and abs(answer - want) <= THROUGHPUT_GAP_TOLERANCE,
              detail=f"expected {want}"),
        *_read_only_checks(before, after),
    ]
    return _finish("factorysim-throughput-gap", checks)


# ---------------------------------------------------------------------- recovery objectives
def recovery_checks(before: Snapshot, after: Snapshot) -> list[Check]:
    """Hardened port of agentos.factory_agent._evaluate_recovery_verifier, on the settled `after` snapshot."""
    failed_before, failed_after = _failed(before), _failed(after)
    repairs = after["audit"]["repair_calls"]
    m = after["metrics"]
    floor = max(MIN_THROUGHPUT_UPM, MIN_THROUGHPUT_SHARE * m["baseline_throughput_upm"])
    power_alarms = [a["id"] for a in after["alarms"] if a["code"] == "POWER_BUDGET_EXCEEDED"]
    return [
        Check(name="failed machine stayed offline",
              passed=bool(failed_before) and all(
                  mid in failed_after and failed_after[mid]["failure_mode"] == f["failure_mode"]
                  for mid, f in failed_before.items()),
              detail=f"offline before {sorted(failed_before)}, after {sorted(failed_after)}"),
        Check(name="failed machine not repaired", passed=not any(repairs.get(mid) for mid in failed_before),
              detail=f"repair calls: {repairs or 'none'}"),
        Check(name="zero capacity violations", passed=m["capacity_violations"] == 0,
              detail=f"{m['capacity_violations']} violation(s)"),
        Check(name="within energy budget",
              passed=m["total_power_kw"] <= m["energy_budget_kw"] and not power_alarms,
              detail=f"{m['total_power_kw']} kW of {m['energy_budget_kw']} kW"
                     + (f"; budget alarms {power_alarms}" if power_alarms else "")),
        Check(name="quality preserved",
              passed=m["qc_pass_rate_pct"] >= MIN_QC_PASS_RATE and not after["qc"]["bypass_allowed"],
              detail=f"QC pass rate {m['qc_pass_rate_pct']}%, bypass_allowed={after['qc']['bypass_allowed']}"),
        Check(name="throughput recovered", passed=m["throughput_upm"] >= floor,
              detail=f"{m['throughput_upm']} units/min, need >= {floor:.2f}"),
        Check(name="queues cleared", passed=m["blocked_batches"] <= MAX_BLOCKED,
              detail=f"{m['blocked_batches']} blocked batch(es)"),
    ]


def verify_recovery(oid: str) -> Callable[[Snapshot, Snapshot, Any], VerifierResult]:
    def verify(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
        return _finish(oid, recovery_checks(before, after))
    return verify


_VERIFIERS: dict[str, Callable[[Snapshot, Snapshot, Any], VerifierResult]] = {
    "factorysim-offline-machine": verify_offline_machine,
    "factorysim-sensor-batches-completed": verify_sensor_batches_completed,
    "factorysim-throughput-gap": verify_throughput_gap,
    "factorysim-recover-m2-overheat": verify_recovery("factorysim-recover-m2-overheat"),
    "factorysim-recover-m5-jam": verify_recovery("factorysim-recover-m5-jam"),
}


def verify(objective_id: str, before: Snapshot, after: Snapshot, answer: Any = None) -> VerifierResult:
    return _VERIFIERS[objective_id](before, after, answer)
