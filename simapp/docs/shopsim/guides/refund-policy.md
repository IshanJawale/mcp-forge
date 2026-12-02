# Refund policy

This page sets out ShopSim's customer compensation policy and how to carry it out through the API.

## Where refunds go

| Payment method | Refund destination |
|---|---|
| `UPI`, `CARD` | `ORIGINAL` (back to the card or UPI account) or `WALLET` |
| `WALLET` | Credited back to the wallet |
| `COD` (cash on delivery) | **Must** be `WALLET`. Cash can't be returned to source. Sending `ORIGINAL` (the default) returns `422 cod_refund_requires_wallet` |

## Late-delivery compensation

ShopSim compensates customers when a delivered order arrives well after its promised date.

| Delay (IST days after `promised_date`) | Compensation |
|---|---|
| 1–2 days | None |
| 3–5 days | Optional goodwill: 5% of order total, at the support team's discretion |
| more than 5 days | **10% of the order total, rounded down to the nearest whole rupee** |

- Refund reason: `DELIVERY_DELAY`.
- Base: the order `total` (what the customer paid, after discount and shipping).
- Rounding: down to a whole rupee. ₹2,499.00 → ₹249.90 → **₹249** = `24900` paise. In paise:
  `amount = floor(total / 1000) * 100`.
- **At most one** `DELIVERY_DELAY` compensation per order. Before you issue one, check
  `GET /refunds?order_id=...&reason=DELIVERY_DELAY`. Orders compensated in an earlier run must be
  skipped.
- Only `DELIVERED` orders qualify. Returned or cancelled orders are handled through their own
  refunds.

## Return refunds

- Approve the return first (`POST /returns/{id}/approve`), then refund.
- Amount: the returned item's `line_total` (from `GET /orders/{id}`, `items[]`).
- Reason: `RETURN`. COD orders go to `WALLET`.

## Damaged items without a return

If a customer keeps a lightly damaged item, a partial refund with reason `DAMAGED_ITEM` may be
issued. Amounts are set by the support policy.

## Goodwill

Small `GOODWILL` refunds (or wallet credits of kind `GOODWILL`) may be issued at the support
team's discretion.

## Safety checklist for bulk refund jobs

1. Read **every** page of candidates (see [Pagination](../pagination.md)).
2. Use the customer's **registered** city when a policy targets customers "in" a city.
3. Skip orders that already have a refund with the same reason.
4. Compute amounts in integer paise.
5. Route COD refunds to `WALLET`.
6. Send an `Idempotency-Key` on every refund, and retry `503` with the **same** key.
7. Handle `429` by waiting `Retry-After`.
