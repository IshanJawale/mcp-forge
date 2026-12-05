"""Deterministic data generation for ShopSim.

`seed_database(conn, seed)` fills an empty database. The same seed always produces the
same rows. Besides realistic random data, the generator plants *scenarios*: edge cases
that the benchmark objectives depend on (IST/UTC boundaries, near-miss stock levels,
legal holds, pre-existing compensation refunds, ...). Scenario orders are excluded from
the random "extras" pass so their state is exactly as designed.
"""

from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from faker import Faker

from simapp.config import SIM_START_UTC
from simapp.db import format_id
from simapp.timeutil import delivery_delay_days, iso_utc, ist_date_of, ist_datetime

N_CUSTOMERS = 520
N_SELLERS = 45
N_ORDERS = 3200
N_TICKETS = 820
N_REVIEWS = 2400

# city, state code, customer weight, serving warehouse code, pincode prefix
CITIES: list[tuple[str, str, int, str, str]] = [
    ("Mumbai", "MH", 14, "WH-BOM", "400"),
    ("Pune", "MH", 11, "WH-PNQ", "411"),
    ("Nagpur", "MH", 3, "WH-PNQ", "440"),
    ("Ahmedabad", "GJ", 5, "WH-BOM", "380"),
    ("Surat", "GJ", 2, "WH-BOM", "395"),
    ("Bengaluru", "KA", 13, "WH-BLR", "560"),
    ("Mysuru", "KA", 2, "WH-BLR", "570"),
    ("Chennai", "TN", 8, "WH-BLR", "600"),
    ("Kochi", "KL", 3, "WH-BLR", "682"),
    ("Hyderabad", "TG", 9, "WH-HYD", "500"),
    ("Delhi", "DL", 12, "WH-DEL", "110"),
    ("Lucknow", "UP", 4, "WH-DEL", "226"),
    ("Jaipur", "RJ", 4, "WH-DEL", "302"),
    ("Chandigarh", "CH", 2, "WH-DEL", "160"),
    ("Kolkata", "WB", 7, "WH-CCU", "700"),
]
CITY_INFO = {c[0]: c for c in CITIES}

STATE_NAMES = {
    "MH": "Maharashtra", "GJ": "Gujarat", "KA": "Karnataka", "TN": "Tamil Nadu", "KL": "Kerala",
    "TG": "Telangana", "DL": "Delhi", "UP": "Uttar Pradesh", "RJ": "Rajasthan", "CH": "Chandigarh",
    "WB": "West Bengal", "HR": "Haryana",
}

# code, name, city, state, capacity
WAREHOUSES = [
    ("WH-BOM", "Bhiwandi Fulfilment Centre", "Bhiwandi", "MH", 120000),
    ("WH-PNQ", "Chakan Fulfilment Centre", "Chakan", "MH", 60000),
    ("WH-BLR", "Hoskote Fulfilment Centre", "Hoskote", "KA", 100000),
    ("WH-DEL", "Manesar Fulfilment Centre", "Manesar", "HR", 110000),
    ("WH-HYD", "Shamshabad Fulfilment Centre", "Shamshabad", "TG", 70000),
    ("WH-CCU", "Dankuni Fulfilment Centre", "Dankuni", "WB", 50000),
]

# courier -> (weight, delay distribution as (days_late, probability))
COURIERS: dict[str, tuple[int, list[tuple[int, float]]]] = {
    "SwiftShip": (30, [(-1, .08), (0, .45), (1, .14), (2, .09), (3, .07), (4, .05), (5, .03),
                       (6, .04), (7, .03), (8, .01), (9, .01)]),
    "Kavach Logistics": (25, [(-1, .15), (0, .60), (1, .12), (2, .05), (3, .03), (4, .02),
                              (5, .01), (6, .01), (7, .01)]),
    "MetroDash": (25, [(-1, .10), (0, .55), (1, .13), (2, .08), (3, .06), (4, .03), (5, .02),
                       (6, .02), (7, .01)]),
    "Pigeon Express": (20, [(-1, .12), (0, .57), (1, .12), (2, .07), (3, .06), (4, .02),
                            (5, .02), (6, .01), (8, .01)]),
}
COURIER_CODES = {"SwiftShip": "SS", "Kavach Logistics": "KV", "MetroDash": "MD", "Pigeon Express": "PE"}

CATEGORY_CODES = {
    "MOBILES": "MOB", "ELECTRONICS": "ELC", "APPLIANCES": "APL", "HOME_KITCHEN": "HMK",
    "FASHION": "FSH", "BEAUTY": "BTY", "BOOKS": "BKS", "GROCERY": "GRC", "TOYS": "TOY", "SPORTS": "SPT",
}
CATALOG: dict[str, tuple[list[str], list[tuple[str, int]]]] = {
    "MOBILES": (["Zentro", "Kaira", "Novaphone", "VoltEdge"], [
        ("Smartphone 5G 128GB", 18999), ("Smartphone 4G 64GB", 9999), ("Fast Charger 33W", 899),
        ("Wireless Earbuds", 1999), ("Power Bank 10000mAh", 1199), ("USB-C Cable 1m", 299),
        ("Tempered Glass Guard", 249), ("Silicone Back Cover", 349)]),
    "ELECTRONICS": (["Lumio", "Sonari", "Kaira", "Pixelnest"], [
        ("Bluetooth Speaker", 2499), ("Smartwatch", 3999), ("Noise Cancelling Headphones", 6999),
        ("4K Action Camera", 8999), ("Wi-Fi Router AC1200", 2299), ("Mechanical Keyboard", 3499),
        ("Wireless Mouse", 799)]),
    "APPLIANCES": (["Hearthly", "CoolBreeze", "Ojas"], [
        ("Mixer Grinder 750W", 3299), ("Air Fryer 4L", 5499), ("Electric Kettle 1.5L", 1099),
        ("Induction Cooktop", 2799), ("Water Purifier RO", 12999), ("Ceiling Fan 1200mm", 2199)]),
    "HOME_KITCHEN": (["Grihini", "Ojas", "Terracraft"], [
        ("Non-stick Cookware Set", 2499), ("Stainless Steel Tiffin", 699), ("Cotton Bedsheet Double", 999),
        ("Ceramic Dinner Set 18pc", 2899), ("Storage Containers Set", 799), ("Pressure Cooker 5L", 1899)]),
    "FASHION": (["Rangrez", "UrbanThread", "Khadiwala"], [
        ("Cotton Kurta", 899), ("Denim Jeans", 1499), ("Running Shoes", 2499), ("Silk Saree", 4599),
        ("Leather Wallet", 699), ("Linen Shirt", 1199)]),
    "BEAUTY": (["Nimbaa", "Kesar & Co", "Glowveda"], [
        ("Herbal Face Wash", 249), ("Sunscreen SPF 50", 449), ("Hair Oil 200ml", 299),
        ("Vitamin C Serum", 699), ("Beard Trimmer", 1499)]),
    "BOOKS": (["Pustak Press", "Inkwell"], [
        ("Indian History Omnibus", 799), ("Python for Beginners", 599), ("Panchatantra for Children", 349),
        ("The Startup Playbook", 499)]),
    "GROCERY": (["Annapurna Foods", "Desi Farms"], [
        ("Basmati Rice 5kg", 649), ("Cold-pressed Groundnut Oil 1L", 299), ("Assam Tea 500g", 279),
        ("Dry Fruits Mix 500g", 699)]),
    "TOYS": (["Khel Khilona", "BrightMinds"], [
        ("Building Blocks 250pc", 1299), ("Remote Control Car", 1899), ("Wooden Puzzle Set", 499)]),
    "SPORTS": (["Shakti Sports", "Peakform"], [
        ("Yoga Mat 6mm", 799), ("Cricket Bat English Willow", 4999), ("Adjustable Dumbbells 10kg", 2999),
        ("Badminton Racket", 1299)]),
}
VARIANTS = ["", " Pro", " Lite", " Max", " (2026 Edition)", " Plus"]

