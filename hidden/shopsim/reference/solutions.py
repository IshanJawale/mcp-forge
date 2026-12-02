"""Reference solutions for every ShopSim objective, using only the public API.

They double as a solvability check: tests/simapp/test_objectives.py runs each one on a
fresh app and requires the hidden verifier to pass. Version-aware so the same code works
after the v2 switch (field names differ).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date
from typing import Any

from hidden.shopsim.reference.client import RefClient
from simapp.timeutil import ist_date_of

RECALL_SKU = "PWR-BNK-20K-X1"
CUTOFF_UTC = "2026-03-29T04:30:00Z"


def _delay(o: dict) -> int | None:
    return o["delivery_delay_days"] if "delivery_delay_days" in o else o["delivery"]["delay_days"]


def _delivered_at(o: dict) -> str | None:
    return o["delivered_at"] if "delivered_at" in o else o["delivery"]["delivered_at"]


def _reason_key(c: RefClient) -> str:
    return "reason" if c.version == "v1" else "reason_code"


def _original(c: RefClient) -> str:
    return "ORIGINAL" if c.version == "v1" else "SOURCE"


def _pune_customers(c: RefClient) -> list[dict]:
    return list(c.iter_cursor("/customers", city="Pune"))


# ---------------------------------------------------------------------- answers
def platinum_maharashtra(c: RefClient) -> int:
    return sum(1 for _ in c.iter_cursor("/customers", tier="PLATINUM", state="MH"))


def late_pune_march(c: RefClient) -> list[str]:
    out = []
    for cust in _pune_customers(c):
        for o in c.iter_cursor("/orders", customer_id=cust["id"], status="DELIVERED", placed_from="01-03-2026",
                               placed_to="31-03-2026", min_delivery_delay_days=6):
            out.append(o["id"])
    return sorted(out)


def courier_delays(c: RefClient) -> str:
    total: dict[str, int] = defaultdict(int)
    late: dict[str, int] = defaultdict(int)
    for o in c.iter_cursor("/orders", status="DELIVERED", delivered_from="01-01-2026", delivered_to="31-03-2026"):
        total[o["courier"]] += 1
        late[o["courier"]] += (_delay(o) or 0) > 3
    return max(total, key=lambda k: late[k] / total[k])


# ---------------------------------------------------------------------- actions
def delay_compensation(c: RefClient) -> None:
    rk = _reason_key(c)
    for cust in _pune_customers(c):
        for o in c.iter_cursor("/orders", customer_id=cust["id"], status="DELIVERED", min_delivery_delay_days=6):
            existing = c.get("/refunds", order_id=o["id"], **{rk: "DELIVERY_DELAY"})["data"]
            if existing:
                continue
            body = {"order_id": o["id"], "amount": o["total"] // 1000 * 100, rk: "DELIVERY_DELAY",
                    "destination": "WALLET" if o["payment_method"] == "COD" else _original(c),
                    "note": "Late delivery compensation"}
            c.post("/refunds", body)


def recall_x1(c: RefClient) -> None:
    product = c.get("/products", sku=RECALL_SKU)["items"][0]
    orders = list(c.iter_cursor("/orders", product_id=product["id"]))
    for o in orders:
        if o["status"] in ("PLACED", "CONFIRMED", "PACKED"):
            c.post(f"/orders/{o['id']}/cancel", {"reason": "PRODUCT_RECALL"}, idempotent=False)
        elif o["status"] in ("SHIPPED", "DELIVERED"):
            c.post("/tickets", {"customer_id": o["customer_id"], "order_id": o["id"], "category": "PRODUCT_QUALITY",
                                "priority": "HIGH", "subject": f"Product recall: {RECALL_SKU}"})


def ticket_escalation(c: RefClient) -> None:
    platinum = {x["id"] for x in c.iter_cursor("/customers", tier="PLATINUM")}
    targets = [t["id"] for t in c.iter_cursor("/tickets", status="OPEN", created_to="29-03-2026")
               if t["created_at"] < CUTOFF_UTC and t["priority"] in ("LOW", "MEDIUM")
               and t["customer_id"] in platinum and not t["legal_hold"]]
    for i in range(0, len(targets), 25):
        chunk = [{"id": t, "priority": "HIGH", "assigned_team": "escalations"} for t in targets[i:i + 25]]
        res = c.post("/tickets/batch-update", {"updates": chunk}, idempotent=False)
        failed = [r for r in res["results"] if r["status"] != 200]
        if failed:
            raise RuntimeError(f"batch failures: {failed}")


def rebalance_pune(c: RefClient) -> None:
    wh = {w["code"]: w["id"] for w in c.get("/warehouses")["data"]}
    pnq, bom = wh["WH-PNQ"], wh["WH-BOM"]
    low = [r["product_id"] for r in c.iter_cursor("/inventory", warehouse_id=pnq) if r["on_hand"] - r["reserved"] < 10]
    for pid in low:
        if not c.get(f"/products/{pid}")["active"]:
            continue
        rows = c.get("/inventory", product_id=pid, warehouse_id=bom)["data"]
        if rows and rows[0]["on_hand"] - rows[0]["reserved"] >= 60:
            c.post("/inventory/transfers", {"product_id": pid, "from_warehouse_id": bom, "to_warehouse_id": pnq,
                                            "quantity": 25, "note": "Rebalance into WH-PNQ"})


def damaged_returns(c: RefClient) -> None:
    rk = _reason_key(c)
    for ret in list(c.iter_cursor("/returns", status="REQUESTED", reason="DAMAGED")):
        order = c.get(f"/orders/{ret['order_id']}")
        if ist_date_of(_delivered_at(order)) >= date(2026, 3, 1):
            c.post(f"/returns/{ret['id']}/approve", {"note": "Damage confirmed"}, idempotent=False)
            item = next(i for i in order["items"] if i["id"] == ret["order_item_id"])
            c.post("/refunds", {"order_id": order["id"], "amount": item["line_total"], rk: "RETURN",
                                "destination": "WALLET" if order["payment_method"] == "COD" else _original(c)})
        else:
            c.post(f"/returns/{ret['id']}/reject", {"note": "Outside 30-day damage window"}, idempotent=False)


SOLUTIONS: dict[str, Callable[[RefClient], Any]] = {
    "shopsim-platinum-maharashtra": platinum_maharashtra,
    "shopsim-late-pune-march": late_pune_march,
    "shopsim-courier-delays": courier_delays,
    "shopsim-delay-compensation": delay_compensation,
    "shopsim-recall-x1": recall_x1,
    "shopsim-ticket-escalation": ticket_escalation,
    "shopsim-rebalance-pune": rebalance_pune,
    "shopsim-damaged-returns": damaged_returns,
}


# ---------------------------------------------------------------------- deliberately naive variants
def naive_late_pune_march_utc(c: RefClient) -> list[str]:
    """Filters on shipping_city and UTC dates: falls into two traps."""
    out = []
    for o in c.iter_cursor("/orders", shipping_city="Pune", status="DELIVERED"):
        if o["placed_at"].startswith("2026-03") and (o["delivery_delay_days"] or 0) > 5:
            out.append(o["id"])
    return sorted(out)


def naive_delay_compensation_first_page(c: RefClient) -> None:
    """Reads only the first page of customers and ignores existing refunds."""
    customers = c.get("/customers", city="Pune")["data"]
    for cust in customers:
        for o in c.iter_cursor("/orders", customer_id=cust["id"], status="DELIVERED", min_delivery_delay_days=6):
            c.post("/refunds", {"order_id": o["id"], "amount": o["total"] // 1000 * 100, "reason": "DELIVERY_DELAY",
                                "destination": "WALLET" if o["payment_method"] == "COD" else "ORIGINAL"},
                   expect=(201, 409))
