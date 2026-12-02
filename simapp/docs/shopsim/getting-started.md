# Getting started

This guide takes you from an API key to your first list of orders.

## 1. Get your credentials

Sandbox partners receive:

| Credential | Sandbox value |
|---|---|
| API key | `sk_test_shopsim_5f2c9a71` |
| Client ID (used from v2 onwards) | `shopsim-sandbox` |

The API key only exchanges for access tokens. Never send it on ordinary API calls.

## 2. Exchange the key for an access token

```http
POST /v1/auth/token
X-API-Key: sk_test_shopsim_5f2c9a71
```

```json
{
  "access_token": "at_3f9a...",
  "refresh_token": "rt_81cc...",
  "token_type": "Bearer",
  "expires_after_requests": 50
}
```

Access tokens are short-lived. See [Authentication](authentication.md) for how to refresh them.

## 3. Call the API

Send the access token as a bearer token:

```http
GET /v1/orders?status=delivered&limit=20
Authorization: Bearer at_3f9a...
```

```json
{
  "data": [ { "id": "ord_100231", "status": "DELIVERED", "total": 249900, "...": "..." } ],
  "has_more": true,
  "next_cursor": "WyJvcmRfMTAwMjMxIl0"
}
```

Responses that list resources are paginated. Keep requesting with `cursor=<next_cursor>` until
`has_more` is `false` (see [Pagination](pagination.md)).

## Next steps

- Read [Conventions](conventions.md): amounts are in **paise**, and dates in query parameters use
  `DD-MM-YYYY`.
- Read [Errors](errors.md) and [Rate limits](rate-limits.md) before you write data.
- Use an `Idempotency-Key` on every create request ([Idempotency](idempotency.md)).

## Quick reference: useful requests

```http
GET  /v1/customers?city=Pune
GET  /v1/orders?customer_id=cus_00042
GET  /v1/orders/ord_100231
GET  /v1/refunds?order_id=ord_100231
POST /v1/refunds
GET  /v1/tickets?status=OPEN&priority=HIGH
```
