# Payments

Each order has exactly one payment.

## The payment object

| Field | Type | Description |
|---|---|---|
| `id` | string | `pay_...` |
| `order_id` | string | |
| `method` | enum | `UPI`, `CARD`, `COD`, `WALLET` |
| `amount` | integer | Amount charged, paise (equals the order `total`) |
| `refunded_amount` | integer | Total refunded so far, paise |
| `status` | enum | `PENDING`, `CAPTURED`, `VOIDED` |
| `captured_at` | timestamp or null | |
| `gateway_ref` | string | Payment gateway reference |

## Payment status

- Prepaid methods (`UPI`, `CARD`, `WALLET`) are `CAPTURED` at checkout.
- **Cash on delivery (`COD`)** stays `PENDING` until the order is delivered, then becomes
  `CAPTURED`. Cancelling a COD order before delivery voids the payment (`VOIDED`).

The amount still refundable on an order is `amount − refunded_amount`.

## List payments

`GET /payments` uses cursor pagination. Filters: `order_id`, `method`, `status`.

## Retrieve a payment

`GET /payments/{payment_id}`