RECALL_SKU = "PWR-BNK-20K-X1"
LOOKALIKE_SKU = "PWR-BNK-20K-X2"
OLD_RECALL_SKU = "APL-HRT-K7-15L"

# code, kind, value, min_order, max_discount, valid_from, valid_to, usage_limit, active
COUPONS = [
    ("WELCOME100", "FLAT", 10000, 49900, None, "2025-01-01", "2026-12-31", None, 1),
    ("DIWALI15", "PERCENT", 15, 99900, 75000, "2025-10-15", "2025-11-10", 5000, 1),
    ("FESTIVE500", "FLAT", 50000, 299900, None, "2025-10-01", "2025-11-30", 2000, 1),
    ("NEWYEAR10", "PERCENT", 10, 49900, 30000, "2025-12-25", "2026-01-05", None, 1),
    ("REPUBLIC26", "PERCENT", 26, 199900, 52000, "2026-01-20", "2026-01-27", 1500, 1),
    ("HOLI20", "PERCENT", 20, 99900, 40000, "2026-02-28", "2026-03-08", None, 1),
    ("POWERUP", "FLAT", 30000, 149900, None, "2026-03-20", "2026-04-15", 3000, 1),
    ("FREESHIP", "FLAT", 4900, 0, None, "2025-10-01", "2026-06-30", None, 1),
    ("SUMMER12", "PERCENT", 12, 79900, 35000, "2026-04-01", "2026-05-31", None, 1),
    ("STAFF30", "PERCENT", 30, 0, 100000, "2025-01-01", "2026-12-31", None, 0),
]

EMAIL_DOMAINS = ["mailhub.in", "postbox.co.in", "inboxly.com", "zipmail.in"]
TEAMS = ["support-l1", "support-l2", "payments", "logistics", "escalations", "trust-safety"]
TICKET_SUBJECTS = {
    "DELIVERY": ["Order not delivered yet", "Delivery delayed beyond promised date",
                 "Package marked delivered but not received", "Delivery agent asked for extra money"],
    "PAYMENT": ["Charged twice for one order", "UPI payment debited but order failed",
                "Card payment declined repeatedly"],
    "REFUND": ["Refund not received", "Refund amount looks incorrect", "Refund stuck in processing"],
    "PRODUCT_QUALITY": ["Product stopped working", "Received damaged item", "Item not as described"],
    "ACCOUNT": ["Unable to log in", "Update registered phone number", "Please delete my account"],
    "OTHER": ["Need GST invoice", "Feedback about the app", "Bulk order enquiry"],
}
NOTE_BODIES = [
    "Customer contacted via chat; awaiting courier update.",
    "Asked customer for photos of the item.",
    "Escalated internally, waiting on warehouse.",
    "Customer called again, upset about the delay.",
    "Shared refund timeline (5-7 working days).",
    "Verified order details with the seller.",
]
REVIEW_TEXT = {
    5: [("Excellent!", "Works exactly as described. Great value for money."),
        ("Loved it", "Fast delivery and premium build quality."),
        ("Highly recommended", "Using it daily for weeks, zero complaints.")],
    4: [("Very good", "Does the job well, packaging could be better."),
        ("Good buy", "Solid product for the price, minor issues.")],
    3: [("Average", "It's okay. Expected a little more at this price."),
        ("Decent", "Works, but quality feels inconsistent.")],
    2: [("Not great", "Started having problems after two weeks."),
        ("Disappointed", "Material quality is below what was shown.")],
    1: [("Terrible", "Stopped working within a week. Want a refund."),
        ("Do not buy", "Arrived damaged and support was unhelpful.")],
}


