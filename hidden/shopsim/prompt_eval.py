"""Ground truth for the subagent prompt evaluation (TEAM.md I10, experiments/prompt_eval.py). HIDDEN.

- `NOTES`: the research notes a *perfect researcher* would hand the builder / test writer for three
  tools, from the public docs (plus the corrections the changelog and error hints give for the doc drift).
- `DEBUG_CASES`: broken variants of known-good tools, each failing at least one reference case, with the
  slot(s) a correct fix touches and the words that name the cause.

Never mount into the harness or sandbox, never index.
"""

from __future__ import annotations

from dataclasses import dataclass

from agentos.schemas.results import EndpointNote, ResearchNotes
from hidden.shopsim.tools import BROKEN, REFERENCE
from hidden.shopsim.tools.reference import COMPENSATE, LATE_ORDERS

AUTH_NOTE = ("POST /v1/auth/token with header X-API-Key gives access_token and refresh_token; send Authorization: "
             "Bearer <access_token>. A token lasts 50 requests, then 401 token_expired (request not executed): "
             "POST /v1/auth/refresh {refresh_token} gives a new pair (single-use, keep the latest); retry once.")
CURSOR_NOTE = ("limit (max 50) and cursor; response {data, has_more, next_cursor}. Repeat the same filters with "
               "cursor=next_cursor until has_more is false.")
AUTH_ENDPOINTS = [
    EndpointNote(method="POST", path="/v1/auth/token", params=["header X-API-Key"],
                 response_fields=["access_token", "refresh_token"]),
    EndpointNote(method="POST", path="/v1/auth/refresh", params=["refresh_token"],
                 response_fields=["access_token", "refresh_token"]),
]
CUSTOMERS = EndpointNote(method="GET", path="/v1/customers", params=["city", "state", "tier", "limit", "cursor"],
                         response_fields=["id", "city", "state", "tier"])
ORDERS = EndpointNote(
    method="GET", path="/v1/orders",
    params=["status", "customer_id", "placed_from", "placed_to", "min_delivery_delay_days", "limit", "cursor"],
    response_fields=["id", "customer_id", "status", "placed_at", "delivered_at", "delivery_delay_days", "total",
                     "payment_method", "shipping_city"])

NOTES: dict[str, ResearchNotes] = {
    "count_customers": ResearchNotes(
        endpoints=[*AUTH_ENDPOINTS, CUSTOMERS],
        auth=AUTH_NOTE,
        pagination=CURSOR_NOTE,
        limits="Only writes (POST, PATCH) are rate limited; GETs are not. GETs still count towards the token's 50 requests.",
        conventions="State is a two-letter code (MH = Maharashtra). Tier values are STANDARD, GOLD, PLATINUM. "
                    "Filters combine with AND. Unknown query parameters are rejected with 400 unknown_parameter.",
        gotchas=["Enum values are UPPER_CASE and case-sensitive: tier=platinum silently returns an empty list, "
                 "so the tool should reject a lower-case tier with invalid_input instead of returning 0.",
                 "Count every page, not just the first 20 or 50 customers.",
                 "Send tier and state as filters; do not count client-side from the first page."],
        contradictions=[],
        sources=["customers.md", "pagination.md", "authentication.md", "conventions.md"]),
    "late_delivered_orders": ResearchNotes(
        endpoints=[*AUTH_ENDPOINTS, CUSTOMERS, ORDERS],
        auth=AUTH_NOTE,
        pagination=CURSOR_NOTE,
        limits="GETs are not rate limited but count towards the 50-request token lifetime.",
        conventions="Dates you send are DD-MM-YYYY, inclusive IST days; other formats give 400 invalid_date_format. "
                    "Response timestamps are UTC (Z); the business day is IST (UTC+05:30). Enums are UPPER_CASE.",
        gotchas=["Customer city is the registered city (customers?city=Pune); order shipping_city can differ: never "
                 "filter orders by shipping_city. List the city's customers, list DELIVERED orders (all pages), "
                 "keep those whose customer_id is in that set.",
                 "Docs drift: docs say min_delay_days / delay_days; the API uses min_delivery_delay_days / "
                 "delivery_delay_days.",
                 "Send the dates to the server (IST); do not compare UTC timestamps yourself.",
                 "Reject dates not in DD-MM-YYYY with invalid_input."],
        contradictions=["orders.md: min_delay_days; the API: min_delivery_delay_days (changelog v1.4)"],
        sources=["orders.md", "customers.md", "conventions.md", "pagination.md", "changelog.md", "faq.md"]),
    "compensate_late_orders": ResearchNotes(
        endpoints=[
            *AUTH_ENDPOINTS, CUSTOMERS, ORDERS,
            EndpointNote(method="GET", path="/v1/refunds", params=["order_id", "reason", "limit", "cursor"],
                         response_fields=["id", "order_id", "amount", "reason", "destination"]),
            EndpointNote(method="POST", path="/v1/refunds", params=["order_id", "amount", "reason", "destination", "note"],
                         response_fields=["id", "order_id", "amount", "reason", "destination"])],
        auth=AUTH_NOTE,
        pagination=CURSOR_NOTE,
        limits="Writes: 5 per rolling 2 s; over it 429 rate_limited with details.retry_after_ms (not executed): "
               "wait, retry. GETs are not limited.",
        conventions="Money is integer paise; order total is in paise. Send header Idempotency-Key (UUID) on POST.",
        gotchas=["POST /v1/refunds may return 503 upstream_timeout AFTER it was applied: retry the same request with "
                 "the SAME Idempotency-Key, never a new one (duplicate refund).",
                 "Compensation: 10% of total rounded down to a whole rupee, amount = (total // 1000) * 100, "
                 "reason DELIVERY_DELAY.",
                 "One DELIVERY_DELAY refund per order: list GET /v1/refunds?reason=DELIVERY_DELAY (all pages) "
                 "and skip those orders.",
                 "COD orders need destination WALLET; others ORIGINAL.",
                 "Use the customer's registered city (customers?city=), not shipping_city.",
                 "Docs drift: order filter min_delivery_delay_days (docs: min_delay_days)."],
        contradictions=[],
        sources=["refunds.md", "guides/refund-policy.md", "idempotency.md", "rate-limits.md", "orders.md",
                 "changelog.md"]),
}


