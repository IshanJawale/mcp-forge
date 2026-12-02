from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from simapp.api import presenters as P
from simapp.api.context import BodyReader, Ctx, Where, api_ctx
from simapp.api.enums import TEAMS, TICKET_BATCH_MAX, TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES
from simapp.api.errors import APIError, not_found
from simapp.db import next_id

router = APIRouter()
UPDATE_FIELDS = {"priority", "status", "assigned_team"}


def _get_ticket(ctx: Ctx, ticket_id: str):
    row = ctx.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    if row is None:
        raise not_found("ticket", ticket_id)
    return row


def _check_modifiable(row) -> None:
    if row["legal_hold"]:
        raise APIError(423, "ticket_locked", f"Ticket {row['id']} is under legal hold and cannot be modified.")
    if row["status"] == "CLOSED":
        raise APIError(409, "ticket_closed", f"Ticket {row['id']} is CLOSED and cannot be modified.")


def _apply_update(ctx: Ctx, ticket_id: str, body: BodyReader) -> dict:
    row = _get_ticket(ctx, ticket_id)
    priority = body.enum("priority", TICKET_PRIORITIES)
    status = body.enum("status", TICKET_STATUSES)
    team = body.enum("assigned_team", TEAMS)
    if priority is None and status is None and team is None:
        raise APIError(422, "empty_update", "Provide at least one of: priority, status, assigned_team.")
    _check_modifiable(row)
    ctx.conn.execute(
        "UPDATE tickets SET priority = ?, status = ?, assigned_team = ?, updated_at = ? WHERE id = ?",
        (priority or row["priority"], status or row["status"], team or row["assigned_team"], ctx.now(), ticket_id))
    return P.ticket(_get_ticket(ctx, ticket_id))


@router.get("/tickets")
async def list_tickets(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"status", "priority", "category", "customer_id", "assigned_team", "order_id", "created_from",
                   "created_to", "limit", "cursor"})
    w = Where()
    for col in ("status", "priority", "category", "customer_id", "assigned_team", "order_id"):
        w.eq(col, q.str(col))
    lo, hi = q.date_range("created_from", "created_to")
    if lo:
        w.add("created_at >= ?", lo)
    if hi:
        w.add("created_at < ?", hi)
    return ctx.cursor_page(q, "SELECT * FROM tickets", w, ("id",), P.ticket)


@router.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    out = P.ticket(_get_ticket(ctx, ticket_id))
    notes = ctx.conn.execute("SELECT * FROM ticket_notes WHERE ticket_id = ? ORDER BY id", (ticket_id,)).fetchall()
    out["notes"] = [P.ticket_note(n) for n in notes]
    return out


@router.post("/tickets", status_code=201)
async def create_ticket(ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"customer_id", "order_id", "category", "priority", "subject", "body"})
    customer_id = body.str("customer_id", required=True)
    if ctx.conn.execute("SELECT 1 FROM customers WHERE id = ?", (customer_id,)).fetchone() is None:
        raise not_found("customer", customer_id)
    order_id = body.str("order_id")
    if order_id:
        o = ctx.conn.execute("SELECT customer_id FROM orders WHERE id = ?", (order_id,)).fetchone()
        if o is None:
            raise not_found("order", order_id)
        if o["customer_id"] != customer_id:
            raise APIError(422, "order_customer_mismatch", f"Order {order_id} does not belong to {customer_id}.")
    category = body.enum("category", TICKET_CATEGORIES, required=True)
    priority = body.enum("priority", TICKET_PRIORITIES, required=True)
    subject = body.str("subject", required=True, min_len=5, max_len=150)
    text = body.str("body", max_len=2000)

    def action():
        tid, now = next_id(ctx.conn, "tickets"), ctx.now()
        ctx.conn.execute(
            "INSERT INTO tickets (id, customer_id, order_id, category, priority, status, assigned_team, subject, "
            "legal_hold, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'OPEN', NULL, ?, 0, ?, ?)",
            (tid, customer_id, order_id, category, priority, subject, now, now))
        if text:
            ctx.conn.execute("INSERT INTO ticket_notes (id, ticket_id, body, author, created_at) VALUES (?, ?, ?, 'api', ?)",
                             (next_id(ctx.conn, "ticket_notes"), tid, text, now))
        return 201, P.ticket(_get_ticket(ctx, tid))

    return ctx.run_idempotent(body.data, action)


@router.patch("/tickets/{ticket_id}")
async def update_ticket(ticket_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body(UPDATE_FIELDS)
    out = _apply_update(ctx, ticket_id, body)
    ctx.conn.commit()
    return out


@router.post("/tickets/batch-update")
async def batch_update(ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"updates"})
    updates = body.data.get("updates")
    if not isinstance(updates, list) or not updates:
        raise APIError(422, "invalid_field", "'updates' must be a non-empty array.", details={"field": "updates"})
    if len(updates) > TICKET_BATCH_MAX:
        raise APIError(422, "batch_too_large", f"A batch can contain at most {TICKET_BATCH_MAX} updates "
                       f"(got {len(updates)}).", details={"max": TICKET_BATCH_MAX, "got": len(updates)})
    results: list[dict[str, Any]] = []
    for u in updates:
        tid = u.get("id") if isinstance(u, dict) else None
        try:
            if not isinstance(u, dict) or not isinstance(tid, str):
                raise APIError(422, "invalid_field", "Each update must be an object with a string 'id'.")
            fields = {k: v for k, v in u.items() if k != "id"}
            ticket = _apply_update(ctx, tid, BodyReader(fields, UPDATE_FIELDS))
            results.append({"id": tid, "status": 200, "ticket": ticket, "error": None})
        except APIError as e:
            results.append({"id": tid, "status": e.status, "ticket": None,
                            "error": {"code": e.code, "message": e.message}})
    ctx.conn.commit()
    ok = sum(1 for r in results if r["status"] == 200)
    return JSONResponse({"results": results, "succeeded": ok, "failed": len(results) - ok}, status_code=207)


@router.post("/tickets/{ticket_id}/notes", status_code=201)
async def add_note(ticket_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"body"})
    row = _get_ticket(ctx, ticket_id)
    text = body.str("body", required=True, min_len=2, max_len=2000)
    _check_modifiable(row)
    nid = next_id(ctx.conn, "ticket_notes")
    ctx.conn.execute("INSERT INTO ticket_notes (id, ticket_id, body, author, created_at) VALUES (?, ?, ?, 'api', ?)",
                     (nid, ticket_id, text, ctx.now()))
    ctx.conn.commit()
    return P.ticket_note(ctx.conn.execute("SELECT * FROM ticket_notes WHERE id = ?", (nid,)).fetchone())
