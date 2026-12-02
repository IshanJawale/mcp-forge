from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api import presenters as P
from simapp.api.context import Ctx, Where, api_ctx
from simapp.api.enums import REFUND_DESTINATIONS, REFUND_REASONS
from simapp.api.errors import APIError, not_found
from simapp.api.routes.orders import _wallet_credit, get_order
from simapp.db import next_id
from simapp.timeutil import delivery_delay_days

router = APIRouter()


def _reason_field(ctx: Ctx) -> str:
    return "reason" if ctx.version == "v1" else "reason_code"


@router.get("/refunds")
async def list_refunds(ctx: Ctx = Depends(api_ctx)):
    rf = _reason_field(ctx)
    q = ctx.query({"order_id", rf, "status", "destination", "limit", "cursor"})
    w = Where().eq("order_id", q.str("order_id")).eq("reason", q.str(rf)).eq("status", q.str("status"))
    dest = q.str("destination")
    if dest is not None:  # public destination names differ per version; unknown values match nothing
        mapping = {"ORIGINAL": "ORIGINAL", "WALLET": "WALLET"} if ctx.version == "v1" else {
            "SOURCE": "ORIGINAL", "WALLET": "WALLET"}
        w.add("destination = ?", mapping.get(dest, f"?{dest}"))
    return ctx.cursor_page(q, "SELECT * FROM refunds", w, ("id",), lambda r: P.refund(r, ctx.version))


@router.get("/refunds/{refund_id}")
async def get_refund(refund_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    row = ctx.conn.execute("SELECT * FROM refunds WHERE id = ?", (refund_id,)).fetchone()
    if row is None:
        raise not_found("refund", refund_id)
    return P.refund(row, ctx.version)


@router.post("/refunds", status_code=201)
async def create_refund(ctx: Ctx = Depends(api_ctx)):
    rf = _reason_field(ctx)
    dest_values = REFUND_DESTINATIONS[ctx.version]
    body = await ctx.body({"order_id", "amount", rf, "destination", "note"})
    order_id = body.str("order_id", required=True)
    order = get_order(ctx, order_id)
    amount = body.int("amount", required=True, minimum=1, money=True)
    reason = body.enum(rf, REFUND_REASONS, required=True)
    dest = body.enum("destination", dest_values) or dest_values[0]
    destination = "WALLET" if dest == "WALLET" else "ORIGINAL"
    note = body.str("note", max_len=300)
    pay = ctx.conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()

    if order["status"] not in ("DELIVERED", "RETURNED", "CANCELLED"):
        raise APIError(409, "order_not_refundable", f"Order {order_id} is {order['status']}.",
                       hint="Refunds can only be issued for DELIVERED, RETURNED or CANCELLED orders.")
    if pay["status"] != "CAPTURED":
        raise APIError(409, "payment_not_captured", f"Payment {pay['id']} is {pay['status']}, nothing to refund.",
                       hint="Cash-on-delivery payments are captured only when the order is delivered.")
    if reason == "DELIVERY_DELAY":
        if order["status"] != "DELIVERED":
            raise APIError(422, "delay_not_eligible", "Delivery-delay compensation applies only to DELIVERED orders.")
        if not delivery_delay_days(order["promised_date"], order["delivered_at"]):
            raise APIError(422, "delay_not_eligible", "This order was delivered on or before its promised date.")
    if reason == "RETURN" and not ctx.conn.execute(
            "SELECT 1 FROM returns WHERE order_id = ? AND status = 'APPROVED'", (order_id,)).fetchone():
        raise APIError(422, "no_approved_return", "RETURN refunds require an APPROVED return on the order.",
                       hint="Approve the return first: POST /returns/{return_id}/approve.")
    if reason == "CANCELLATION" and order["status"] != "CANCELLED":
        raise APIError(422, "invalid_reason", "CANCELLATION refunds are only for cancelled orders.")
    if pay["method"] == "COD" and destination != "WALLET":
        raise APIError(422, "cod_refund_requires_wallet",
                       "Cash-on-delivery orders cannot be refunded to the original payment method.",
                       hint="Refund COD orders to the customer's ShopSim wallet: set destination to WALLET.")
    refundable = pay["amount"] - pay["refunded_amount"]
    if amount > refundable:
        raise APIError(409, "refund_exceeds_captured", f"Only {refundable} paise can still be refunded on this order.",
                       details={"refundable": refundable, "requested": amount})

    def action():
        rid = next_id(ctx.conn, "refunds")
        now = ctx.now()
        ctx.conn.execute("INSERT INTO refunds (id, order_id, payment_id, amount, reason, destination, status, note, "
                         "created_at) VALUES (?, ?, ?, ?, ?, ?, 'PROCESSED', ?, ?)",
                         (rid, order_id, pay["id"], amount, reason, destination, note, now))
        ctx.conn.execute("UPDATE payments SET refunded_amount = refunded_amount + ? WHERE id = ?", (amount, pay["id"]))
        if destination == "WALLET" or pay["method"] == "WALLET":
            _wallet_credit(ctx, order["customer_id"], amount, rid, f"Refund for {order_id}")
        row = ctx.conn.execute("SELECT * FROM refunds WHERE id = ?", (rid,)).fetchone()
        return 201, P.refund(row, ctx.version)

    return ctx.run_idempotent(body.data, action, flaky_kind="refunds")
