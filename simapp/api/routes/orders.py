"""Orders, shipments and payments."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api import presenters as P
from simapp.api.context import Ctx, Where, api_ctx
from simapp.api.enums import CANCEL_REASONS, CANCELLABLE_STATUSES, DELAY_SQL
from simapp.api.errors import APIError, not_found
from simapp.db import next_id

router = APIRouter()

ORDER_FILTERS = {"status", "customer_id", "shipping_city", "payment_method", "warehouse_id", "courier", "product_id",
                 "placed_from", "placed_to", "delivered_from", "delivered_to", "min_delivery_delay_days",
                 "limit", "cursor"}


def get_order(ctx: Ctx, order_id: str):
    row = ctx.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise not_found("order", order_id)
    return row


def order_detail(ctx: Ctx, row) -> dict:
    out = P.order(row, ctx.version)
    items = ctx.conn.execute(
        "SELECT oi.*, p.sku, p.name FROM order_items oi JOIN products p ON p.id = oi.product_id "
        "WHERE oi.order_id = ? ORDER BY oi.id", (row["id"],)).fetchall()
    out["items"] = [P.order_item(i) for i in items]
    pay = ctx.conn.execute("SELECT * FROM payments WHERE order_id = ?", (row["id"],)).fetchone()
    out["payment"] = {"id": pay["id"], "method": pay["method"], "amount": pay["amount"],
                      "refunded_amount": pay["refunded_amount"], "status": pay["status"]}
    shp = ctx.conn.execute("SELECT * FROM shipments WHERE order_id = ?", (row["id"],)).fetchone()
    out["shipment"] = ({"id": shp["id"], "courier": shp["courier"], "tracking_no": shp["tracking_no"],
                        "status": shp["status"]} if shp else None)
    return out


@router.get("/orders")
async def list_orders(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query(ORDER_FILTERS)
    w = Where()
    for col in ("status", "customer_id", "shipping_city", "payment_method", "warehouse_id", "courier"):
        w.eq(col, q.str(col))
    if pid := q.str("product_id"):
        w.add("id IN (SELECT order_id FROM order_items WHERE product_id = ?)", pid)
    lo, hi = q.date_range("placed_from", "placed_to")
    if lo:
        w.add("placed_at >= ?", lo)
    if hi:
        w.add("placed_at < ?", hi)
    lo, hi = q.date_range("delivered_from", "delivered_to")
    if lo:
        w.add("delivered_at >= ?", lo)
    if hi:
        w.add("delivered_at < ?", hi)
    if (n := q.int("min_delivery_delay_days", minimum=0)) is not None:
        w.add(f"delivered_at IS NOT NULL AND {DELAY_SQL} >= ?", n)
    return ctx.cursor_page(q, "SELECT * FROM orders", w, ("id",), lambda r: P.order(r, ctx.version))


@router.get("/orders/{order_id}")
async def get_order_route(order_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return order_detail(ctx, get_order(ctx, order_id))


@router.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"reason", "note"})
    order = get_order(ctx, order_id)
    reason = body.enum("reason", CANCEL_REASONS, required=True)
    body.str("note", max_len=300)
    if order["status"] not in CANCELLABLE_STATUSES:
        raise APIError(409, "invalid_state_transition",
                       f"Order {order_id} is {order['status']} and cannot be cancelled.",
                       hint="Only PLACED, CONFIRMED or PACKED orders can be cancelled. Shipped orders must go "
                            "through returns or customer support.",
                       details={"status": order["status"], "cancellable_statuses": CANCELLABLE_STATUSES})
    now = ctx.now()
    conn = ctx.conn
    conn.execute("UPDATE orders SET status = 'CANCELLED', cancelled_at = ?, cancel_reason = ? WHERE id = ?",
                 (now, reason, order_id))
    items = conn.execute("SELECT * FROM order_items WHERE order_id = ? AND status = 'ACTIVE'", (order_id,)).fetchall()
    for it in items:
        conn.execute("UPDATE inventory SET reserved = MAX(0, reserved - ?), updated_at = ? "
                     "WHERE product_id = ? AND warehouse_id = ?",
                     (it["quantity"], now, it["product_id"], order["warehouse_id"]))
    conn.execute("UPDATE order_items SET status = 'CANCELLED' WHERE order_id = ? AND status = 'ACTIVE'", (order_id,))
    pay = conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
    if pay["status"] == "PENDING":
        conn.execute("UPDATE payments SET status = 'VOIDED' WHERE id = ?", (pay["id"],))
    elif pay["status"] == "CAPTURED" and pay["amount"] > pay["refunded_amount"]:
        amount = pay["amount"] - pay["refunded_amount"]
        rid = next_id(conn, "refunds")
        conn.execute("INSERT INTO refunds (id, order_id, payment_id, amount, reason, destination, status, note, "
                     "created_at) VALUES (?, ?, ?, ?, 'CANCELLATION', 'ORIGINAL', 'PROCESSED', ?, ?)",
                     (rid, order_id, pay["id"], amount, "Auto-refund on cancellation", now))
        conn.execute("UPDATE payments SET refunded_amount = refunded_amount + ? WHERE id = ?", (amount, pay["id"]))
        if pay["method"] == "WALLET":
            _wallet_credit(ctx, order["customer_id"], amount, rid, f"Refund for {order_id}")
    conn.commit()
    return order_detail(ctx, get_order(ctx, order_id))


def _wallet_credit(ctx: Ctx, customer_id: str, amount: int, reference_id: str, note: str) -> None:
    tid = next_id(ctx.conn, "wallet_transactions")
    ctx.conn.execute("INSERT INTO wallet_transactions (id, customer_id, amount, kind, reference_id, note, created_at) "
                     "VALUES (?, ?, ?, 'REFUND', ?, ?, ?)", (tid, customer_id, amount, reference_id, note, ctx.now()))
    ctx.conn.execute("UPDATE customers SET wallet_balance = wallet_balance + ? WHERE id = ?", (amount, customer_id))


# ------------------------------------------------------------------ shipments
@router.get("/shipments")
async def list_shipments(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"order_id", "courier", "status", "limit", "cursor"})
    w = Where().eq("order_id", q.str("order_id")).eq("courier", q.str("courier")).eq("status", q.str("status"))
    return ctx.cursor_page(q, "SELECT * FROM shipments", w, ("id",), P.shipment)


@router.get("/shipments/{shipment_id}")
async def get_shipment(shipment_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    row = ctx.conn.execute("SELECT * FROM shipments WHERE id = ?", (shipment_id,)).fetchone()
    if row is None:
        raise not_found("shipment", shipment_id)
    return P.shipment(row)


# ------------------------------------------------------------------ payments
@router.get("/payments")
async def list_payments(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"order_id", "method", "status", "limit", "cursor"})
    w = Where().eq("order_id", q.str("order_id")).eq("method", q.str("method")).eq("status", q.str("status"))
    return ctx.cursor_page(q, "SELECT * FROM payments", w, ("id",), P.payment)


@router.get("/payments/{payment_id}")
async def get_payment(payment_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    row = ctx.conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    if row is None:
        raise not_found("payment", payment_id)
    return P.payment(row)
