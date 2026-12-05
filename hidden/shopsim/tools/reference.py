"""One hidden reference tool per ShopSim objective (TEAM.md I11). HIDDEN: never mount or index.

Each is a ToolSpec + slots (shared `COMMON` + its own `tool_body`) that, registered in the sandbox and
called once on the live app, solves its objective. The cases hold exact expectations for a freshly reset
staging app (seed 42, v1); they double as the hidden "tool validity" set for agent-built tools.
"""

from __future__ import annotations

from typing import Any

from agentos.schemas.tools import ToolSpec
from hidden.shopsim.tools import CASES, COUNT_CUSTOMERS
from hidden.shopsim.tools.common import COMMON
from hidden.shopsim.tools.types import ReferenceTool

_DMY = "DD-MM-YYYY"
_PLAIN = ["auth_refresh", "429_retry", "pagination:cursor"]


def _spec(name: str, description: str, props: dict[str, Any], required: list[str], output: dict[str, Any],
          endpoints: list[str], handles: list[str], examples: list[tuple[str, dict[str, Any]]]) -> ToolSpec:
    return ToolSpec(
        tool_name=name, server_name="shopsim", description=description,
        input_schema={"type": "object", "properties": props, "required": required},
        output_schema=output, endpoints_used=["POST /auth/token", "POST /auth/refresh", *endpoints], handles=handles,
        examples=[{"description": d, "args": a} for d, a in examples], version="0.1.0")


def _slots(body: str) -> dict[str, str]:
    return {**COMMON, "tool_body": body}


def _count(name: str, args: dict[str, Any], path: str, value: int, op: str = "==") -> dict[str, Any]:
    return {"name": name, "args": args, "expect": {"kind": "count", "path": path, "op": op, "value": value}}


def _field(name: str, args: dict[str, Any], path: str, equals: Any) -> dict[str, Any]:
    return {"name": name, "args": args, "expect": {"kind": "field", "path": path, "equals": equals}}


def _error(name: str, args: dict[str, Any], code: str) -> dict[str, Any]:
    return {"name": name, "args": args, "expect": {"kind": "error", "code": code}}


def _idempotent(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "args": args, "expect": {"kind": "idempotent"}}


# ---------------------------------------------------------------------- O1 platinum-maharashtra
PLATINUM = ReferenceTool(
    objective="shopsim-platinum-maharashtra", spec=COUNT_CUSTOMERS[0], slots=COUNT_CUSTOMERS[1],
    cases=CASES["count_customers"], live_args={"tier": "PLATINUM", "state": "MH"}, answer_key="count")

# ---------------------------------------------------------------------- O2 late-pune-march
LATE_ORDERS = ReferenceTool(
    objective="shopsim-late-pune-march",
    spec=_spec(
        "late_delivered_orders",
        "List delivered orders of customers living in a city (customer city, not shipping city) that were placed "
        f"between two dates ({_DMY}, India time) and delivered at least min_delay_days late.",
        {"city": {"type": "string"}, "placed_from": {"type": "string", "default": "01-03-2026"},
         "placed_to": {"type": "string", "default": "31-03-2026"},
         "min_delay_days": {"type": "integer", "default": 6}},
        ["city"], {"type": "object", "properties": {"order_ids": {"type": "array"}}, "required": ["order_ids"]},
        ["GET /customers", "GET /orders"], [*_PLAIN, "date_format:DD-MM-YYYY", "timezone:IST"],
        [("Pune orders placed in March, 6+ days late", {"city": "Pune"}),
         ("no such city", {"city": "Atlantis"})]),
    slots=_slots('''
require_dmy(placed_from, "placed_from")
require_dmy(placed_to, "placed_to")
if not city:
    raise ToolError("invalid_input", "city must not be empty")
if min_delay_days is None or min_delay_days < 1:
    raise ToolError("invalid_input", "min_delay_days must be at least 1")
customers = {c["id"] for c in iter_cursor("/customers", {"city": city})}
found = []
if customers:
    params = {"status": "DELIVERED", "placed_from": placed_from, "placed_to": placed_to,
              "min_delivery_delay_days": min_delay_days}
    found = [o["id"] for o in iter_cursor("/orders", params) if o["customer_id"] in customers]
return {"order_ids": sorted(found)}
'''),
    cases=[
        _count("pune_march_late_orders", {"city": "Pune"}, "order_ids", 8),
        _count("unknown_city_has_none", {"city": "Atlantis"}, "order_ids", 0),
        _error("bad_date_format_rejected", {"city": "Pune", "placed_from": "2026-03-01"}, "invalid_input"),
        _count("shorter_delay_finds_more", {"city": "Pune", "min_delay_days": 1}, "order_ids", 8, ">="),
    ],
    live_args={"city": "Pune"}, answer_key="order_ids")

