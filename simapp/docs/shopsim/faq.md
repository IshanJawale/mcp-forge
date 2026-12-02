# FAQ

**My filter returns an empty list, but I know matching data exists.**
Enum values are case-sensitive: `status=DELIVERED`, not `delivered`. Exact-match filters
(`city`, `courier`, `brand`) also need exact spelling and case: `Bengaluru`, `Pigeon Express`.

**I get `400 unknown_parameter` for a parameter that is in the docs.**
Read the error `hint`, which lists the parameters the endpoint accepts right now. Also check the
[changelog](changelog.md) for recent renames.

**Why are amounts so large?**
They are in paise. `129900` is ₹1,299.

**What time zone are dates in?**
Timestamps in responses are UTC. Business dates, date filters and promised dates use the IST
calendar (UTC+05:30). An order placed at `2026-03-31T19:00:00Z` was placed on **1 April** IST.

**Why did my 50th request fail with 401?**
Access tokens expire after a fixed number of requests. Refresh them (see [Authentication](authentication.md)).

**I retried a refund after a 503 and now there are two refunds.**
Retry with the **same** `Idempotency-Key` (see [Idempotency](idempotency.md)). Duplicate refunds
must be reconciled manually by ShopSim finance.

**What is the difference between `city` on a customer and `shipping_city` on an order?**
`city` is where the customer is registered. `shipping_city` is where that particular order was
delivered. They differ for gifts and for customers who travel or move.

**Can I pass a warehouse code like `WH-PNQ`?**
No. Endpoints take warehouse IDs. Map codes to IDs with `GET /warehouses`.

**How do I know if an order was already compensated?**
`GET /refunds?order_id=<id>&reason=DELIVERY_DELAY`.

**Is there an OpenAPI/Swagger specification?**
Not for partners. This documentation is the reference.
