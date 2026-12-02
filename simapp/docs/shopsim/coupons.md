# Coupons

Discount codes customers can apply at checkout. Coupons use **page-based** pagination.

## The coupon object

| Field | Type | Description |
|---|---|---|
| `code` | string | The coupon code and its identifier, e.g. `WELCOME100` |
| `kind` | enum | `PERCENT` or `FLAT` |
| `value` | integer | Percent (1–90) for `PERCENT`; paise for `FLAT` |
| `min_order` | integer | Minimum subtotal in paise |
| `max_discount` | integer or null | Cap for `PERCENT` coupons, paise |
| `valid_from`, `valid_to` | date | IST dates, `YYYY-MM-DD` |
| `usage_limit` | integer or null | Total redemptions allowed |
| `used_count` | integer | |
| `active` | boolean | |

## Endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/coupons` | Filter `active`; `page`, `per_page` |
| GET | `/coupons/{code}` | |
| POST | `/coupons` | Create. Accepts `Idempotency-Key` |
| PATCH | `/coupons/{code}` | Update `active`, `usage_limit`, `valid_to` |

### Create fields

| Field | Required | Description |
|---|---|---|
| `code` | yes | 4–20 characters, `A-Z` and `0-9` |
| `kind` | yes | `PERCENT` or `FLAT` |
| `value` | yes | See above |
| `min_order` | no | Paise, default 0 |
| `max_discount` | no | Paise |
| `valid_from`, `valid_to` | yes | `DD-MM-YYYY` |
| `usage_limit` | no | |

Duplicate codes return `409 coupon_exists`.