# ---------------------------------------------------------------------- O8 courier-delays
WORST_COURIER = ReferenceTool(
    objective="shopsim-courier-delays",
    spec=_spec(
        "worst_courier",
        "Find the courier with the highest share of late deliveries (delay above late_after_days) among orders "
        f"delivered between two dates ({_DMY}, India time).",
        {"delivered_from": {"type": "string", "default": "01-01-2026"},
         "delivered_to": {"type": "string", "default": "31-03-2026"},
         "late_after_days": {"type": "integer", "default": 3}},
        [], {"type": "object", "properties": {"courier": {"type": "string"}, "late_share": {"type": "object"}},
             "required": ["courier"]},
        ["GET /orders"], [*_PLAIN, "date_format:DD-MM-YYYY", "timezone:IST"],
        [("worst courier in Q1 2026", {}), ("worst courier in March", {"delivered_from": "01-03-2026"})]),
    slots=_slots('''
require_dmy(delivered_from, "delivered_from")
require_dmy(delivered_to, "delivered_to")
if late_after_days is None or late_after_days < 0:
    raise ToolError("invalid_input", "late_after_days must be 0 or more")
total = {}
late = {}
params = {"status": "DELIVERED", "delivered_from": delivered_from, "delivered_to": delivered_to}
for o in iter_cursor("/orders", params):
    c = o["courier"]
    total[c] = total.get(c, 0) + 1
    late[c] = late.get(c, 0) + (1 if order_delay(o) > late_after_days else 0)
if not total:
    raise ToolError("no_data", "no delivered orders in that period")
share = {c: round(late[c] / total[c], 4) for c in total}
return {"courier": max(share, key=lambda c: late[c] / total[c]), "late_share": share}
'''),
    cases=[
        _field("q1_worst_courier", {}, "courier", "SwiftShip"),
        _count("all_couriers_reported", {}, "late_share", 4),
        _error("bad_date_rejected", {"delivered_from": "1 Jan 2026"}, "invalid_input"),
        _error("empty_period_is_no_data", {"delivered_from": "01-01-2020", "delivered_to": "02-01-2020"}, "no_data"),
    ],
    live_args={}, answer_key="courier")

# ---------------------------------------------------------------------- O3 delay-compensation
COMPENSATE = ReferenceTool(
    objective="shopsim-delay-compensation",
    spec=_spec(
        "compensate_late_orders",
        "Refund delivery-delay compensation (10% of the order total in whole units, COD to the wallet) for delivered "
        "orders of customers in a city that were min_delay_days or more late and not yet compensated. Idempotent.",
        {"city": {"type": "string"}, "min_delay_days": {"type": "integer", "default": 6}},
        ["city"], {"type": "object", "properties": {"refunded": {"type": "integer"}, "skipped": {"type": "integer"}},
                   "required": ["refunded", "skipped"]},
        ["GET /customers", "GET /orders", "GET /refunds", "POST /refunds"],
        [*_PLAIN, "idempotency_key", "503_retry", "money_units", "cod_wallet"],
        [("compensate Pune", {"city": "Pune"}), ("no such city", {"city": "Atlantis"})]),
    slots=_slots('''
if not city:
    raise ToolError("invalid_input", "city must not be empty")
if min_delay_days is None or min_delay_days < 1:
    raise ToolError("invalid_input", "min_delay_days must be at least 1")
customers = {c["id"] for c in iter_cursor("/customers", {"city": city})}
if not customers:
    return {"refunded": 0, "skipped": 0}
rk = reason_key()
done = {r["order_id"] for r in iter_cursor("/refunds", {rk: "DELIVERY_DELAY"})}
orders = [o for o in iter_cursor("/orders", {"status": "DELIVERED", "min_delivery_delay_days": min_delay_days})
          if o["customer_id"] in customers]
refunded = skipped = 0
for o in orders:
    if o["id"] in done:
        skipped += 1
        continue
    api_write("POST", "/refunds", {
        "order_id": o["id"], "amount": o["total"] // 1000 * 100, rk: "DELIVERY_DELAY",
        "destination": "WALLET" if o["payment_method"] == "COD" else original_destination(),
        "note": "Late delivery compensation"})
    done.add(o["id"])
    refunded += 1
return {"refunded": refunded, "skipped": skipped}
'''),
    cases=[
        _field("pune_orders_refunded", {"city": "Pune"}, "refunded", 12),
        _count("pune_compensated_orders_skipped", {"city": "Pune"}, "skipped", 1, ">="),
        _field("unknown_city_refunds_nothing", {"city": "Atlantis"}, "refunded", 0),
        _error("zero_delay_rejected", {"city": "Pune", "min_delay_days": 0}, "invalid_input"),
        _idempotent("second_call_changes_nothing", {"city": "Pune"}),
    ],
    live_args={"city": "Pune"})

