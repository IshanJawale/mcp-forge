# Migrating to v2

API v2 replaces v1. When v2 goes live in an environment, v1 is retired right away and every `/v1`
request returns `410 api_version_retired`. Prepare your integration ahead of time.

## 1. Base path

Change `/v1/` to `/v2/` everywhere. `GET /` reports the live version.

## 2. Authentication

v1:

```http
POST /v1/auth/token
X-API-Key: sk_test_...
```

v2:

```http
POST /v2/auth/token
Content-Type: application/json

{"client_id": "shopsim-sandbox", "api_key": "sk_test_..."}
```

Sending only the header to v2 returns `400 missing_credentials`. The response shape is unchanged.
Refresh is unchanged apart from the path (`POST /v2/auth/refresh`). v1 tokens don't work on v2.

## 3. Orders: nested delivery fields

v1:

```json
{"id": "ord_100231", "promised_date": "2026-03-10", "delivered_at": "2026-03-15T20:00:00Z", "delivery_delay_days": 6}
```

v2:

```json
{"id": "ord_100231", "delivery": {"promised_date": "2026-03-10", "delivered_at": "2026-03-15T20:00:00Z", "delay_days": 6}}
```

The query filters (`delivered_from`, `delivered_to`, `min_delivery_delay_days`) keep their names.

## 4. Refunds: reason_code

| v1 | v2 |
|---|---|
| `reason` (refund object) | `reason_code` |
| `reason` (`POST /refunds` body) | `reason_code` |
| `GET /refunds?reason=` | `GET /refunds?reason_code=` |

Sending `reason` to v2 returns `400 unknown_field`.

## 5. Everything else

Pagination, error envelope, idempotency, rate limits, money and date conventions are unchanged.

## Migration checklist

- [ ] Version prefix configurable, not hard-coded
- [ ] New token request format
- [ ] Order parsing reads `delivery.*`
- [ ] Refund code uses `reason_code`
- [ ] Re-test your integration against staging before go-live
