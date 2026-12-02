from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api import presenters as P
from simapp.api.context import Ctx, Where, api_ctx
from simapp.api.errors import APIError, not_found

router = APIRouter()


def _get_return(ctx: Ctx, return_id: str):
    row = ctx.conn.execute("SELECT * FROM returns WHERE id = ?", (return_id,)).fetchone()
    if row is None:
        raise not_found("return", return_id)
    return row


def _require_pending(row) -> None:
    if row["status"] != "REQUESTED":
        raise APIError(409, "return_not_pending", f"Return {row['id']} is already {row['status']}.",
                       details={"status": row["status"]})


@router.get("/returns")
async def list_returns(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"status", "reason", "order_id", "limit", "cursor"})
    w = Where().eq("status", q.str("status")).eq("reason", q.str("reason")).eq("order_id", q.str("order_id"))
    return ctx.cursor_page(q, "SELECT * FROM returns", w, ("id",), P.return_)


@router.get("/returns/{return_id}")
async def get_return(return_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return P.return_(_get_return(ctx, return_id))


@router.post("/returns/{return_id}/approve")
async def approve_return(return_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"note"})
    ret = _get_return(ctx, return_id)
    _require_pending(ret)
    note = body.str("note", max_len=300) or "Approved"
    conn, now = ctx.conn, ctx.now()
    item = conn.execute("SELECT * FROM order_items WHERE id = ?", (ret["order_item_id"],)).fetchone()
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (ret["order_id"],)).fetchone()
    conn.execute("UPDATE returns SET status = 'APPROVED', resolved_at = ?, resolution_note = ? WHERE id = ?",
                 (now, note, return_id))
    conn.execute("UPDATE order_items SET status = 'RETURNED' WHERE id = ?", (item["id"],))
    cur = conn.execute("UPDATE inventory SET on_hand = on_hand + ?, updated_at = ? WHERE product_id = ? AND warehouse_id = ?",
                       (item["quantity"], now, item["product_id"], order["warehouse_id"]))
    if cur.rowcount == 0:
        conn.execute("INSERT INTO inventory (product_id, warehouse_id, on_hand, reserved, updated_at) VALUES (?, ?, ?, 0, ?)",
                     (item["product_id"], order["warehouse_id"], item["quantity"], now))
    remaining = conn.execute("SELECT COUNT(*) AS n FROM order_items WHERE order_id = ? AND status = 'ACTIVE'",
                             (order["id"],)).fetchone()["n"]
    if remaining == 0:
        conn.execute("UPDATE orders SET status = 'RETURNED' WHERE id = ?", (order["id"],))
    conn.commit()
    return P.return_(_get_return(ctx, return_id))


@router.post("/returns/{return_id}/reject")
async def reject_return(return_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"note"})
    ret = _get_return(ctx, return_id)
    _require_pending(ret)
    note = body.str("note", required=True, min_len=5, max_len=300)
    ctx.conn.execute("UPDATE returns SET status = 'REJECTED', resolved_at = ?, resolution_note = ? WHERE id = ?",
                     (ctx.now(), note, return_id))
    ctx.conn.commit()
    return P.return_(_get_return(ctx, return_id))