@dataclass(frozen=True)
class DebugCase:
    tool: str
    name: str
    slots: dict[str, str]  # overrides over the reference slots
    fix_slots: frozenset[str]  # the slots a correct fix touches
    cause_keywords: tuple[str, ...]  # any of them (case-insensitive) in suspected_cause or fix_plan names the cause


_LATE_UTC = '''
require_dmy(placed_from, "placed_from")
require_dmy(placed_to, "placed_to")
if not city:
    raise ToolError("invalid_input", "city must not be empty")
if min_delay_days is None or min_delay_days < 1:
    raise ToolError("invalid_input", "min_delay_days must be at least 1")
customers = {c["id"] for c in iter_cursor("/customers", {"city": city})}
lo = datetime.strptime(placed_from, "%d-%m-%Y").date().isoformat()
hi = datetime.strptime(placed_to, "%d-%m-%Y").date().isoformat()
params = {"status": "DELIVERED", "min_delivery_delay_days": min_delay_days}
found = [o["id"] for o in iter_cursor("/orders", params)
         if o["customer_id"] in customers and lo <= o["placed_at"][:10] <= hi]
return {"order_ids": sorted(found)}
'''

# A pure shipping_city filter returns 8 orders on seed 42 (7 right, 1 wrong), the same count as the reference, so no
# count-based reference case catches it. This variant keeps the shipping_city filter on top of the customer-set
# check, which drops one real order (7, not 8): the same confusion between the two cities, and detectable.
_LATE_SHIPPING_CITY = '''
require_dmy(placed_from, "placed_from")
require_dmy(placed_to, "placed_to")
if not city:
    raise ToolError("invalid_input", "city must not be empty")
if min_delay_days is None or min_delay_days < 1:
    raise ToolError("invalid_input", "min_delay_days must be at least 1")
customers = {c["id"] for c in iter_cursor("/customers", {"city": city})}
params = {"status": "DELIVERED", "placed_from": placed_from, "placed_to": placed_to,
          "min_delivery_delay_days": min_delay_days, "shipping_city": city}
found = [o["id"] for o in iter_cursor("/orders", params) if o["customer_id"] in customers]
return {"order_ids": sorted(found)}
'''

_COMPENSATE_NO_SKIP = '''
if not city:
    raise ToolError("invalid_input", "city must not be empty")
if min_delay_days is None or min_delay_days < 1:
    raise ToolError("invalid_input", "min_delay_days must be at least 1")
customers = {c["id"] for c in iter_cursor("/customers", {"city": city})}
if not customers:
    return {"refunded": 0, "skipped": 0}
rk = reason_key()
orders = [o for o in iter_cursor("/orders", {"status": "DELIVERED", "min_delivery_delay_days": min_delay_days})
          if o["customer_id"] in customers]
refunded = 0
for o in orders:
    api_write("POST", "/refunds", {
        "order_id": o["id"], "amount": o["total"] // 1000 * 100, rk: "DELIVERY_DELAY",
        "destination": "WALLET" if o["payment_method"] == "COD" else original_destination(),
        "note": "Late delivery compensation"})
    refunded += 1
return {"refunded": refunded, "skipped": 0}
'''

_COUNT = {
    "no_pagination": ("request_logic", ("pagination", "cursor", "has_more", "page")),
    "ignores_state_filter": ("tool_body", ("state", "filter")),
    "returns_a_list": ("tool_body", ("dict", "list", "return", "output")),
}

DEBUG_CASES: list[DebugCase] = [
    *(DebugCase(tool="count_customers", name=name, slots=dict(BROKEN[name][0]), fix_slots=frozenset({slot}),
                cause_keywords=words) for name, (slot, words) in _COUNT.items()),
    DebugCase(tool="late_delivered_orders", name="compares_in_utc", slots={"tool_body": _LATE_UTC},
              fix_slots=frozenset({"tool_body"}),
              cause_keywords=("utc", "ist", "time zone", "timezone", "placed_from", "placed_to", "date")),
    DebugCase(tool="late_delivered_orders", name="uses_shipping_city", slots={"tool_body": _LATE_SHIPPING_CITY},
              fix_slots=frozenset({"tool_body"}),
              cause_keywords=("shipping_city", "shipping city", "registered", "customers", "customer city")),
    DebugCase(tool="compensate_late_orders", name="no_skip_of_compensated", slots={"tool_body": _COMPENSATE_NO_SKIP},
              fix_slots=frozenset({"tool_body"}),
              cause_keywords=("already", "skip", "duplicate", "DELIVERY_DELAY", "existing", "compensated")),
]

REFERENCE_BY_TOOL = {r.spec.tool_name: r for r in REFERENCE.values()}
assert set(NOTES) <= set(REFERENCE_BY_TOOL)
assert {LATE_ORDERS.spec.tool_name, COMPENSATE.spec.tool_name} <= set(REFERENCE_BY_TOOL)
