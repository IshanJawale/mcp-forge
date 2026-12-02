# Idempotency

Networks fail. A create request can reach ShopSim, be applied, and then lose its response. Retrying
blindly would then create a **duplicate** refund, transfer or ticket. Idempotency keys prevent this.

## Using Idempotency-Key

Send a unique key (a UUID v4 is recommended) on every create request:

```http
POST /v1/refunds
Authorization: Bearer at_...
Idempotency-Key: 6c1e3a1e-7f0b-4d0c-9a9e-0b2e1f4d8c55
Content-Type: application/json

{"order_id": "ord_100231", "amount": 24900, "reason": "DELIVERY_DELAY"}
```

If you send the **same key with the same body** again, ShopSim does not run the operation again. It
returns the original response with this header:

```
Idempotent-Replayed: true
```

Sending the same key with a **different** body or endpoint returns `422 idempotency_key_reused`.
Use a new key for every distinct operation, and the same key for retries of that operation.

## Endpoints that accept Idempotency-Key

| Endpoint | |
|---|---|
| `POST /refunds` | Strongly recommended: may return `503 upstream_timeout` |
| `POST /inventory/transfers` | Strongly recommended: may return `503 upstream_timeout` |
| `POST /tickets` | Recommended |
| `POST /customers/{id}/wallet/credits` | Recommended |
| `POST /coupons` | Recommended |

Keys are stored for the lifetime of the environment.

## 503 upstream_timeout

Refunds and inventory transfers are confirmed by downstream services (the payments ledger and
the warehouse system). Sometimes the confirmation times out after the operation was **already
applied**:

```json
{"error": {"code": "upstream_timeout",
  "message": "The payment/ledger service did not acknowledge in time. The operation may or may not have been applied.",
  "hint": "Retry with the same Idempotency-Key to get the original result safely."}}
```

**Correct handling:** retry the identical request with the **same** `Idempotency-Key`. If the
operation was applied, you get the original `201` response, marked `Idempotent-Replayed: true`.
If it wasn't applied, it runs now.

**Incorrect handling:** retrying without a key, or with a new key. If the first attempt was
applied, you create a duplicate. A duplicate refund pays the customer twice.

## Other retryable responses

`401 token_expired` and `429 rate_limited` are rejected **before** execution, so the request was not
applied. Retrying with the same key is still the simplest correct approach.
