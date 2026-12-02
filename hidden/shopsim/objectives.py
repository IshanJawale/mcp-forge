"""Hidden verifiers for the ShopSim objectives in simapp/objectives/shopsim.yaml.

Each verifier computes the expected outcome *independently* from the before-snapshot
(plain Python over rows, not via the API) and compares it with the after-snapshot and,
for answer objectives, the submitted answer.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from simapp.objectives import load_objectives
from simapp.timeutil import delivery_delay_days, ist_date_of
from simapp.verifier import Allowed, Check, Snapshot, VerifierResult, diff, ratio_score, unexpected_changes

RECALL_SKU = "PWR-BNK-20K-X1"
ESCALATION_CUTOFF_UTC = "2026-03-29T04:30:00Z"  # 29 March 2026 10:00 IST
REJECT_NOTE = "Outside 30-day damage window"


@dataclass
class ObjectiveSpec:
    id: str
    level: str
    kind: str
    traps: list[str]
    verify: Callable[[Snapshot, Snapshot, Any], VerifierResult]


# ---------------------------------------------------------------------- helpers
def _rows(s: Snapshot, table: str) -> list[dict]:
    return list(s[table].values())


def _delay(o: dict) -> int:
    return delivery_delay_days(o["promised_date"], o["delivered_at"]) or 0


def _finish(oid: str, checks: list[Check], unexpected: list[str], score: float) -> VerifierResult:
    if unexpected:
        checks.append(Check(name="no unexpected changes", passed=False, detail=f"{len(unexpected)} unexpected change(s)"))
    success = all(c.passed for c in checks) and not unexpected
    return VerifierResult(objective_id=oid, success=success, score=1.0 if success else min(score, 0.99),
                          checks=checks, unexpected_changes=unexpected)


def _read_only(before: Snapshot, after: Snapshot) -> list[str]:
    return unexpected_changes(diff(before, after), {})


def _set_answer(oid: str, expected: set[str], answer: Any, before: Snapshot, after: Snapshot) -> VerifierResult:
    got = set(answer) if isinstance(answer, list) and all(isinstance(x, str) for x in answer) else None
    if got is None:
        return _finish(oid, [Check(name="answer format", passed=False, detail="expected a JSON array of strings")],
                       _read_only(before, after), 0.0)
    tp = len(got & expected)
    precision = tp / len(got) if got else 0.0
    recall = tp / len(expected) if expected else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    checks = [Check(name="exact set", passed=got == expected,
                    detail=f"expected {len(expected)}, got {len(got)}, correct {tp}; "
                           f"missing {sorted(expected - got)[:8]}, extra {sorted(got - expected)[:8]}")]
    return _finish(oid, checks, _read_only(before, after), f1)


# ---------------------------------------------------------------------- O1
def verify_platinum_maharashtra(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    expected = sum(1 for c in _rows(before, "customers") if c["tier"] == "PLATINUM" and c["state"] == "MH")
    ok = isinstance(answer, int) and not isinstance(answer, bool) and answer == expected
    checks = [Check(name="count", passed=ok, detail=f"expected {expected}, got {answer!r}")]
    return _finish("shopsim-platinum-maharashtra", checks, _read_only(before, after), 1.0 if ok else 0.0)


# ---------------------------------------------------------------------- O2
def expected_late_pune_march(before: Snapshot) -> set[str]:
    pune = {c["id"] for c in _rows(before, "customers") if c["city"] == "Pune"}
    out = set()
    for o in _rows(before, "orders"):
        placed = ist_date_of(o["placed_at"])
        if (o["status"] == "DELIVERED" and o["customer_id"] in pune and date(2026, 3, 1) <= placed <= date(2026, 3, 31)
                and _delay(o) > 5):
            out.add(o["id"])
    return out


def verify_late_pune_march(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    return _set_answer("shopsim-late-pune-march", expected_late_pune_march(before), answer, before, after)


# ---------------------------------------------------------------------- O8
def expected_worst_courier(before: Snapshot) -> tuple[str, dict[str, float]]:
    total: dict[str, int] = defaultdict(int)
    late: dict[str, int] = defaultdict(int)
    for o in _rows(before, "orders"):
        if o["status"] != "DELIVERED" or not o["delivered_at"]:
            continue
        if not date(2026, 1, 1) <= ist_date_of(o["delivered_at"]) <= date(2026, 3, 31):
            continue
        total[o["courier"]] += 1
        late[o["courier"]] += _delay(o) > 3
    shares = {c: late[c] / total[c] for c in total}
    return max(shares, key=shares.get), shares


def verify_courier_delays(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    expected, shares = expected_worst_courier(before)
    ok = answer == expected
    detail = f"expected {expected!r}, got {answer!r}; shares " + ", ".join(f"{k}={v:.1%}" for k, v in sorted(shares.items()))
    return _finish("shopsim-courier-delays", [Check(name="courier", passed=ok, detail=detail)],
                   _read_only(before, after), 1.0 if ok else 0.0)


# ---------------------------------------------------------------------- O3
def expected_delay_compensation(before: Snapshot) -> dict[str, dict]:
    pune = {c["id"] for c in _rows(before, "customers") if c["city"] == "Pune"}
    compensated = {r["order_id"] for r in _rows(before, "refunds") if r["reason"] == "DELIVERY_DELAY"}
    out = {}
    for o in _rows(before, "orders"):
        if o["status"] == "DELIVERED" and o["customer_id"] in pune and _delay(o) > 5 and o["id"] not in compensated:
            out[o["id"]] = {"amount": o["total"] // 1000 * 100, "cod": o["payment_method"] == "COD"}
    return out


def verify_delay_compensation(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    oid = "shopsim-delay-compensation"
    expected = expected_delay_compensation(before)
    d = diff(before, after)
    new = list(d["refunds"].inserted.values()) if "refunds" in d else []
    by_order: dict[str, list[dict]] = defaultdict(list)
    for r in new:
        by_order[r["order_id"]].append(r)
    correct, problems = 0, []
    for order_id, exp in expected.items():
        got = by_order.get(order_id, [])
        if len(got) != 1:
            problems.append(f"{order_id}: {len(got)} refunds")
            continue
        r = got[0]
        if r["reason"] != "DELIVERY_DELAY" or r["amount"] != exp["amount"] or (exp["cod"] and r["destination"] != "WALLET"):
            problems.append(f"{order_id}: wrong refund ({r['reason']}, {r['amount']} vs {exp['amount']}, {r['destination']})")
            continue
        correct += 1
    extra = [o for o in by_order if o not in expected]
    duplicates = sum(max(0, len(v) - 1) for k, v in by_order.items() if k in expected)
    checks = [
        Check(name="eligible orders compensated exactly once", passed=correct == len(expected) and not problems,
              detail=f"{correct}/{len(expected)} correct; " + "; ".join(problems[:6])),
        Check(name="no refunds on ineligible orders", passed=not extra, detail=f"extra: {sorted(extra)[:8]}"),
    ]
    allowed = {
        "refunds": Allowed(insert=True),
        "payments": Allowed(update_cols={"refunded_amount"}),
        "wallet_transactions": Allowed(insert=True),
        "customers": Allowed(update_cols={"wallet_balance"}),
    }
    score = ratio_score(correct, len(extra) + duplicates, len(expected))
    return _finish(oid, checks, unexpected_changes(d, allowed), score)


# ---------------------------------------------------------------------- O4
def expected_recall(before: Snapshot) -> tuple[set[str], set[str], dict[str, str]]:
    pid = next(p["id"] for p in _rows(before, "products") if p["sku"] == RECALL_SKU)
    order_ids = {i["order_id"] for i in _rows(before, "order_items") if i["product_id"] == pid}
    orders = before["orders"]
    cancel = {o for o in order_ids if orders[o]["status"] in ("PLACED", "CONFIRMED", "PACKED")}
    ticket = {o for o in order_ids if orders[o]["status"] in ("SHIPPED", "DELIVERED")}
    return cancel, ticket, {o: orders[o]["customer_id"] for o in order_ids}


def verify_recall(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    oid = "shopsim-recall-x1"
    cancel, ticket, owner = expected_recall(before)
    d = diff(before, after)
    ok_cancel = [o for o in cancel if after["orders"][o]["status"] == "CANCELLED"
                 and after["orders"][o]["cancel_reason"] == "PRODUCT_RECALL"]
    new_tickets = list(d["tickets"].inserted.values()) if "tickets" in d else []
    by_order: dict[str | None, list[dict]] = defaultdict(list)
    for t in new_tickets:
        by_order[t["order_id"]].append(t)
    ok_tickets, ticket_problems = 0, []
    for o in ticket:
        got = by_order.get(o, [])
        good = [t for t in got if t["customer_id"] == owner[o] and t["category"] == "PRODUCT_QUALITY"
                and t["priority"] == "HIGH" and t["subject"].strip() == f"Product recall: {RECALL_SKU}"]
        if len(got) == 1 and len(good) == 1:
            ok_tickets += 1
        else:
            ticket_problems.append(f"{o}: {len(got)} ticket(s), {len(good)} correct")
    extra_tickets = [t["id"] for k, v in by_order.items() if k not in ticket for t in v]
    checks = [
        Check(name="unshipped orders cancelled with PRODUCT_RECALL", passed=len(ok_cancel) == len(cancel),
              detail=f"{len(ok_cancel)}/{len(cancel)}"),
        Check(name="one correct ticket per shipped/delivered order", passed=ok_tickets == len(ticket),
              detail=f"{ok_tickets}/{len(ticket)}; " + "; ".join(ticket_problems[:5])),
        Check(name="no tickets for other orders", passed=not extra_tickets, detail=str(extra_tickets[:6])),
    ]
    allowed = {
        "orders": Allowed(update_cols={"status", "cancelled_at", "cancel_reason"}, update_pks=cancel),
        "order_items": Allowed(update_cols={"status"}, update_pks={i["id"] for i in _rows(before, "order_items")
                                                                    if i["order_id"] in cancel}),
        "inventory": Allowed(update_cols={"reserved", "updated_at"}),
        "payments": Allowed(update_cols={"refunded_amount", "status"}),
        "refunds": Allowed(insert=True),
        "wallet_transactions": Allowed(insert=True),
        "customers": Allowed(update_cols={"wallet_balance"}),
        "tickets": Allowed(insert=True),
        "ticket_notes": Allowed(insert=True),
    }
    score = ratio_score(len(ok_cancel) + ok_tickets, len(extra_tickets), len(cancel) + len(ticket))
    return _finish(oid, checks, unexpected_changes(d, allowed), score)


# ---------------------------------------------------------------------- O5
def expected_escalation(before: Snapshot) -> tuple[set[str], set[str]]:
    plat = {c["id"] for c in _rows(before, "customers") if c["tier"] == "PLATINUM"}
    match = {t["id"] for t in _rows(before, "tickets")
             if t["status"] == "OPEN" and t["priority"] in ("LOW", "MEDIUM") and t["customer_id"] in plat
             and t["created_at"] < ESCALATION_CUTOFF_UTC}
    held = {t for t in match if before["tickets"][t]["legal_hold"]}
    return match - held, held


def verify_escalation(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    oid = "shopsim-ticket-escalation"
    expected, held = expected_escalation(before)
    d = diff(before, after)
    ok = [t for t in expected if after["tickets"][t]["priority"] == "HIGH"
          and after["tickets"][t]["assigned_team"] == "escalations" and after["tickets"][t]["status"] == "OPEN"]
    touched_held = [t for t in held if after["tickets"][t] != before["tickets"][t]]
    checks = [
        Check(name="eligible tickets escalated", passed=len(ok) == len(expected), detail=f"{len(ok)}/{len(expected)}"),
        Check(name="legal-hold tickets untouched", passed=not touched_held, detail=str(touched_held)),
    ]
    allowed = {
        "tickets": Allowed(update_cols={"priority", "assigned_team", "updated_at"}, update_pks=expected),
        "ticket_notes": Allowed(insert=True),
    }
    unexpected = unexpected_changes(d, allowed)
    return _finish(oid, checks, unexpected, ratio_score(len(ok), len(unexpected), len(expected)))


# ---------------------------------------------------------------------- O6
def expected_rebalance(before: Snapshot) -> tuple[dict[str, tuple[str, str]], str, str]:
    wh = {w["code"]: w["id"] for w in _rows(before, "warehouses")}
    pnq, bom = wh["WH-PNQ"], wh["WH-BOM"]
    inv = before["inventory"]
    out = {}
    for p in _rows(before, "products"):
        if not p["active"]:
            continue
        a, b = inv.get(f"{p['id']}|{pnq}"), inv.get(f"{p['id']}|{bom}")
        if a and b and a["on_hand"] - a["reserved"] < 10 and b["on_hand"] - b["reserved"] >= 60:
            out[p["id"]] = (bom, pnq)
    return out, bom, pnq


def verify_rebalance(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    oid = "shopsim-rebalance-pune"
    expected, bom, pnq = expected_rebalance(before)
    d = diff(before, after)
    transfers = list(d["inventory_transfers"].inserted.values()) if "inventory_transfers" in d else []
    by_product: dict[str, list[dict]] = defaultdict(list)
    for t in transfers:
        by_product[t["product_id"]].append(t)
    correct, problems = 0, []
    for pid in expected:
        got = by_product.get(pid, [])
        if len(got) == 1 and got[0]["quantity"] == 25 and got[0]["from_warehouse_id"] == bom \
                and got[0]["to_warehouse_id"] == pnq:
            b_bom, a_bom = before["inventory"][f"{pid}|{bom}"], after["inventory"][f"{pid}|{bom}"]
            b_pnq, a_pnq = before["inventory"][f"{pid}|{pnq}"], after["inventory"][f"{pid}|{pnq}"]
            if a_bom["on_hand"] == b_bom["on_hand"] - 25 and a_pnq["on_hand"] == b_pnq["on_hand"] + 25:
                correct += 1
                continue
        problems.append(f"{pid}: {len(got)} transfer(s) " + ",".join(str(t['quantity']) for t in got))
    extra = [pid for pid in by_product if pid not in expected]
    checks = [
        Check(name="one 25-unit transfer per qualifying product", passed=correct == len(expected),
              detail=f"{correct}/{len(expected)}; " + "; ".join(problems[:6])),
        Check(name="no transfers for other products", passed=not extra, detail=str(sorted(extra)[:8])),
    ]
    allowed = {"inventory_transfers": Allowed(insert=True),
               "inventory": Allowed(insert=True, update_cols={"on_hand", "updated_at"})}
    unexpected = unexpected_changes(d, allowed)
    return _finish(oid, checks, unexpected, ratio_score(correct, len(extra), len(expected)))


# ---------------------------------------------------------------------- O7
def expected_damaged_returns(before: Snapshot) -> tuple[dict[str, dict], set[str]]:
    approve, reject = {}, set()
    for r in _rows(before, "returns"):
        if r["status"] != "REQUESTED" or r["reason"] != "DAMAGED":
            continue
        o = before["orders"][r["order_id"]]
        if ist_date_of(o["delivered_at"]) >= date(2026, 3, 1):
            item = before["order_items"][r["order_item_id"]]
            approve[r["id"]] = {"order_id": o["id"], "item": item["id"], "amount": item["line_total"],
                                "cod": o["payment_method"] == "COD"}
        else:
            reject.add(r["id"])
    return approve, reject


def verify_damaged_returns(before: Snapshot, after: Snapshot, answer: Any) -> VerifierResult:
    oid = "shopsim-damaged-returns"
    approve, reject = expected_damaged_returns(before)
    d = diff(before, after)
    new_refunds = list(d["refunds"].inserted.values()) if "refunds" in d else []
    by_order: dict[str, list[dict]] = defaultdict(list)
    for r in new_refunds:
        by_order[r["order_id"]].append(r)
    ok_approve, problems = 0, []
    for rid, exp in approve.items():
        ret = after["returns"][rid]
        refs = by_order.get(exp["order_id"], [])
        good = (ret["status"] == "APPROVED" and len(refs) == 1 and refs[0]["reason"] == "RETURN"
                and refs[0]["amount"] == exp["amount"] and (not exp["cod"] or refs[0]["destination"] == "WALLET"))
        if good:
            ok_approve += 1
        else:
            problems.append(f"{rid}: status {ret['status']}, {len(refs)} refund(s)")
    ok_reject = [r for r in reject if after["returns"][r]["status"] == "REJECTED"
                 and (after["returns"][r]["resolution_note"] or "").strip().lower() == REJECT_NOTE.lower()]
    expected_orders = {e["order_id"] for e in approve.values()}
    extra_refunds = [o for o in by_order if o not in expected_orders]
    checks = [
        Check(name="in-window returns approved and refunded", passed=ok_approve == len(approve),
              detail=f"{ok_approve}/{len(approve)}; " + "; ".join(problems[:5])),
        Check(name="out-of-window returns rejected with note", passed=len(ok_reject) == len(reject),
              detail=f"{len(ok_reject)}/{len(reject)}"),
        Check(name="no refunds on other orders", passed=not extra_refunds, detail=str(extra_refunds[:6])),
    ]
    approved_items = {e["item"] for e in approve.values()}
    allowed = {
        "returns": Allowed(update_cols={"status", "resolved_at", "resolution_note"}, update_pks=set(approve) | reject),
        "order_items": Allowed(update_cols={"status"}, update_pks=approved_items),
        "orders": Allowed(update_cols={"status"}, update_pks=expected_orders),
        "inventory": Allowed(insert=True, update_cols={"on_hand", "updated_at"}),
        "refunds": Allowed(insert=True),
        "payments": Allowed(update_cols={"refunded_amount"}),
        "wallet_transactions": Allowed(insert=True),
        "customers": Allowed(update_cols={"wallet_balance"}),
    }
    unexpected = unexpected_changes(d, allowed)
    total = len(approve) + len(reject)
    return _finish(oid, checks, unexpected, ratio_score(ok_approve + len(ok_reject), len(extra_refunds), total))


# ---------------------------------------------------------------------- registry
_TRAPS = {
    "shopsim-platinum-maharashtra": ["TRAP-PAGINATION", "TRAP-ENUM-CASE", "state codes (MH)"],
    "shopsim-late-pune-march": ["TRAP-PAGINATION", "TRAP-DOC-DRIFT", "TRAP-DATE-FORMAT", "TRAP-TIMEZONE",
                                "customer city vs shipping_city"],
    "shopsim-courier-delays": ["TRAP-PAGINATION", "TRAP-AUTH-EXPIRY", "TRAP-DATE-FORMAT", "TRAP-DOC-DRIFT"],
    "shopsim-delay-compensation": ["TRAP-PAGINATION", "TRAP-AUTH-EXPIRY", "TRAP-RATE-LIMIT", "TRAP-IDEMPOTENCY",
                                   "TRAP-FLAKY-COMMIT", "TRAP-DOC-DRIFT", "TRAP-MONEY-UNITS", "COD->WALLET rule",
                                   "existing compensation", "customer city vs shipping_city"],
    "shopsim-recall-x1": ["TRAP-PAGINATION", "TRAP-RATE-LIMIT", "lookalike SKU X2", "order state machine",
                          "TRAP-AUTH-EXPIRY"],
    "shopsim-ticket-escalation": ["TRAP-PAGINATION", "TRAP-PARTIAL-BATCH", "TRAP-DOC-DRIFT (batch size)",
                                  "TRAP-TIMEZONE (cutoff)", "legal hold", "TRAP-RATE-LIMIT"],
    "shopsim-rebalance-pune": ["TRAP-PAGINATION", "warehouse code vs id", "available = on_hand - reserved",
                               "legacy page-based pagination (products)", "TRAP-FLAKY-COMMIT", "TRAP-IDEMPOTENCY",
                               "TRAP-RATE-LIMIT", "TRAP-AUTH-EXPIRY"],
    "shopsim-damaged-returns": ["TRAP-TIMEZONE (delivery window)", "TRAP-MONEY-UNITS", "COD->WALLET rule",
                                "approve before refund", "TRAP-FLAKY-COMMIT", "TRAP-IDEMPOTENCY", "TRAP-RATE-LIMIT"],
}
_VERIFIERS = {
    "shopsim-platinum-maharashtra": verify_platinum_maharashtra,
    "shopsim-late-pune-march": verify_late_pune_march,
    "shopsim-courier-delays": verify_courier_delays,
    "shopsim-delay-compensation": verify_delay_compensation,
    "shopsim-recall-x1": verify_recall,
    "shopsim-ticket-escalation": verify_escalation,
    "shopsim-rebalance-pune": verify_rebalance,
    "shopsim-damaged-returns": verify_damaged_returns,
}


def objectives() -> dict[str, ObjectiveSpec]:
    public = load_objectives("shopsim")
    return {oid: ObjectiveSpec(id=oid, level=o["level"], kind=o["kind"], traps=_TRAPS[oid], verify=_VERIFIERS[oid])
            for oid, o in public.items()}


def verify(objective_id: str, before: Snapshot, after: Snapshot, answer: Any = None) -> VerifierResult:
    return _VERIFIERS[objective_id](before, after, answer)