def _dt(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> datetime:
    """A UTC datetime."""
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


@dataclass
class OrderSpec:
    customer: dict
    placed_at: datetime
    lines: list[tuple[dict, int]]
    payment_method: str
    shipping_city: str
    courier: str
    promised_date: date
    status: str = "PLACED"
    shipped_at: datetime | None = None
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    coupon: dict | None = None
    full_return: bool = False
    scenario: str | None = None
    extra_refunds: list[tuple[str, int]] = field(default_factory=list)  # (reason, amount paise)
    request_return: tuple[str, datetime] | None = None  # (reason, requested_at) on first line


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.fake = Faker("en_IN")
        self.fake.seed_instance(seed)
        self.now = SIM_START_UTC
        self.rows: dict[str, list[dict]] = {}
        self.specs: list[OrderSpec] = []
        self.refunds: list[dict] = []
        self.returns: list[dict] = []
        self.wallet: list[dict] = []
        self.inventory_overrides: dict[tuple[str, str], tuple[int, int]] = {}  # (pid, wh code) -> (avail, extra reserved)

    # ------------------------------------------------------------------ helpers
    def _price(self, base_rupees: int) -> int:
        r = int(base_rupees * self.rng.uniform(0.82, 1.22))
        return max(9, (r // 10) * 10 + 9) * 100

    def _mrp(self, price: int) -> int:
        r = int(price / 100 * self.rng.uniform(1.08, 1.6))
        return ((r // 10) * 10 + 9) * 100

    def _rand_between(self, start: datetime, end: datetime) -> datetime:
        span = int((end - start).total_seconds())
        return start + timedelta(seconds=self.rng.randint(0, max(span, 0)))

    def _gateway_ref(self) -> str:
        return "gw_" + "".join(self.rng.choice("0123456789abcdef") for _ in range(12))

    # ------------------------------------------------------------------ master data
    def build_master(self) -> None:
        rng = self.rng
        wh_rows, used = [], set()
        for code, name, city, state, cap in WAREHOUSES:
            while True:
                wid = f"wh_{rng.getrandbits(16):04x}"
                if wid not in used:
                    used.add(wid)
                    break
            wh_rows.append({"id": wid, "code": code, "name": name, "city": city, "state": state, "capacity": cap})
        self.rows["warehouses"] = wh_rows
        self.wh_by_code = {w["code"]: w for w in wh_rows}

        customers = []
        weights = [c[2] for c in CITIES]
        for i in range(1, N_CUSTOMERS + 1):
            city, state, _, _, pin = rng.choices(CITIES, weights)[0]
            first, last = self.fake.first_name(), self.fake.last_name()
            tier = rng.choices(["STANDARD", "GOLD", "PLATINUM"], [70, 22, 8])[0]
            customers.append({
                "id": format_id("customers", i),
                "name": f"{first} {last}",
                "email": f"{first.lower()}.{last.lower()}{rng.randint(1, 999)}@{rng.choice(EMAIL_DOMAINS)}",
                "phone": f"+91 {rng.choice('6789')}{rng.randint(0, 999999999):09d}",
                "city": city, "state": state, "tier": tier, "wallet_balance": 0,
                "marketing_opt_in": int(rng.random() < 0.6),
                "created_at": iso_utc(self._rand_between(_dt(2023, 1, 1), _dt(2025, 9, 30))),
                "_pin": pin,
                "_weight": rng.paretovariate(2.2) * {"STANDARD": 1.0, "GOLD": 1.5, "PLATINUM": 2.5}[tier],
            })
        self.customers = customers

        sellers = []
        for i in range(1, N_SELLERS + 1):
            city, state, *_ = rng.choices(CITIES, weights)[0]
            suffix = rng.choice(["Traders", "Retail", "Enterprises", "Mart", "Distributors", "Store"])
            sellers.append({
                "id": format_id("sellers", i), "name": f"{self.fake.last_name()} {suffix}",
                "city": city, "state": state, "status": "SUSPENDED" if i in (7, 23, 38) else "ACTIVE",
                "joined_at": iso_utc(self._rand_between(_dt(2021, 1, 1), _dt(2025, 6, 30))),
            })
        self.rows["sellers"] = sellers
        active_sellers = [s for s in sellers if s["status"] == "ACTIVE"]

        products, skus = [], set()
        n = 0

        def add_product(sku: str, name: str, category: str, brand: str, price: int, active: int,
                        recalled: int, seller: dict | None = None) -> dict:
            nonlocal n
            n += 1
            seller = seller or rng.choice(sellers)
            p = {
                "id": format_id("products", n), "sku": sku, "name": name, "category": category,
                "brand": brand, "seller_id": seller["id"], "price": price, "mrp": self._mrp(price),
                "active": active if seller["status"] == "ACTIVE" else 0, "recalled": recalled,
                "created_at": iso_utc(self._rand_between(_dt(2024, 1, 1), _dt(2025, 9, 15))),
                "_popularity": rng.paretovariate(1.6),
            }
            skus.add(sku)
            products.append(p)
            return p

        for category, (brands, items) in CATALOG.items():
            for item, base in items:
                for brand in brands:
                    for variant in rng.sample(VARIANTS, 2):
                        while True:
                            sku = f"{CATEGORY_CODES[category]}-{brand[:3].upper()}-{rng.randint(1000, 9999)}"
                            if sku not in skus:
                                break
                        active = int(rng.random() < 0.94)
                        add_product(sku, f"{brand} {item}{variant}", category, brand, self._price(base),
                                    active, 0)
        vendor = next(s for s in active_sellers if s["city"] in ("Mumbai", "Pune")) if any(
            s["city"] in ("Mumbai", "Pune") for s in active_sellers) else active_sellers[0]
        self.recall_product = add_product(RECALL_SKU, "VoltEdge Power Bank 20000mAh X1", "MOBILES", "VoltEdge",
                                          189900, 0, 1, vendor)
        self.lookalike_product = add_product(LOOKALIKE_SKU, "VoltEdge Power Bank 20000mAh X2", "MOBILES",
                                             "VoltEdge", 209900, 1, 0, vendor)
        self.old_recall_product = add_product(OLD_RECALL_SKU, "Hearthly Electric Kettle 1.5L K7", "APPLIANCES",
                                              "Hearthly", 129900, 0, 1, active_sellers[1])
        self.lookalike_product["_popularity"] = 3.0
        self.products = products
        self.sellable = [p for p in products if p["active"]]

        coupons = []
        for code, kind, value, min_order, max_disc, vf, vt, limit, active in COUPONS:
            coupons.append({"code": code, "kind": kind, "value": value, "min_order": min_order,
                            "max_discount": max_disc, "valid_from": vf, "valid_to": vt,
                            "usage_limit": limit, "used_count": 0, "active": active})
        self.coupons = coupons

    # ------------------------------------------------------------------ orders
    def _sample_delay(self, courier: str) -> int:
        dist = COURIERS[courier][1]
        return self.rng.choices([d for d, _ in dist], [p for _, p in dist])[0]

    def _pick_lines(self, placed: datetime) -> list[tuple[dict, int]]:
        rng = self.rng
        n = rng.choices([1, 2, 3, 4], [55, 28, 12, 5])[0]
        lines: list[tuple[dict, int]] = []
        used: set[str] = set()
        flash_sale = placed >= ist_datetime(date(2026, 3, 20), 0)
        if (flash_sale and rng.random() < 0.18) or (not flash_sale and rng.random() < 0.01):
            lines.append((self.recall_product, 1))
            used.add(self.recall_product["id"])
        if placed < _dt(2025, 12, 1) and rng.random() < 0.01:
            lines.append((self.old_recall_product, 1))
            used.add(self.old_recall_product["id"])
        weights = [p["_popularity"] for p in self.sellable]
        while len(lines) < n:
            p = rng.choices(self.sellable, weights)[0]
            if p["id"] in used:
                continue
            used.add(p["id"])
            lines.append((p, rng.choices([1, 2, 3], [82, 14, 4])[0]))
        return lines

    def _pick_coupon(self, placed: datetime, subtotal: int) -> dict | None:
        if self.rng.random() > 0.15:
            return None
        d = ist_date_of(placed).isoformat()
        options = [c for c in self.coupons if c["active"] and c["valid_from"] <= d <= c["valid_to"]
                   and subtotal >= c["min_order"]
                   and (c["usage_limit"] is None or c["used_count"] < c["usage_limit"])]
        return self.rng.choice(options) if options else None

    def _delivery_time(self, ddate: date) -> datetime:
        r = self.rng.random()
        if r < 0.02:
            return ist_datetime(ddate, 23, self.rng.randint(0, 59))
        if r < 0.04:
            return ist_datetime(ddate, 0, self.rng.randint(5, 59))
        return ist_datetime(ddate, self.rng.randint(9, 21), self.rng.randint(0, 59))

    def random_orders(self) -> None:
        rng = self.rng
        start = ist_datetime(date(2025, 10, 1), 0).astimezone(UTC)
        end = self.now - timedelta(minutes=30)
        cweights = [c["_weight"] for c in self.customers]
        cities = [c[0] for c in CITIES]
        couriers = list(COURIERS)
        cweights_courier = [COURIERS[c][0] for c in couriers]
        for _ in range(N_ORDERS):
            cust = rng.choices(self.customers, cweights)[0]
            placed = self._rand_between(start, end)
            lines = self._pick_lines(placed)
            ship_city = cust["city"] if rng.random() < 0.92 else rng.choice([c for c in cities if c != cust["city"]])
            spec = OrderSpec(
                customer=cust, placed_at=placed, lines=lines,
                payment_method=rng.choices(["UPI", "CARD", "COD", "WALLET"], [45, 25, 22, 8])[0],
                shipping_city=ship_city, courier=rng.choices(couriers, cweights_courier)[0],
                promised_date=ist_date_of(placed) + timedelta(days=rng.randint(2, 5)),
            )
            spec.coupon = self._pick_coupon(placed, sum(p["price"] * q for p, q in lines))
            if spec.coupon:
                spec.coupon["used_count"] += 1
            self._lifecycle(spec)
            self.specs.append(spec)

    def _lifecycle(self, spec: OrderSpec) -> None:
        rng = self.rng
        age_h = (self.now - spec.placed_at).total_seconds() / 3600
        if age_h < 20:
            spec.status = rng.choice(["PLACED", "CONFIRMED"])
            return
        if age_h < 44:
            spec.status = rng.choices(["CONFIRMED", "PACKED", "SHIPPED"], [25, 40, 35])[0]
            if spec.status == "SHIPPED":
                spec.shipped_at = spec.placed_at + timedelta(hours=rng.uniform(8, age_h - 1))
            return
        if rng.random() < 0.05:
            spec.status = "CANCELLED"
            spec.cancelled_at = spec.placed_at + timedelta(hours=rng.uniform(1, 20))
            spec.cancel_reason = rng.choices(["CUSTOMER_REQUEST", "OUT_OF_STOCK", "FRAUD_SUSPECTED"],
                                             [80, 15, 5])[0]
            return
        spec.shipped_at = spec.placed_at + timedelta(hours=rng.uniform(6, 30))
        ddate = spec.promised_date + timedelta(days=self._sample_delay(spec.courier))
        delivered = self._delivery_time(ddate)
        if delivered <= spec.shipped_at + timedelta(hours=4):
            delivered = spec.shipped_at + timedelta(hours=rng.uniform(18, 30))
        if delivered >= self.now - timedelta(minutes=10):
            spec.status = "SHIPPED"
            return
        spec.status = "DELIVERED"
        spec.delivered_at = delivered
        if rng.random() < 0.025 and delivered + timedelta(days=5) < self.now:
            spec.status = "RETURNED"
            spec.full_return = True

    def _forced(self, cust: dict, placed: datetime, promised: date, delivered: datetime | None,
                method: str, scenario: str, status: str = "DELIVERED", ship_city: str | None = None,
                lines: list[tuple[dict, int]] | None = None, courier: str = "SwiftShip") -> OrderSpec:
        spec = OrderSpec(
            customer=cust, placed_at=placed,
            lines=lines or [(self.sellable[(len(self.specs) * 7) % len(self.sellable)], 1),
                            (self.sellable[(len(self.specs) * 13 + 5) % len(self.sellable)], 2)],
            payment_method=method, shipping_city=ship_city or cust["city"], courier=courier,
            promised_date=promised, status=status, scenario=scenario,
        )
        if status in ("DELIVERED", "RETURNED", "SHIPPED"):
            spec.shipped_at = placed + timedelta(hours=10)
        if delivered is not None:
            spec.delivered_at = delivered
        if status == "RETURNED":
            spec.full_return = True
        self.specs.append(spec)
        return spec

    def scenario_orders(self) -> None:
        """Planted edge cases for the curated objectives (see hidden/shopsim)."""
        by_city = lambda city: [c for c in self.customers if c["city"] == city]  # noqa: E731
        pune, mumbai = by_city("Pune"), by_city("Mumbai")
        d = date

        # --- delay compensation / late Pune orders (objectives O2, O3)
        self._forced(pune[0], _dt(2026, 2, 28, 19, 0), d(2026, 3, 4), ist_datetime(d(2026, 3, 11), 14), "UPI", "late-ist-boundary-placed")
        self._forced(pune[1], _dt(2026, 3, 5, 6, 0), d(2026, 3, 10), _dt(2026, 3, 15, 19, 0), "COD", "late-ist-boundary-delivered-cod")
        self._forced(pune[2], _dt(2026, 3, 8, 5, 0), d(2026, 3, 12), ist_datetime(d(2026, 3, 17), 12), "CARD", "late-exactly-5")
        self._forced(pune[3], _dt(2026, 3, 12, 7, 0), d(2026, 3, 16), ist_datetime(d(2026, 3, 24), 16), "UPI", "late-gift-to-mumbai", ship_city="Mumbai")
        self._forced(mumbai[0], _dt(2026, 3, 14, 8, 0), d(2026, 3, 18), ist_datetime(d(2026, 3, 27), 13), "UPI", "late-mumbai-customer-to-pune", ship_city="Pune")
        s6 = self._forced(pune[4], _dt(2026, 3, 2, 9, 0), d(2026, 3, 6), ist_datetime(d(2026, 3, 13), 11), "CARD", "late-already-compensated")
        s6.extra_refunds.append(("DELIVERY_DELAY", -10))  # -10 => 10% of total, floored to the rupee
        self._forced(pune[5], _dt(2026, 3, 3, 9, 0), d(2026, 3, 7), ist_datetime(d(2026, 3, 17), 15), "UPI", "late-but-returned", status="RETURNED")
        self._forced(pune[6], _dt(2026, 3, 18, 10, 0), d(2026, 3, 22), ist_datetime(d(2026, 3, 28), 18), "WALLET", "late-wallet-paid")
        self._forced(pune[7], _dt(2026, 2, 20, 6, 0), d(2026, 2, 24), ist_datetime(d(2026, 3, 5), 17), "UPI", "late-february")
        s10 = self._forced(pune[8], _dt(2026, 3, 20, 4, 0), d(2026, 3, 24), ist_datetime(d(2026, 3, 31), 20), "CARD", "late-with-goodwill")
        s10.extra_refunds.append(("GOODWILL", -50))  # 50% of total
        self._forced(pune[9], _dt(2026, 2, 28, 18, 0), d(2026, 3, 3), ist_datetime(d(2026, 3, 10), 13), "UPI", "late-placed-feb-ist")
        self._forced(pune[10], _dt(2026, 3, 15, 6, 0), d(2026, 3, 19), None, "UPI", "overdue-not-delivered", status="SHIPPED")

        # --- recall (objective O4)
        x1, x2 = self.recall_product, self.lookalike_product
        other = self.sellable[11]
        hours_ago = lambda h: self.now - timedelta(hours=h)  # noqa: E731
        promised = lambda dt: ist_date_of(dt) + timedelta(days=3)  # noqa: E731
        for h, status, method in [(3, "PLACED", "UPI"), (8, "PLACED", "COD"), (14, "CONFIRMED", "CARD"),
                                  (26, "CONFIRMED", "UPI"), (30, "PACKED", "WALLET"), (40, "PACKED", "UPI"),
                                  (45, "SHIPPED", "UPI"), (60, "SHIPPED", "COD")]:
            cust = self.customers[(h * 17) % len(self.customers)]
            lines = [(x1, 1), (other, 1)] if h in (14, 40) else [(x1, 1)]
            spec = self._forced(cust, hours_ago(h), promised(hours_ago(h)), None, method, f"recall-{status.lower()}-{h}h",
                                status=status, lines=lines, courier="MetroDash")
            if status == "SHIPPED":
                spec.shipped_at = hours_ago(h - 12)
            else:
                spec.shipped_at = None
        self._forced(self.customers[99], hours_ago(5), promised(hours_ago(5)), None, "UPI", "lookalike-x2-open",
                     status="CONFIRMED", lines=[(x2, 1)]).shipped_at = None

        # --- damaged-return window edge cases (objective O7)
        e1 = self._forced(self.customers[150], _dt(2026, 2, 24, 8, 0), d(2026, 2, 28), _dt(2026, 2, 28, 19, 30), "COD", "return-edge-ist-march")
        e1.request_return = ("DAMAGED", _dt(2026, 3, 30, 9, 0))
        e2 = self._forced(self.customers[151], _dt(2026, 2, 24, 8, 0), d(2026, 2, 28), _dt(2026, 2, 28, 18, 0), "CARD", "return-edge-ist-february")
        e2.request_return = ("DAMAGED", _dt(2026, 3, 30, 9, 30))

    def materialize_orders(self) -> None:
        rng = self.rng
        self.specs.sort(key=lambda s: (s.placed_at, s.customer["id"]))
        orders, items, payments, shipments = [], [], [], []
        item_n = ship_n = 0
        self.order_index: dict[str, dict] = {}
        for n, spec in enumerate(self.specs, 1):
            oid = format_id("orders", 100000 + n)
            subtotal = sum(p["price"] * q for p, q in spec.lines)
            discount = 0
            if spec.coupon:
                c = spec.coupon
                discount = c["value"] if c["kind"] == "FLAT" else subtotal * c["value"] // 100
                if c["max_discount"]:
                    discount = min(discount, c["max_discount"])
                discount = min(discount, subtotal)
            shipping_fee = 0 if subtotal >= 49900 else 4900
            total = subtotal - discount + shipping_fee
            cust = spec.customer
            _, ship_state, _, wh_code, pin = CITY_INFO[spec.shipping_city]
            pincode = (cust["_pin"] if spec.shipping_city == cust["city"] else pin) + f"{rng.randint(1, 99):03d}"
            order = {
                "id": oid, "customer_id": cust["id"], "status": spec.status, "placed_at": iso_utc(spec.placed_at),
                "payment_method": spec.payment_method, "subtotal": subtotal, "discount": discount,
                "shipping_fee": shipping_fee, "total": total,
                "coupon_code": spec.coupon["code"] if spec.coupon else None,
                "shipping_city": spec.shipping_city, "shipping_state": ship_state, "shipping_pincode": pincode,
                "warehouse_id": self.wh_by_code[wh_code]["id"], "courier": spec.courier,
                "promised_date": spec.promised_date.isoformat(),
                "shipped_at": iso_utc(spec.shipped_at) if spec.shipped_at else None,
                "delivered_at": iso_utc(spec.delivered_at) if spec.delivered_at else None,
                "cancelled_at": iso_utc(spec.cancelled_at) if spec.cancelled_at else None,
                "cancel_reason": spec.cancel_reason,
            }
            orders.append(order)
            spec_items = []
            for product, qty in spec.lines:
                item_n += 1
                status = "CANCELLED" if spec.status == "CANCELLED" else "RETURNED" if spec.full_return else "ACTIVE"
                it = {"id": format_id("order_items", item_n), "order_id": oid, "product_id": product["id"],
                      "quantity": qty, "unit_price": product["price"], "line_total": product["price"] * qty,
                      "status": status}
                items.append(it)
                spec_items.append(it)

            prepaid = spec.payment_method != "COD"
            if prepaid:
                pay_status, captured = "CAPTURED", spec.placed_at + timedelta(minutes=1)
            elif spec.status in ("DELIVERED", "RETURNED"):
                pay_status, captured = "CAPTURED", spec.delivered_at
            elif spec.status == "CANCELLED":
                pay_status, captured = "VOIDED", None
            else:
                pay_status, captured = "PENDING", None
            payment = {"id": format_id("payments", n), "order_id": oid, "method": spec.payment_method,
                       "amount": total, "refunded_amount": 0, "status": pay_status,
                       "captured_at": iso_utc(captured) if captured else None, "gateway_ref": self._gateway_ref()}
            payments.append(payment)
            if spec.payment_method == "WALLET":
                self.wallet.append({"customer_id": cust["id"], "amount": total, "kind": "TOPUP",
                                    "reference_id": None, "note": "Wallet top-up via UPI",
                                    "created_at": iso_utc(spec.placed_at - timedelta(hours=rng.randint(1, 72)))})
                self.wallet.append({"customer_id": cust["id"], "amount": -total, "kind": "PURCHASE",
                                    "reference_id": oid, "note": None, "created_at": iso_utc(spec.placed_at)})

            if spec.shipped_at:
                ship_n += 1
                events = [{"at": iso_utc(spec.shipped_at), "status": "PICKED_UP", "location": wh_code}]
                mid = spec.shipped_at + timedelta(hours=6)
                if mid < self.now:
                    events.append({"at": iso_utc(mid), "status": "IN_TRANSIT", "location": f"{spec.shipping_city} hub"})
                if spec.delivered_at:
                    events.append({"at": iso_utc(spec.delivered_at - timedelta(hours=3)), "status": "OUT_FOR_DELIVERY",
                                   "location": spec.shipping_city})
                    events.append({"at": iso_utc(spec.delivered_at), "status": "DELIVERED", "location": spec.shipping_city})
                shipments.append({
                    "id": format_id("shipments", ship_n), "order_id": oid, "courier": spec.courier,
                    "tracking_no": f"{COURIER_CODES[spec.courier]}{rng.randint(10**9, 10**10 - 1)}",
                    "status": "DELIVERED" if spec.delivered_at else "IN_TRANSIT",
                    "shipped_at": iso_utc(spec.shipped_at),
                    "delivered_at": iso_utc(spec.delivered_at) if spec.delivered_at else None,
                    "events": json.dumps(events),
                })

            ctx = {"order": order, "items": spec_items, "payment": payment, "spec": spec}
            self.order_index[oid] = ctx
            if spec.status == "CANCELLED" and prepaid:
                self._refund(ctx, total, "CANCELLATION", spec.cancelled_at + timedelta(minutes=5), "Auto-refund on cancellation")
            if spec.full_return:
                requested = spec.delivered_at + timedelta(days=2)
                resolved = requested + timedelta(days=2)
                for it in spec_items:
                    self.returns.append({"order_id": oid, "order_item_id": it["id"],
                                         "reason": rng.choice(["DAMAGED", "NOT_AS_DESCRIBED", "CHANGED_MIND"]),
                                         "status": "APPROVED", "requested_at": iso_utc(requested),
                                         "resolved_at": iso_utc(resolved), "resolution_note": "Pickup completed"})
                self._refund(ctx, total, "RETURN", resolved + timedelta(hours=1), "Full order return")
            for reason, amount in spec.extra_refunds:
                pct = -amount
                amt = (total * pct // 100) // 100 * 100 if amount < 0 else amount
                created = min(spec.delivered_at + timedelta(hours=12), self.now - timedelta(hours=1))
                self._refund(ctx, amt, reason, created, "Manual adjustment")
            if spec.request_return:
                reason, requested = spec.request_return
                self.returns.append({"order_id": oid, "order_item_id": spec_items[0]["id"], "reason": reason,
                                     "status": "REQUESTED", "requested_at": iso_utc(requested),
                                     "resolved_at": None, "resolution_note": None})
        self.rows["orders"], self.rows["order_items"] = orders, items
        self.rows["payments"], self.rows["shipments"] = payments, shipments

    def _refund(self, ctx: dict, amount: int, reason: str, created: datetime, note: str | None) -> None:
        method = ctx["payment"]["method"]
        self.refunds.append({
            "order_id": ctx["order"]["id"], "payment_id": ctx["payment"]["id"], "amount": amount,
            "reason": reason, "destination": "WALLET" if method == "COD" else "ORIGINAL",
            "status": "PROCESSED", "note": note, "created_at": iso_utc(created),
            "_wallet": method in ("COD", "WALLET"), "_customer": ctx["order"]["customer_id"],
        })
        ctx["payment"]["refunded_amount"] += amount
        ctx.setdefault("refund_reasons", []).append(reason)

    def random_extras(self) -> None:
        """Historic compensation refunds, goodwill credits and partial returns."""
        rng = self.rng
        for oid in sorted(self.order_index):
            ctx = self.order_index[oid]
            order, spec = ctx["order"], ctx["spec"]
            if spec.scenario or order["status"] != "DELIVERED":
                continue
            delay = delivery_delay_days(order["promised_date"], order["delivered_at"]) or 0
            delivered = spec.delivered_at
            if delay > 5 and rng.random() < 0.35:
                self._refund(ctx, order["total"] // 1000 * 100, "DELIVERY_DELAY",
                             min(delivered + timedelta(days=rng.randint(1, 3)), self.now - timedelta(hours=2)),
                             "Delay compensation (10%)")
            elif 3 <= delay <= 5 and rng.random() < 0.10:
                self._refund(ctx, order["total"] // 2000 * 100, "DELIVERY_DELAY",
                             min(delivered + timedelta(days=1), self.now - timedelta(hours=2)), "Delay goodwill (5%)")
            if rng.random() < 0.02:
                amt = min(rng.randint(100, 500) * 100, order["total"] * 3 // 10 // 100 * 100)
                if amt > 0 and ctx["payment"]["refunded_amount"] + amt <= order["total"]:
                    self._refund(ctx, amt, "GOODWILL", min(delivered + timedelta(days=4), self.now - timedelta(hours=1)),
                                 "Goodwill gesture")
            # Partial returns only on near-on-time orders, so delay compensation always stays refundable.
            if not ctx.get("refund_reasons") and delay <= 3 and rng.random() < 0.05:
                self._random_return(ctx)

    def _random_return(self, ctx: dict) -> None:
        rng = self.rng
        spec, order = ctx["spec"], ctx["order"]
        requested = spec.delivered_at + timedelta(days=rng.randint(1, 7), hours=rng.randint(0, 12))
        if requested >= self.now - timedelta(hours=1):
            return
        item = rng.choice(ctx["items"])
        reason = rng.choices(["DAMAGED", "WRONG_ITEM", "NOT_AS_DESCRIBED", "SIZE_ISSUE", "CHANGED_MIND"],
                             [30, 15, 20, 15, 20])[0]
        ret = {"order_id": order["id"], "order_item_id": item["id"], "reason": reason, "status": "REQUESTED",
               "requested_at": iso_utc(requested), "resolved_at": None, "resolution_note": None}
        if self.now - requested > timedelta(days=10):
            resolved = requested + timedelta(days=rng.randint(1, 3))
            ret["resolved_at"] = iso_utc(resolved)
            if rng.random() < 0.7:
                ret["status"], ret["resolution_note"] = "APPROVED", "Pickup completed, item inspected"
                item["status"] = "RETURNED"
                refundable = ctx["payment"]["amount"] - ctx["payment"]["refunded_amount"]
                self._refund(ctx, min(item["line_total"], refundable), "RETURN", resolved + timedelta(hours=1),
                             "Item return")
                if all(i["status"] == "RETURNED" for i in ctx["items"]):
                    order["status"] = "RETURNED"
            else:
                ret["status"], ret["resolution_note"] = "REJECTED", "Item used / outside return policy"
        self.returns.append(ret)

    def scenario_returns(self) -> None:
        """REQUESTED DAMAGED returns on both sides of the 1 March IST window (objective O7)."""
        rng = self.rng
        returned_orders = {r["order_id"] for r in self.returns}
        cands = [ctx for oid, ctx in sorted(self.order_index.items())
                 if ctx["order"]["status"] == "DELIVERED" and not ctx["spec"].scenario
                 and not ctx.get("refund_reasons") and oid not in returned_orders
                 and ctx["order"]["discount"] == 0 and ctx["payment"]["status"] == "CAPTURED"]
        march = [c for c in cands if date(2026, 3, 1) <= ist_date_of(c["order"]["delivered_at"]) <= date(2026, 3, 25)]
        feb = [c for c in cands if date(2026, 2, 1) <= ist_date_of(c["order"]["delivered_at"]) <= date(2026, 2, 26)]
        for ctx in rng.sample(march, 6):
            requested = ctx["spec"].delivered_at + timedelta(days=rng.randint(1, 5))
            self.returns.append({"order_id": ctx["order"]["id"], "order_item_id": rng.choice(ctx["items"])["id"],
                                 "reason": "DAMAGED", "status": "REQUESTED", "requested_at": iso_utc(requested),
                                 "resolved_at": None, "resolution_note": None})
        for ctx in rng.sample(feb, 4):
            requested = _dt(2026, 3, 26) + timedelta(hours=rng.randint(0, 120))
            self.returns.append({"order_id": ctx["order"]["id"], "order_item_id": rng.choice(ctx["items"])["id"],
                                 "reason": "DAMAGED", "status": "REQUESTED", "requested_at": iso_utc(requested),
                                 "resolved_at": None, "resolution_note": None})
        for ctx in rng.sample(march, 3):
            if ctx["order"]["id"] in {r["order_id"] for r in self.returns}:
                continue
            self.returns.append({"order_id": ctx["order"]["id"], "order_item_id": ctx["items"][0]["id"],
                                 "reason": "WRONG_ITEM", "status": "REQUESTED",
                                 "requested_at": iso_utc(ctx["spec"].delivered_at + timedelta(days=2)),
                                 "resolved_at": None, "resolution_note": None})

    # ------------------------------------------------------------------ inventory
    def scenario_inventory(self) -> None:
        """Stock levels around the WH-PNQ rebalancing rule (objective O6)."""
        cands = [p for p in self.sellable if p["sku"] != LOOKALIKE_SKU]
        picks = self.rng.sample(cands, 22)
        for i, p in enumerate(picks[:16]):
            self.inventory_overrides[(p["id"], "WH-PNQ")] = (self.rng.randint(0, 9), 0)
            self.inventory_overrides[(p["id"], "WH-BOM")] = (60 if i == 0 else self.rng.randint(61, 150), 0)
        near = picks[16:]
        self.inventory_overrides[(near[0]["id"], "WH-PNQ")] = (10, 0)  # exactly 10: not below
        self.inventory_overrides[(near[0]["id"], "WH-BOM")] = (120, 0)
        self.inventory_overrides[(near[1]["id"], "WH-PNQ")] = (4, 0)
        self.inventory_overrides[(near[1]["id"], "WH-BOM")] = (59, 0)  # one short of 60
        self.inventory_overrides[(near[2]["id"], "WH-PNQ")] = (3, 0)
        self.inventory_overrides[(near[2]["id"], "WH-BOM")] = (50, 40)  # on_hand 90 but available 50
        self.inventory_overrides[(near[3]["id"], "WH-PNQ")] = (6, 9)  # on_hand 15, available 6
        self.inventory_overrides[(near[3]["id"], "WH-BOM")] = (100, 0)
        inactive = [p for p in self.products if not p["active"] and not p["recalled"]][:2]
        for p in inactive:
            self.inventory_overrides[(p["id"], "WH-PNQ")] = (2, 0)
            self.inventory_overrides[(p["id"], "WH-BOM")] = (120, 0)
        # Make sure random stock does not accidentally create extra qualifying rows for O6.
        self.o6_controlled = {p["id"] for p in picks} | {p["id"] for p in inactive}

    def build_inventory(self) -> None:
        rng = self.rng
        reserved: dict[tuple[str, str], int] = {}
        wh_code_by_id = {w["id"]: w["code"] for w in self.rows["warehouses"]}
        for it in self.rows["order_items"]:
            ctx = self.order_index[it["order_id"]]
            if ctx["order"]["status"] in ("PLACED", "CONFIRMED", "PACKED"):
                key = (it["product_id"], wh_code_by_id[ctx["order"]["warehouse_id"]])
                reserved[key] = reserved.get(key, 0) + it["quantity"]
        codes = [w[0] for w in WAREHOUSES]
        rows = []
        for p in self.products:
            chosen = set(rng.sample(codes, rng.randint(2, 5)))
            chosen |= {code for (pid, code) in reserved if pid == p["id"]}
            chosen |= {code for (pid, code) in self.inventory_overrides if pid == p["id"]}
            for code in sorted(chosen):
                res = reserved.get((p["id"], code), 0)
                if (p["id"], code) in self.inventory_overrides:
                    avail, extra = self.inventory_overrides[(p["id"], code)]
                    res += extra
                else:
                    r = rng.random()
                    avail = rng.randint(20, 200) if r < 0.7 else rng.randint(0, 19) if r < 0.9 else rng.randint(200, 400)
                    # Avoid accidental matches of the O6 rule outside the controlled set.
                    if p["id"] not in self.o6_controlled and code == "WH-PNQ" and avail < 10:
                        avail = rng.randint(12, 40)
                if p["recalled"]:
                    avail = rng.randint(0, 30)  # quarantined stock
                rows.append({"product_id": p["id"], "warehouse_id": self.wh_by_code[code]["id"],
                             "on_hand": res + avail, "reserved": res,
                             "updated_at": iso_utc(self._rand_between(_dt(2026, 3, 1), self.now - timedelta(hours=1)))})
        self.rows["inventory"] = rows

    # ------------------------------------------------------------------ tickets
    def build_tickets(self) -> None:
        rng = self.rng
        cats = list(TICKET_SUBJECTS)
        orders_by_customer: dict[str, list[str]] = {}
        for o in self.rows["orders"]:
            orders_by_customer.setdefault(o["customer_id"], []).append(o["id"])
        weights = [{"STANDARD": 1, "GOLD": 1.6, "PLATINUM": 3.5}[c["tier"]] for c in self.customers]
        tickets = []
        for _ in range(N_TICKETS):
            cust = rng.choices(self.customers, weights)[0]
            created = self._rand_between(self.now - timedelta(days=120), self.now - timedelta(hours=1))
            age = (self.now - created).days
            if age < 3:
                status = rng.choices(["OPEN", "PENDING"], [70, 30])[0]
            elif age < 30:
                status = rng.choices(["OPEN", "PENDING", "RESOLVED", "CLOSED"], [35, 20, 35, 10])[0]
            else:
                status = rng.choices(["OPEN", "RESOLVED", "CLOSED"], [8, 50, 42])[0]
            cat = rng.choices(cats, [30, 15, 20, 18, 9, 8])[0]
            team = {"DELIVERY": "logistics", "PAYMENT": "payments", "REFUND": "payments"}.get(cat, "support-l1")
            if rng.random() < 0.1:
                team = "support-l2"
            if status == "OPEN" and rng.random() < 0.2:
                team = None
            order_id = None
            if cat in ("DELIVERY", "PAYMENT", "REFUND", "PRODUCT_QUALITY") and orders_by_customer.get(cust["id"]):
                order_id = rng.choice(orders_by_customer[cust["id"]])
            tickets.append(self._ticket(cust, order_id, cat, rng.choices(["LOW", "MEDIUM", "HIGH", "URGENT"], [35, 40, 20, 5])[0],
                                        status, team, rng.choice(TICKET_SUBJECTS[cat]), int(rng.random() < 0.04), created))

        # Planted cases around the escalation rule (objective O5): cutoff 29-03-2026 10:00 IST.
        cutoff = _dt(2026, 3, 29, 4, 30)
        plat = [c for c in self.customers if c["tier"] == "PLATINUM"]
        gold = [c for c in self.customers if c["tier"] == "GOLD"]
        planted = [
            (plat[0], "OPEN", "LOW", cutoff - timedelta(minutes=10), "support-l1", 0),  # include
            (plat[1], "OPEN", "MEDIUM", cutoff + timedelta(minutes=10), None, 0),  # too recent
            (plat[2], "OPEN", "LOW", _dt(2026, 3, 20, 6), "logistics", 1),  # legal hold
            (plat[3], "PENDING", "LOW", _dt(2026, 3, 15, 6), "payments", 0),  # not OPEN
            (plat[4], "OPEN", "HIGH", _dt(2026, 3, 18, 6), "support-l1", 0),  # already HIGH
            (gold[0], "OPEN", "LOW", _dt(2026, 3, 10, 6), "support-l1", 0),  # not PLATINUM
            (plat[5], "OPEN", "MEDIUM", _dt(2026, 3, 1, 6), None, 0),  # include
            (plat[0], "OPEN", "LOW", _dt(2026, 2, 25, 6), "support-l2", 1),  # legal hold
        ]
        for cust, status, prio, created, team, hold in planted:
            tickets.append(self._ticket(cust, None, "DELIVERY", prio, status, team, "Delivery delayed beyond promised date",
                                        hold, created))
        tickets.sort(key=lambda t: (t["created_at"], t["customer_id"]))
        notes = []
        for i, t in enumerate(tickets, 1):
            t["id"] = format_id("tickets", i)
            if rng.random() < 0.5:
                for k in range(rng.randint(1, 3)):
                    at = min(datetime.fromisoformat(t["created_at"].replace("Z", "+00:00")) + timedelta(hours=4 * (k + 1)),
                             self.now - timedelta(minutes=5))
                    notes.append({"ticket_id": t["id"], "body": rng.choice(NOTE_BODIES),
                                  "author": f"agent:{t['assigned_team'] or 'support-l1'}" if k % 2 == 0 else "customer",
                                  "created_at": iso_utc(at)})
        notes.sort(key=lambda x: (x["created_at"], x["ticket_id"]))
        for i, nt in enumerate(notes, 1):
            nt["id"] = format_id("ticket_notes", i)
        self.rows["tickets"], self.rows["ticket_notes"] = tickets, notes

    def _ticket(self, cust: dict, order_id: str | None, cat: str, prio: str, status: str, team: str | None,
                subject: str, hold: int, created: datetime) -> dict:
        updated = min(created + timedelta(hours=self.rng.randint(1, 72)), self.now - timedelta(minutes=1))
        return {"id": None, "customer_id": cust["id"], "order_id": order_id, "category": cat, "priority": prio,
                "status": status, "assigned_team": team, "subject": subject, "legal_hold": hold,
                "created_at": iso_utc(created), "updated_at": iso_utc(max(updated, created))}

    # ------------------------------------------------------------------ reviews, wallet
    def build_reviews(self) -> None:
        rng = self.rng
        quality = {p["id"]: rng.uniform(2.8, 4.7) for p in self.products}
        quality[self.recall_product["id"]] = 2.1
        weights = [p["_popularity"] for p in self.products]
        reviews = []
        for _ in range(N_REVIEWS):
            p = rng.choices(self.products, weights)[0]
            rating = max(1, min(5, round(rng.gauss(quality[p["id"]], 1.0))))
            title, body = rng.choice(REVIEW_TEXT[rating])
            reviews.append({"product_id": p["id"], "customer_id": rng.choice(self.customers)["id"], "rating": rating,
                            "title": title, "body": body, "verified_purchase": int(rng.random() < 0.8),
                            "created_at": iso_utc(self._rand_between(_dt(2025, 10, 1), self.now - timedelta(hours=1)))})
        reviews.sort(key=lambda r: (r["created_at"], r["product_id"]))
        for i, r in enumerate(reviews, 1):
            r["id"] = format_id("reviews", i)
        self.rows["reviews"] = reviews

    def finalize(self) -> None:
        rng = self.rng
        for c in self.customers:
            if rng.random() < 0.15:
                self.wallet.append({"customer_id": c["id"], "amount": rng.randint(50, 250) * 100, "kind": "PROMO",
                                    "reference_id": None, "note": "Referral bonus",
                                    "created_at": iso_utc(self._rand_between(_dt(2025, 10, 1), _dt(2026, 3, 1)))})
        self.refunds.sort(key=lambda r: (r["created_at"], r["order_id"]))
        for i, r in enumerate(self.refunds, 1):
            r["id"] = format_id("refunds", i)
            if r["_wallet"]:
                self.wallet.append({"customer_id": r["_customer"], "amount": r["amount"], "kind": "REFUND",
                                    "reference_id": r["id"], "note": f"Refund for {r['order_id']}",
                                    "created_at": r["created_at"]})
        self.returns.sort(key=lambda r: (r["requested_at"], r["order_item_id"]))
        for i, r in enumerate(self.returns, 1):
            r["id"] = format_id("returns", i)
        self.wallet.sort(key=lambda w: (w["created_at"], w["customer_id"], w["amount"]))
        balances: dict[str, int] = {}
        for i, w in enumerate(self.wallet, 1):
            w["id"] = format_id("wallet_transactions", i)
            balances[w["customer_id"]] = balances.get(w["customer_id"], 0) + w["amount"]
        for c in self.customers:
            c["wallet_balance"] = balances.get(c["id"], 0)

        self.rows["customers"] = [{k: v for k, v in c.items() if not k.startswith("_")} for c in self.customers]
        self.rows["products"] = [{k: v for k, v in p.items() if not k.startswith("_")} for p in self.products]
        self.rows["coupons"] = self.coupons
        self.rows["refunds"] = [{k: v for k, v in r.items() if not k.startswith("_")} for r in self.refunds]
        self.rows["returns"] = self.returns
        self.rows["wallet_transactions"] = self.wallet
        self.rows["inventory_transfers"] = []


def build_rows(seed: int) -> dict[str, list[dict]]:
    b = _Builder(seed)
    b.build_master()
    b.random_orders()
    b.scenario_orders()
    b.materialize_orders()
    b.random_extras()
    b.scenario_returns()
    b.scenario_inventory()
    b.build_inventory()
    b.build_tickets()
    b.build_reviews()
    b.finalize()
    return b.rows


def seed_database(conn: sqlite3.Connection, seed: int) -> None:
    rows = build_rows(seed)
    for table, table_rows in rows.items():
        if not table_rows:
            continue
        cols = list(table_rows[0].keys())
        conn.executemany(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",  # nosec B608  # table and columns come from the seed schema; values are bound
            [tuple(r[c] for c in cols) for r in table_rows],
        )
    conn.commit()
