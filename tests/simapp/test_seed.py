from __future__ import annotations

from collections import defaultdict

from simapp.db import create_connection, snapshot
from simapp.seed import LOOKALIKE_SKU, RECALL_SKU, seed_database


def _snap(seed: int) -> dict:
    conn = create_connection()
    seed_database(conn, seed)
    return snapshot(conn)


SNAP = _snap(42)


def test_deterministic_for_same_seed():
    assert _snap(42) == SNAP


def test_different_seed_differs():
    other = _snap(7)
    assert other["customers"] != SNAP["customers"]


def test_sizes_are_demo_scale():
    assert len(SNAP["customers"]) == 520
    assert len(SNAP["orders"]) > 3000
    assert len(SNAP["order_items"]) > 5000
    assert len(SNAP["tickets"]) > 800
    assert len(SNAP["warehouses"]) == 6


def test_payment_refund_consistency():
    refunded = defaultdict(int)
    for r in SNAP["refunds"].values():
        refunded[r["payment_id"]] += r["amount"]
    for p in SNAP["payments"].values():
        assert p["refunded_amount"] == refunded[p["id"]]
        assert p["refunded_amount"] <= p["amount"]


def test_wallet_balances_match_ledger():
    bal = defaultdict(int)
    for t in SNAP["wallet_transactions"].values():
        bal[t["customer_id"]] += t["amount"]
    for c in SNAP["customers"].values():
        assert c["wallet_balance"] == bal[c["id"]]
        assert c["wallet_balance"] >= 0


def test_order_invariants():
    orders = SNAP["orders"]
    shipments = {s["order_id"] for s in SNAP["shipments"].values()}
    for o in orders.values():
        assert o["total"] == o["subtotal"] - o["discount"] + o["shipping_fee"]
        if o["status"] in ("DELIVERED", "RETURNED"):
            assert o["delivered_at"] and o["id"] in shipments
            assert o["delivered_at"] > o["placed_at"]
        if o["status"] in ("PLACED", "CONFIRMED", "PACKED"):
            assert o["delivered_at"] is None
        assert o["placed_at"] < "2026-04-01T04:30:00Z"


def test_inventory_invariants():
    for row in SNAP["inventory"].values():
        assert 0 <= row["reserved"] <= row["on_hand"]


def test_recall_scenario_present():
    products = {p["sku"]: p for p in SNAP["products"].values()}
    x1 = products[RECALL_SKU]
    assert x1["recalled"] == 1 and x1["active"] == 0
    assert products[LOOKALIKE_SKU]["recalled"] == 0
    x1_orders = {i["order_id"] for i in SNAP["order_items"].values() if i["product_id"] == x1["id"]}
    statuses = defaultdict(int)
    for oid in x1_orders:
        statuses[SNAP["orders"][oid]["status"]] += 1
    for s in ("PLACED", "CONFIRMED", "PACKED", "SHIPPED", "DELIVERED"):
        assert statuses[s] >= 2, statuses
