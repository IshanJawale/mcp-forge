# Rate limits

To protect the payments ledger, ShopSim limits **write requests** (`POST`, `PATCH`, `PUT`, `DELETE`)
per partner.

| Limit | Value |
|---|---|
| Write requests | **5 per rolling 2-second window** |
| Read requests (`GET`) | Not rate limited (but they do count towards token lifetime) |

Above the limit you receive:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 1

{"error": {"code": "rate_limited", "message": "Too many write requests.",
  "hint": "Wait for the number of seconds in the Retry-After header, then retry.",
  "details": {"retry_after_ms": 640}, "request_id": "req_0002210"}}
```

- A rate-limited request is **not executed**, so you can safely send it again after waiting.
- `Retry-After` is in whole seconds, rounded up. `details.retry_after_ms` is more precise.
- Bulk jobs (for example, refunding 40 orders) should pace their writes or handle `429` by waiting
  and retrying. Don't retry in a tight loop.

Batch endpoints such as `POST /tickets/batch-update` count as **one** write request.
