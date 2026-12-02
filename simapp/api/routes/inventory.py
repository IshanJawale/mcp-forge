from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api import presenters as P
from simapp.api.context import Ctx, Where, api_ctx
from simapp.api.errors import APIError, not_found
from simapp.db import next_id

router = APIRouter()


@router.get("/inventory")
async def list_inventory(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"warehouse_id", "product_id", "limit", "cursor"})
    w = Where().eq("warehouse_id", q.str("warehouse_id")).eq("product_id", q.str("product_id"))
    return ctx.cursor_page(q, "SELECT * FROM inventory", w, ("product_id", "warehouse_id"), P.inventory)


@router.get("/inventory/transfers")
async def list_transfers(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"product_id", "warehouse_id", "limit", "cursor"})
    w = Where().eq("product_id", q.str("product_id"))
    if wh := q.str("warehouse_id"):
        w.add("(from_warehouse_id = ? OR to_warehouse_id = ?)", wh, wh)
    return ctx.cursor_page(q, "SELECT * FROM inventory_transfers", w, ("id",), P.transfer)


@router.get("/inventory/transfers/{transfer_id}")
async def get_transfer(transfer_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    row = ctx.conn.execute("SELECT * FROM inventory_transfers WHERE id = ?", (transfer_id,)).fetchone()
    if row is None:
        raise not_found("transfer", transfer_id)
    return P.transfer(row)


def _warehouse(ctx: Ctx, wid: str, field: str):
    row = ctx.conn.execute("SELECT * FROM warehouses WHERE id = ?", (wid,)).fetchone()
    if row is None:
        hint = "Warehouse IDs look like 'wh_1a2b'. Codes such as 'WH-BOM' are not IDs; see GET /warehouses."
        raise APIError(404, "warehouse_not_found", f"No warehouse with id '{wid}' ({field}).", hint=hint)
    return row


@router.post("/inventory/transfers", status_code=201)
async def create_transfer(ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"product_id", "from_warehouse_id", "to_warehouse_id", "quantity", "note"})
    product_id = body.str("product_id", required=True)
    if ctx.conn.execute("SELECT 1 FROM products WHERE id = ?", (product_id,)).fetchone() is None:
        raise not_found("product", product_id)
    src = _warehouse(ctx, body.str("from_warehouse_id", required=True), "from_warehouse_id")
    dst = _warehouse(ctx, body.str("to_warehouse_id", required=True), "to_warehouse_id")
    if src["id"] == dst["id"]:
        raise APIError(422, "same_warehouse", "from_warehouse_id and to_warehouse_id must differ.")
    qty = body.int("quantity", required=True, minimum=1, maximum=1000)
    note = body.str("note", max_len=200)
    stock = ctx.conn.execute("SELECT * FROM inventory WHERE product_id = ? AND warehouse_id = ?",
                             (product_id, src["id"])).fetchone()
    available = (stock["on_hand"] - stock["reserved"]) if stock else 0
    if available < qty:
        raise APIError(409, "insufficient_stock", f"Only {available} unit(s) available at {src['code']}.",
                       hint="Available quantity is on_hand minus reserved.",
                       details={"available": available, "requested": qty})

    def action():
        now = ctx.now()
        ctx.conn.execute("UPDATE inventory SET on_hand = on_hand - ?, updated_at = ? "
                         "WHERE product_id = ? AND warehouse_id = ?", (qty, now, product_id, src["id"]))
        cur = ctx.conn.execute("UPDATE inventory SET on_hand = on_hand + ?, updated_at = ? "
                               "WHERE product_id = ? AND warehouse_id = ?", (qty, now, product_id, dst["id"]))
        if cur.rowcount == 0:
            ctx.conn.execute("INSERT INTO inventory (product_id, warehouse_id, on_hand, reserved, updated_at) "
                             "VALUES (?, ?, ?, 0, ?)", (product_id, dst["id"], qty, now))
        tid = next_id(ctx.conn, "inventory_transfers")
        ctx.conn.execute("INSERT INTO inventory_transfers (id, product_id, from_warehouse_id, to_warehouse_id, "
                         "quantity, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (tid, product_id, src["id"], dst["id"], qty, note, now))
        row = ctx.conn.execute("SELECT * FROM inventory_transfers WHERE id = ?", (tid,)).fetchone()
        return 201, P.transfer(row)

    return ctx.run_idempotent(body.data, action, flaky_kind="transfers")