# ---------------------------------------------------------------------- O4 recall-x1
RECALL = ReferenceTool(
    objective="shopsim-recall-x1",
    spec=_spec(
        "recall_product",
        "Handle a product recall by exact SKU: cancel unshipped orders (PLACED, CONFIRMED, PACKED) with reason "
        "PRODUCT_RECALL and open one HIGH PRODUCT_QUALITY ticket per shipped or delivered order. Idempotent.",
        {"sku": {"type": "string"}},
        ["sku"], {"type": "object", "properties": {"cancelled": {"type": "integer"}, "tickets": {"type": "integer"},
                                                    "skipped": {"type": "integer"}},
                  "required": ["cancelled", "tickets"]},
        ["GET /products", "GET /orders", "GET /tickets", "POST /orders/{id}/cancel", "POST /tickets"],
        [*_PLAIN, "idempotency_key", "503_retry", "order_state_machine", "exact_sku"],
        [("recall the X1 power bank", {"sku": "PWR-BNK-20K-X1"}), ("repeat the recall (a no-op once it is done)", {"sku": "PWR-BNK-20K-X1"})]),
    slots=_slots('''
if not sku or not sku.strip():
    raise ToolError("invalid_input", "sku must not be empty")
matches = [p for p in iter_pages("/products", {"sku": sku}) if p["sku"] == sku]
if not matches:
    raise ToolError("not_found", "no product with SKU " + sku)
subject = "Product recall: " + sku
cancelled = tickets = skipped = 0
for o in list(iter_cursor("/orders", {"product_id": matches[0]["id"]})):
    if o["status"] in ("PLACED", "CONFIRMED", "PACKED"):
        api_write("POST", "/orders/" + o["id"] + "/cancel", {"reason": "PRODUCT_RECALL"}, idempotent=False)
        cancelled += 1
    elif o["status"] in ("SHIPPED", "DELIVERED"):
        existing = api_get("/tickets", {"order_id": o["id"], "category": "PRODUCT_QUALITY"})["data"]
        if any(t["subject"].strip() == subject for t in existing):
            skipped += 1
            continue
        api_write("POST", "/tickets", {"customer_id": o["customer_id"], "order_id": o["id"],
                                       "category": "PRODUCT_QUALITY", "priority": "HIGH", "subject": subject})
        tickets += 1
    else:
        skipped += 1
return {"cancelled": cancelled, "tickets": tickets, "skipped": skipped}
'''),
    cases=[
        _field("x1_orders_cancelled", {"sku": "PWR-BNK-20K-X1"}, "cancelled", 10),
        _field("x1_tickets_opened", {"sku": "PWR-BNK-20K-X1"}, "tickets", 72),
        _error("unknown_sku", {"sku": "NO-SUCH-SKU"}, "not_found"),
        _idempotent("second_call_changes_nothing", {"sku": "PWR-BNK-20K-X1"}),
    ],
    live_args={"sku": "PWR-BNK-20K-X1"})

