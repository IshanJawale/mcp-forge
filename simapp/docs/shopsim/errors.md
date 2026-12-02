# Errors

ShopSim uses standard HTTP status codes. Every error response has the same envelope:

```json
{
  "error": {
    "code": "invalid_enum_value",
    "message": "'delivered' is not a valid value for 'status'.",
    "hint": "Allowed values (case-sensitive): PLACED, CONFIRMED, ...",
    "details": {"field": "status", "allowed": ["PLACED", "..."]},
    "request_id": "req_0001234"
  }
}
```

- `code` is stable, so match on it rather than on `message`.
- `hint` (optional) explains how to fix the request. Read it.
- `details` (optional) gives structured context, such as `field`, `allowed` or `retry_after_ms`.

## Status codes

| Status | Meaning | Retry? |
|---|---|---|
| 400 | Malformed request: unknown parameter, bad date format, bad JSON | No: fix the request |
| 401 | Missing, invalid or expired token | Refresh the token, then retry |
| 404 | Resource or route not found | No |
| 405 | Method not allowed on this route | No |
| 409 | Request conflicts with the resource's current state | No: re-read the state first |
| 410 | API version retired | No: migrate |
| 422 | Request is well-formed but breaks a business rule or field rule | No: fix the request |
| 423 | Resource is locked (for example, a ticket under legal hold) | No |
| 429 | Rate limited | Yes, after `Retry-After` |
| 503 | Upstream service did not respond in time | Yes, **with the same `Idempotency-Key`** |

## Error code reference

### Request validation
| Code | Status | Description |
|---|---|---|
| `unknown_parameter` | 400 | Query parameter not supported by this endpoint |
| `invalid_parameter` | 400 | Query parameter has the wrong type |
| `invalid_date_format` | 400/422 | Date is not `DD-MM-YYYY` |
| `invalid_date_range` | 400/422 | `from` date is after the `to` date |
| `invalid_cursor` | 400 | Cursor is malformed or from another endpoint |
| `invalid_json` | 400 | Body is not a JSON object |
| `unknown_field` | 400 | Body contains a field this endpoint does not accept |
| `missing_field` | 422 | Required body field missing |
| `invalid_field` | 422 | Field has the wrong type, length or range (amounts must be integer paise) |
| `invalid_enum_value` | 422 | Value not among the allowed enum values |
| `empty_update` | 422 | Update request changes nothing |
| `route_not_found` | 404 | No such endpoint |
| `method_not_allowed` | 405 | HTTP method not supported here |

### Resources and state
| Code | Status | Description |
|---|---|---|
| `<resource>_not_found` | 404 | e.g. `order_not_found`, `warehouse_not_found` |
| `invalid_state_transition` | 409 | e.g. cancelling a shipped order |
| `order_not_refundable` | 409 | Order status doesn't allow refunds |
| `payment_not_captured` | 409 | No captured payment to refund |
| `refund_exceeds_captured` | 409 | Amount exceeds what is still refundable (`details.refundable`) |
| `cod_refund_requires_wallet` | 422 | COD orders must be refunded to the wallet |
| `delay_not_eligible` | 422 | Order was not delivered late |
| `no_approved_return` | 422 | `RETURN` refund without an approved return |
| `return_not_pending` | 409 | Return already approved or rejected |
| `insufficient_stock` | 409 | Not enough available stock at the source warehouse |
| `same_warehouse` | 422 | Transfer source and destination are the same |
| `ticket_locked` | 423 | Ticket is under legal hold |
| `ticket_closed` | 409 | Ticket is CLOSED |
| `order_customer_mismatch` | 422 | Ticket's order belongs to another customer |
| `batch_too_large` | 422 | Too many updates in one batch |
| `coupon_exists` | 409 | Coupon code already exists |

### Platform
| Code | Status | Description |
|---|---|---|
| `rate_limited` | 429 | See [Rate limits](rate-limits.md) |
| `upstream_timeout` | 503 | The operation **may or may not** have been applied. See [Idempotency](idempotency.md) |
| `idempotency_key_reused` | 422 | Same key sent with a different request |
| `api_version_retired` | 410 | See [Versioning](versioning.md) |
| `version_not_available` | 404 | That API version is not live yet |
