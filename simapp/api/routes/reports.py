from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api.context import Ctx, api_ctx
from simapp.api.errors import APIError, invalid_enum

router = APIRouter()
GROUPS = ["city", "category", "payment_method", "courier"]


@router.get("/reports/sales")
async def sales_report(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"from", "to", "group_by"})
    if q.str("from") is None or q.str("to") is None:
        raise APIError(400, "missing_parameter", "'from' and 'to' are required.",
                       hint="Use DD-MM-YYYY, e.g. from=01-03-2026&to=31-03-2026.")
    lo, hi = q.date_range("from", "to")
    group = q.str("group_by") or "city"
    if group not in GROUPS:
        raise invalid_enum("group_by", group, GROUPS)
    if group == "category":
        sql = ("SELECT p.category AS key, COUNT(DISTINCT o.id) AS orders, SUM(oi.line_total) AS revenue "
               "FROM orders o JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id "
               "WHERE o.status = 'DELIVERED' AND o.placed_at >= ? AND o.placed_at < ? GROUP BY p.category")
    else:
        col = {"city": "shipping_city", "payment_method": "payment_method", "courier": "courier"}[group]
        sql = (f"SELECT {col} AS key, COUNT(*) AS orders, SUM(total) AS revenue FROM orders "  # nosec B608  # column comes from a fixed map after an allowlist check
               f"WHERE status = 'DELIVERED' AND placed_at >= ? AND placed_at < ? GROUP BY {col}")
    rows = ctx.conn.execute(sql + " ORDER BY revenue DESC, key", (lo, hi)).fetchall()
    return {
        "from": q.str("from"), "to": q.str("to"), "group_by": group,
        "rows": [{"key": r["key"], "orders": r["orders"], "revenue": r["revenue"]} for r in rows],
        "note": "DELIVERED orders only, grouped by IST placement date. Revenue in paise. City = shipping city.",
    }
