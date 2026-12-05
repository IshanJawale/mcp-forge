"""SQLite schema and connection helpers for ShopSim.

The database is in-memory: every reset regenerates it deterministically from the seed.
All money columns are integers in paise. Timestamps are UTC ISO-8601 strings
(lexicographically sortable); `promised_date` is an IST calendar date (YYYY-MM-DD).
"""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE warehouses (
    id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    city TEXT NOT NULL, state TEXT NOT NULL, capacity INTEGER NOT NULL
);
CREATE TABLE customers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
    city TEXT NOT NULL, state TEXT NOT NULL, tier TEXT NOT NULL,
    wallet_balance INTEGER NOT NULL DEFAULT 0, marketing_opt_in INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE sellers (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, state TEXT NOT NULL,
    status TEXT NOT NULL, joined_at TEXT NOT NULL
);
CREATE TABLE products (
    id TEXT PRIMARY KEY, sku TEXT UNIQUE NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
    brand TEXT NOT NULL, seller_id TEXT NOT NULL, price INTEGER NOT NULL, mrp INTEGER NOT NULL,
    active INTEGER NOT NULL, recalled INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE inventory (
    product_id TEXT NOT NULL, warehouse_id TEXT NOT NULL, on_hand INTEGER NOT NULL,
    reserved INTEGER NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (product_id, warehouse_id)
);
CREATE TABLE inventory_transfers (
    id TEXT PRIMARY KEY, product_id TEXT NOT NULL, from_warehouse_id TEXT NOT NULL,
    to_warehouse_id TEXT NOT NULL, quantity INTEGER NOT NULL, note TEXT, created_at TEXT NOT NULL
);
CREATE TABLE orders (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, status TEXT NOT NULL, placed_at TEXT NOT NULL,
    payment_method TEXT NOT NULL, subtotal INTEGER NOT NULL, discount INTEGER NOT NULL,
    shipping_fee INTEGER NOT NULL, total INTEGER NOT NULL, coupon_code TEXT,
    shipping_city TEXT NOT NULL, shipping_state TEXT NOT NULL, shipping_pincode TEXT NOT NULL,
    warehouse_id TEXT NOT NULL, courier TEXT NOT NULL, promised_date TEXT NOT NULL,
    shipped_at TEXT, delivered_at TEXT, cancelled_at TEXT, cancel_reason TEXT
);
CREATE TABLE order_items (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, product_id TEXT NOT NULL, quantity INTEGER NOT NULL,
    unit_price INTEGER NOT NULL, line_total INTEGER NOT NULL, status TEXT NOT NULL
);
CREATE TABLE shipments (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, courier TEXT NOT NULL, tracking_no TEXT NOT NULL,
    status TEXT NOT NULL, shipped_at TEXT NOT NULL, delivered_at TEXT, events TEXT NOT NULL
);
CREATE TABLE payments (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, method TEXT NOT NULL, amount INTEGER NOT NULL,
    refunded_amount INTEGER NOT NULL, status TEXT NOT NULL, captured_at TEXT, gateway_ref TEXT NOT NULL
);
CREATE TABLE refunds (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, payment_id TEXT NOT NULL, amount INTEGER NOT NULL,
    reason TEXT NOT NULL, destination TEXT NOT NULL, status TEXT NOT NULL, note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE returns (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL, order_item_id TEXT NOT NULL, reason TEXT NOT NULL,
    status TEXT NOT NULL, requested_at TEXT NOT NULL, resolved_at TEXT, resolution_note TEXT
);
CREATE TABLE tickets (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, order_id TEXT, category TEXT NOT NULL,
    priority TEXT NOT NULL, status TEXT NOT NULL, assigned_team TEXT, subject TEXT NOT NULL,
    legal_hold INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE ticket_notes (
    id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL, body TEXT NOT NULL, author TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE reviews (
    id TEXT PRIMARY KEY, product_id TEXT NOT NULL, customer_id TEXT NOT NULL, rating INTEGER NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, verified_purchase INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE coupons (
    code TEXT PRIMARY KEY, kind TEXT NOT NULL, value INTEGER NOT NULL, min_order INTEGER NOT NULL,
    max_discount INTEGER, valid_from TEXT NOT NULL, valid_to TEXT NOT NULL, usage_limit INTEGER,
    used_count INTEGER NOT NULL, active INTEGER NOT NULL
);
CREATE TABLE wallet_transactions (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, amount INTEGER NOT NULL, kind TEXT NOT NULL,
    reference_id TEXT, note TEXT, created_at TEXT NOT NULL
);

CREATE INDEX ix_orders_customer ON orders(customer_id);
CREATE INDEX ix_orders_status ON orders(status);
CREATE INDEX ix_items_order ON order_items(order_id);
CREATE INDEX ix_items_product ON order_items(product_id);
CREATE INDEX ix_payments_order ON payments(order_id);
CREATE INDEX ix_refunds_order ON refunds(order_id);
CREATE INDEX ix_returns_order ON returns(order_id);
CREATE INDEX ix_tickets_customer ON tickets(customer_id);
CREATE INDEX ix_reviews_product ON reviews(product_id);
CREATE INDEX ix_wallet_customer ON wallet_transactions(customer_id);
CREATE INDEX ix_shipments_order ON shipments(order_id);
"""

# Table -> primary key columns. Used by snapshots and the verifier.
PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    "warehouses": ("id",),
    "customers": ("id",),
    "sellers": ("id",),
    "products": ("id",),
    "inventory": ("product_id", "warehouse_id"),
    "inventory_transfers": ("id",),
    "orders": ("id",),
    "order_items": ("id",),
    "shipments": ("id",),
    "payments": ("id",),
    "refunds": ("id",),
    "returns": ("id",),
    "tickets": ("id",),
    "ticket_notes": ("id",),
    "reviews": ("id",),
    "coupons": ("code",),
    "wallet_transactions": ("id",),
}

# Prefix and zero-padded width of generated IDs, per table.
ID_FORMATS: dict[str, tuple[str, int]] = {
    "customers": ("cus_", 5),
    "sellers": ("sel_", 3),
    "products": ("prd_", 5),
    "inventory_transfers": ("trf_", 6),
    "orders": ("ord_", 6),
    "order_items": ("itm_", 7),
    "shipments": ("shp_", 6),
    "payments": ("pay_", 6),
    "refunds": ("ref_", 6),
    "returns": ("ret_", 6),
    "tickets": ("tkt_", 6),
    "ticket_notes": ("tnt_", 6),
    "reviews": ("rev_", 6),
    "wallet_transactions": ("wtx_", 7),
}


def create_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def format_id(table: str, number: int) -> str:
    prefix, width = ID_FORMATS[table]
    return f"{prefix}{number:0{width}d}"


def next_id(conn: sqlite3.Connection, table: str) -> str:
    """Next sequential ID for a table (IDs are zero-padded so MAX() sorts correctly)."""
    prefix, _ = ID_FORMATS[table]
    row = conn.execute(f"SELECT MAX(id) AS m FROM {table}").fetchone()  # nosec B608  # table is a key of ID_FORMATS
    current = int(row["m"][len(prefix):]) if row["m"] else 0
    return format_id(table, current + 1)


def snapshot(conn: sqlite3.Connection) -> dict[str, dict[str, dict]]:
    """Full dump: table -> primary-key string -> row dict."""
    out: dict[str, dict[str, dict]] = {}
    for table, pk_cols in PRIMARY_KEYS.items():
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()  # nosec B608  # table is a key of PRIMARY_KEYS
        out[table] = {"|".join(str(r[c]) for c in pk_cols): dict(r) for r in rows}
    return out
