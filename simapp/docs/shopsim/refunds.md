# Refunds

A refund returns money to the customer for an order, either to the original payment method or
to the customer's ShopSim wallet. Read the [Refund policy](guides/refund-policy.md) before you
automate refunds.

## The refund object

| Field | Type | Description |
|---|---|---|
| `id` | string | `ref_...` |
| `order_id` | string | |
| `payment_id` | string | |
| `amount` | integer | Paise |
| `reason` | enum | `DELIVERY_DELAY`, `DAMAGED_ITEM`, `RETURN`, `CANCELLATION`, `GOODWILL`, `PRICE_ADJUSTMENT` |
| `destination` | enum | `ORIGINAL` (original payment method) or `WALLET` |
| `status` | enum | `PROCESSED` |
| `note` | string or null | |
| `created_at` | timestamp | |

## List refunds

`GET /refunds` uses cursor pagination.

| Parameter | Description |
|---|---|
| `order_id` | Refunds of one order |
| `reason` | Refund reason |
| `destination` | `ORIGINAL` or `WALLET` |
| `status` | |
| `limit`, `cursor` | Pagination |

Before you compensate an order, check whether it was already compensated:

```http
GET /v1/refunds?order_id=ord_100231&reason=DELIVERY_DELAY
```

## Retrieve a refund

`GET /refunds/{refund_id}`

## Create a refund

`POST /refunds`. **Send an `Idempotency-Key`**: this endpoint can return `503 upstream_timeout`
after the refund has been applied (see [Idempotency](idempotency.md)).

| Field | Required | Description |
|---|---|---|
| `order_id` | yes | |
| `amount` | yes | Integer paise, ≥ 1, at most the refundable amount |
| `reason` | yes | Refund reason enum |
| `destination` | no | `ORIGINAL` (default) or `WALLET` |
| `note` | no | Up to 300 characters |

Response `201` is the refund object.

### Validation rules

| Rule | Error |
|---|---|
| Order must be `DELIVERED`, `RETURNED` or `CANCELLED` | `409 order_not_refundable` |
| Payment must be `CAPTURED` | `409 payment_not_captured` |
| `DELIVERY_DELAY` only for `DELIVERED` orders delivered after the promised date | `422 delay_not_eligible` |
| `RETURN` needs an `APPROVED` return on the order | `422 no_approved_return` |
| `CANCELLATION` only for cancelled orders | `422 invalid_reason` |
| COD orders must use `destination: WALLET` | `422 cod_refund_requires_wallet` |
| `amount` ≤ `payment.amount − payment.refunded_amount` | `409 refund_exceeds_captured` |

The API does **not** stop you from issuing two refunds with the same reason on one order. Your
integration must check existing refunds and use idempotency keys.

### Effects

- `payment.refunded_amount` increases by `amount`.
- With `destination: WALLET`, or for orders paid by wallet, the customer's wallet is credited and
  a `REFUND` wallet transaction is recorded.

```http
POST /v1/refunds
Idempotency-Key: 2b7d1c9e-...
{"order_id": "ord_100231", "amount": 24900, "reason": "DELIVERY_DELAY", "note": "Late delivery"}
```