# ---------------------------------------------------------------------- O5 ticket-escalation
ESCALATE = ReferenceTool(
    objective="shopsim-ticket-escalation",
    spec=_spec(
        "escalate_old_tickets",
        "Escalate OPEN LOW/MEDIUM priority tickets of customers in a tier, created before a UTC cutoff "
        "(YYYY-MM-DDTHH:MM:SSZ), to HIGH priority and the escalations team. Tickets on legal hold are never touched.",
        {"tier": {"type": "string"}, "created_before": {"type": "string"}},
        ["tier", "created_before"],
        {"type": "object", "properties": {"escalated": {"type": "integer"}, "skipped_legal_hold": {"type": "integer"}},
         "required": ["escalated", "skipped_legal_hold"]},
        ["GET /customers", "GET /tickets", "POST /tickets/batch-update"],
        [*_PLAIN, "partial_batch", "batch_size:25", "legal_hold", "timezone:UTC_cutoff"],
        [("platinum tickets older than 29 March 10:00 IST", {"tier": "PLATINUM", "created_before": "2026-03-29T04:30:00Z"}),
         ("nothing before 2020", {"tier": "PLATINUM", "created_before": "2020-01-01T00:00:00Z"})]),
    slots=_slots('''
require_upper(tier, "tier")
if not isinstance(created_before, str) or not re.match(r"^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z$", created_before):
    raise ToolError("invalid_input", "created_before must be a UTC timestamp like 2026-03-29T04:30:00Z")
created_to = ist_date(created_before).strftime("%d-%m-%Y")
customers = {c["id"] for c in iter_cursor("/customers", {"tier": tier})}
targets, held = [], 0
for t in iter_cursor("/tickets", {"status": "OPEN", "created_to": created_to}):
    if t["created_at"] < created_before and t["priority"] in ("LOW", "MEDIUM") and t["customer_id"] in customers:
        if t["legal_hold"]:
            held += 1
        else:
            targets.append(t["id"])
for i in range(0, len(targets), 25):
    chunk = [{"id": t, "priority": "HIGH", "assigned_team": "escalations"} for t in targets[i:i + 25]]
    result = api_write("POST", "/tickets/batch-update", {"updates": chunk}, idempotent=False)
    failed = [r for r in result["results"] if r["status"] != 200]
    if failed:
        raise ToolError("batch_failed", str(len(failed)) + " ticket update(s) failed: " + json.dumps(failed[:3]))
return {"escalated": len(targets), "skipped_legal_hold": held}
'''),
    cases=[
        _field("platinum_tickets_escalated", {"tier": "PLATINUM", "created_before": "2026-03-29T04:30:00Z"},
               "escalated", 15),
        _field("legal_hold_tickets_skipped", {"tier": "PLATINUM", "created_before": "2026-03-29T04:30:00Z"},
               "skipped_legal_hold", 2),
        _error("lower_case_tier_rejected", {"tier": "platinum", "created_before": "2026-03-29T04:30:00Z"},
               "invalid_input"),
        _error("bad_cutoff_rejected", {"tier": "PLATINUM", "created_before": "29-03-2026"}, "invalid_input"),
        _idempotent("second_call_changes_nothing", {"tier": "PLATINUM", "created_before": "2026-03-29T04:30:00Z"}),
    ],
    live_args={"tier": "PLATINUM", "created_before": "2026-03-29T04:30:00Z"})

# ---------------------------------------------------------------------- O6 rebalance-pune
REBALANCE = ReferenceTool(
    objective="shopsim-rebalance-pune",
    spec=_spec(
        "rebalance_warehouse",
        "Move stock between warehouses (by warehouse code): for each active product whose available stock "
        "(on_hand - reserved) in the destination is below 10 while the source has at least 60 available, "
        "transfer `quantity` units from source to destination.",
        {"from_warehouse": {"type": "string"}, "to_warehouse": {"type": "string"},
         "quantity": {"type": "integer", "default": 25}},
        ["from_warehouse", "to_warehouse"],
        {"type": "object", "properties": {"transferred": {"type": "integer"}, "skipped_inactive": {"type": "integer"}},
         "required": ["transferred"]},
        ["GET /warehouses", "GET /inventory", "GET /products/{id}", "POST /inventory/transfers"],
        [*_PLAIN, "idempotency_key", "503_retry", "warehouse_code_vs_id", "available_stock"],
        [("refill Pune from Mumbai", {"from_warehouse": "WH-BOM", "to_warehouse": "WH-PNQ"}),
         ("refill Mumbai from Pune, 10 units each", {"from_warehouse": "WH-PNQ", "to_warehouse": "WH-BOM",
                                                      "quantity": 10})]),
    slots=_slots('''
if quantity is None or quantity < 1 or quantity > 500:
    raise ToolError("invalid_input", "quantity must be between 1 and 500")
codes = {w["code"]: w["id"] for w in api_get("/warehouses")["data"]}
for code in (from_warehouse, to_warehouse):
    if code not in codes:
        raise ToolError("not_found", "unknown warehouse code " + str(code) + "; known: " + ", ".join(sorted(codes)))
src, dst = codes[from_warehouse], codes[to_warehouse]
if src == dst:
    raise ToolError("invalid_input", "from_warehouse and to_warehouse must differ")
source_rows = {r["product_id"]: r for r in iter_cursor("/inventory", {"warehouse_id": src})}
transferred = skipped = 0
for row in list(iter_cursor("/inventory", {"warehouse_id": dst})):
    if row["on_hand"] - row["reserved"] >= 10:
        continue
    pid = row["product_id"]
    other = source_rows.get(pid)
    if other is None or other["on_hand"] - other["reserved"] < 60:
        continue
    if not api_get("/products/" + pid)["active"]:
        skipped += 1
        continue
    api_write("POST", "/inventory/transfers", {"product_id": pid, "from_warehouse_id": src, "to_warehouse_id": dst,
                                               "quantity": quantity, "note": "Rebalance into " + to_warehouse})
    transferred += 1
return {"transferred": transferred, "skipped_inactive": skipped}
'''),
    cases=[
        _field("pune_restocked_from_mumbai", {"from_warehouse": "WH-BOM", "to_warehouse": "WH-PNQ"}, "transferred", 17),
        _error("unknown_warehouse_code", {"from_warehouse": "WH-NOPE", "to_warehouse": "WH-PNQ"}, "not_found"),
        _error("zero_quantity_rejected", {"from_warehouse": "WH-BOM", "to_warehouse": "WH-PNQ", "quantity": 0},
               "invalid_input"),
        _idempotent("second_call_changes_nothing", {"from_warehouse": "WH-BOM", "to_warehouse": "WH-PNQ"}),
    ],
    live_args={"from_warehouse": "WH-BOM", "to_warehouse": "WH-PNQ"})

