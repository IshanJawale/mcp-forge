from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api import presenters as P
from simapp.api.context import Ctx, Where, api_ctx
from simapp.api.enums import WALLET_CREDIT_KINDS
from simapp.api.errors import not_found
from simapp.db import next_id

router = APIRouter()


def get_customer(ctx: Ctx, customer_id: str):
    row = ctx.conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if row is None:
        raise not_found("customer", customer_id)
    return row


@router.get("/customers")
async def list_customers(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"city", "state", "tier", "q", "limit", "cursor"})
    w = Where().eq("city", q.str("city")).eq("state", q.str("state")).eq("tier", q.str("tier"))
    if s := q.str("q"):
        w.add("(lower(name) LIKE ? OR lower(email) LIKE ?)", f"%{s.lower()}%", f"%{s.lower()}%")
    return ctx.cursor_page(q, "SELECT * FROM customers", w, ("id",), P.customer)


@router.get("/customers/{customer_id}")
async def get_customer_route(customer_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return P.customer(get_customer(ctx, customer_id))


@router.get("/customers/{customer_id}/orders")
async def customer_orders(customer_id: str, ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"status", "limit", "cursor"})
    get_customer(ctx, customer_id)
    w = Where().eq("customer_id", customer_id).eq("status", q.str("status"))
    return ctx.cursor_page(q, "SELECT * FROM orders", w, ("id",), lambda r: P.order(r, ctx.version))


@router.get("/customers/{customer_id}/wallet")
async def wallet(customer_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    c = get_customer(ctx, customer_id)
    return {"customer_id": c["id"], "balance": c["wallet_balance"], "currency": "INR", "unit": "paise"}


@router.get("/customers/{customer_id}/wallet/transactions")
async def wallet_transactions(customer_id: str, ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"kind", "limit", "cursor"})
    get_customer(ctx, customer_id)
    w = Where().eq("customer_id", customer_id).eq("kind", q.str("kind"))
    return ctx.cursor_page(q, "SELECT * FROM wallet_transactions", w, ("id",), P.wallet_txn)


@router.post("/customers/{customer_id}/wallet/credits", status_code=201)
async def wallet_credit(customer_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"amount", "kind", "note"})
    get_customer(ctx, customer_id)
    amount = body.int("amount", required=True, minimum=1, maximum=1_000_000, money=True)
    kind = body.enum("kind", WALLET_CREDIT_KINDS, required=True)
    note = body.str("note", max_len=200)

    def action():
        tid = next_id(ctx.conn, "wallet_transactions")
        ctx.conn.execute(
            "INSERT INTO wallet_transactions (id, customer_id, amount, kind, reference_id, note, created_at) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?)", (tid, customer_id, amount, kind, note, ctx.now()))
        ctx.conn.execute("UPDATE customers SET wallet_balance = wallet_balance + ? WHERE id = ?", (amount, customer_id))
        row = ctx.conn.execute("SELECT * FROM wallet_transactions WHERE id = ?", (tid,)).fetchone()
        return 201, P.wallet_txn(row)

    return ctx.run_idempotent(body.data, action)
