"""Catalog endpoints: sellers, products, reviews, warehouses, coupons.

Catalog list endpoints use the legacy *page-based* pagination (page / per_page / items).
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends

from simapp.api import presenters as P
from simapp.api.context import Ctx, Where, api_ctx
from simapp.api.enums import COUPON_KINDS
from simapp.api.errors import APIError, not_found

router = APIRouter()


def _get(ctx: Ctx, table: str, kind: str, ident: str, col: str = "id"):
    row = ctx.conn.execute(f"SELECT * FROM {table} WHERE {col} = ?", (ident,)).fetchone()  # nosec B608  # table and column are code constants; the id is bound
    if row is None:
        raise not_found(kind, ident)
    return row


# ------------------------------------------------------------------ sellers
@router.get("/sellers")
async def list_sellers(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"city", "state", "status", "page", "per_page"})
    w = Where().eq("city", q.str("city")).eq("state", q.str("state")).eq("status", q.str("status"))
    return ctx.page_page(q, "sellers", w, "id", P.seller)


@router.get("/sellers/{seller_id}")
async def get_seller(seller_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return P.seller(_get(ctx, "sellers", "seller", seller_id))


# ------------------------------------------------------------------ products
@router.get("/products")
async def list_products(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"category", "seller_id", "brand", "active", "recalled", "q", "sku", "page", "per_page"})
    w = Where().eq("category", q.str("category")).eq("seller_id", q.str("seller_id")).eq("brand", q.str("brand"))
    w.eq("sku", q.str("sku"))
    if (a := q.bool("active")) is not None:
        w.add("active = ?", int(a))
    if (rc := q.bool("recalled")) is not None:
        w.add("recalled = ?", int(rc))
    if s := q.str("q"):
        w.add("lower(name) LIKE ?", f"%{s.lower()}%")
    return ctx.page_page(q, "products", w, "id", P.product)


@router.get("/products/{product_id}")
async def get_product(product_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return P.product(_get(ctx, "products", "product", product_id))


@router.patch("/products/{product_id}")
async def update_product(product_id: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"price", "mrp", "active"})
    row = _get(ctx, "products", "product", product_id)
    price = body.int("price", minimum=100, money=True)
    mrp = body.int("mrp", minimum=100, money=True)
    active = body.bool("active")
    if price is None and mrp is None and active is None:
        raise APIError(422, "empty_update", "Provide at least one of: price, mrp, active.")
    new_price, new_mrp = price if price is not None else row["price"], mrp if mrp is not None else row["mrp"]
    if new_price > new_mrp:
        raise APIError(422, "price_exceeds_mrp", "price cannot be greater than mrp.",
                       details={"price": new_price, "mrp": new_mrp})
    if active and row["recalled"]:
        raise APIError(409, "product_recalled", "A recalled product cannot be re-activated.")
    ctx.conn.execute("UPDATE products SET price = ?, mrp = ?, active = ? WHERE id = ?",
                     (new_price, new_mrp, int(active) if active is not None else row["active"], product_id))
    ctx.conn.commit()
    return P.product(_get(ctx, "products", "product", product_id))


# ------------------------------------------------------------------ reviews
@router.get("/products/{product_id}/reviews")
async def product_reviews(product_id: str, ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"min_rating", "verified", "page", "per_page"})
    _get(ctx, "products", "product", product_id)
    w = Where().eq("product_id", product_id)
    if (m := q.int("min_rating", minimum=1)) is not None:
        w.add("rating >= ?", m)
    if (v := q.bool("verified")) is not None:
        w.add("verified_purchase = ?", int(v))
    return ctx.page_page(q, "reviews", w, "id", P.review)


@router.get("/reviews")
async def list_reviews(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"product_id", "customer_id", "min_rating", "verified", "page", "per_page"})
    w = Where().eq("product_id", q.str("product_id")).eq("customer_id", q.str("customer_id"))
    if (m := q.int("min_rating", minimum=1)) is not None:
        w.add("rating >= ?", m)
    if (v := q.bool("verified")) is not None:
        w.add("verified_purchase = ?", int(v))
    return ctx.page_page(q, "reviews", w, "id", P.review)


# ------------------------------------------------------------------ warehouses
@router.get("/warehouses")
async def list_warehouses(ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    rows = ctx.conn.execute("SELECT * FROM warehouses ORDER BY code").fetchall()
    return {"data": [P.warehouse(r) for r in rows]}


@router.get("/warehouses/{warehouse_id}")
async def get_warehouse(warehouse_id: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return P.warehouse(_get(ctx, "warehouses", "warehouse", warehouse_id))


# ------------------------------------------------------------------ coupons
@router.get("/coupons")
async def list_coupons(ctx: Ctx = Depends(api_ctx)):
    q = ctx.query({"active", "page", "per_page"})
    w = Where()
    if (a := q.bool("active")) is not None:
        w.add("active = ?", int(a))
    return ctx.page_page(q, "coupons", w, "code", P.coupon)


@router.get("/coupons/{code}")
async def get_coupon(code: str, ctx: Ctx = Depends(api_ctx)):
    ctx.query(set())
    return P.coupon(_get(ctx, "coupons", "coupon", code, col="code"))


@router.post("/coupons", status_code=201)
async def create_coupon(ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"code", "kind", "value", "min_order", "max_discount", "valid_from", "valid_to",
                           "usage_limit"})
    code = body.str("code", required=True)
    if not re.fullmatch(r"[A-Z0-9]{4,20}", code):
        raise APIError(422, "invalid_field", "code must be 4-20 characters of A-Z and 0-9.", details={"field": "code"})
    kind = body.enum("kind", COUPON_KINDS, required=True)
    value = body.int("value", required=True, minimum=1)
    if kind == "PERCENT" and value > 90:
        raise APIError(422, "invalid_field", "PERCENT coupons must have value 1-90.", details={"field": "value"})
    min_order = body.int("min_order", minimum=0, money=True) or 0
    max_discount = body.int("max_discount", minimum=100, money=True)
    valid_from = body.date("valid_from", required=True)
    valid_to = body.date("valid_to", required=True)
    if valid_from > valid_to:
        raise APIError(422, "invalid_date_range", "valid_from is after valid_to.")
    usage_limit = body.int("usage_limit", minimum=1)
    if ctx.conn.execute("SELECT 1 FROM coupons WHERE code = ?", (code,)).fetchone():
        raise APIError(409, "coupon_exists", f"Coupon '{code}' already exists.")

    def action():
        ctx.conn.execute(
            "INSERT INTO coupons (code, kind, value, min_order, max_discount, valid_from, valid_to, usage_limit, "
            "used_count, active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 1)",
            (code, kind, value, min_order, max_discount, valid_from.isoformat(), valid_to.isoformat(), usage_limit))
        return 201, P.coupon(_get(ctx, "coupons", "coupon", code, col="code"))

    return ctx.run_idempotent(body.data, action)


@router.patch("/coupons/{code}")
async def update_coupon(code: str, ctx: Ctx = Depends(api_ctx)):
    body = await ctx.body({"active", "usage_limit", "valid_to"})
    row = _get(ctx, "coupons", "coupon", code, col="code")
    active = body.bool("active")
    usage_limit = body.int("usage_limit", minimum=1)
    valid_to = body.date("valid_to")
    if active is None and usage_limit is None and valid_to is None:
        raise APIError(422, "empty_update", "Provide at least one of: active, usage_limit, valid_to.")
    ctx.conn.execute(
        "UPDATE coupons SET active = ?, usage_limit = ?, valid_to = ? WHERE code = ?",
        (int(active) if active is not None else row["active"],
         usage_limit if usage_limit is not None else row["usage_limit"],
         valid_to.isoformat() if valid_to else row["valid_to"], code))
    ctx.conn.commit()
    return P.coupon(_get(ctx, "coupons", "coupon", code, col="code"))