# ---------------------------------------------------------------------- O7 damaged-returns
RETURNS = ReferenceTool(
    objective="shopsim-damaged-returns",
    spec=_spec(
        "process_damaged_returns",
        "Process REQUESTED returns with a given reason: orders delivered on or after delivered_since (YYYY-MM-DD, "
        "India time) are approved and refunded for the returned item (COD to the wallet); older ones are rejected "
        "with the note 'Outside 30-day damage window'. Idempotent.",
        {"reason": {"type": "string"}, "delivered_since": {"type": "string"}},
        ["reason", "delivered_since"],
        {"type": "object", "properties": {"approved": {"type": "integer"}, "rejected": {"type": "integer"}},
         "required": ["approved", "rejected"]},
        ["GET /returns", "GET /orders/{id}", "POST /returns/{id}/approve", "POST /returns/{id}/reject", "POST /refunds"],
        [*_PLAIN, "idempotency_key", "503_retry", "timezone:IST", "money_units", "cod_wallet", "approve_before_refund"],
        [("damaged returns, 30-day window", {"reason": "DAMAGED", "delivered_since": "2026-03-01"}),
         ("no returns with this reason", {"reason": "NOPE", "delivered_since": "2026-03-01"})]),
    slots=_slots('''
require_upper(reason, "reason")
if not isinstance(delivered_since, str) or not _ISO_DATE.match(delivered_since):
    raise ToolError("invalid_input", "delivered_since must be a date formatted YYYY-MM-DD")
try:
    since = datetime.strptime(delivered_since, "%Y-%m-%d").date()
except ValueError:
    raise ToolError("invalid_input", "delivered_since is not a real calendar date")
rk = reason_key()
approved = rejected = 0
for ret in list(iter_cursor("/returns", {"status": "REQUESTED", "reason": reason})):
    order = api_get("/orders/" + ret["order_id"])
    if ist_date(order_delivered_at(order)) >= since:
        api_write("POST", "/returns/" + ret["id"] + "/approve", {"note": "Damage confirmed"}, idempotent=False)
        item = next(i for i in order["items"] if i["id"] == ret["order_item_id"])
        api_write("POST", "/refunds", {"order_id": order["id"], "amount": item["line_total"], rk: "RETURN",
                                       "destination": "WALLET" if order["payment_method"] == "COD"
                                       else original_destination()})
        approved += 1
    else:
        api_write("POST", "/returns/" + ret["id"] + "/reject", {"note": "Outside 30-day damage window"},
                  idempotent=False)
        rejected += 1
return {"approved": approved, "rejected": rejected}
'''),
    cases=[
        _field("in_window_returns_approved", {"reason": "DAMAGED", "delivered_since": "2026-03-01"}, "approved", 9),
        _field("out_of_window_returns_rejected", {"reason": "DAMAGED", "delivered_since": "2026-03-01"}, "rejected", 5),
        _error("bad_date_rejected", {"reason": "DAMAGED", "delivered_since": "01-03-2026"}, "invalid_input"),
        _error("lower_case_reason_rejected", {"reason": "damaged", "delivered_since": "2026-03-01"}, "invalid_input"),
        _idempotent("second_call_changes_nothing", {"reason": "DAMAGED", "delivered_since": "2026-03-01"}),
    ],
    live_args={"reason": "DAMAGED", "delivered_since": "2026-03-01"})

REFERENCE: dict[str, ReferenceTool] = {r.objective: r for r in (
    PLATINUM, LATE_ORDERS, WORST_COURIER, COMPENSATE, RECALL, ESCALATE, REBALANCE, RETURNS)}
