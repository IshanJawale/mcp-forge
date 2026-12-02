# Wallet

Every customer has a ShopSim wallet. Customers can top it up and pay with it (`payment_method:
WALLET`), and it receives refunds for cash-on-delivery orders (see
[Refund policy](guides/refund-policy.md)).

## Get the balance

`GET /customers/{customer_id}/wallet`

```json
{"customer_id": "cus_00042", "balance": 45900, "currency": "INR", "unit": "paise"}
```

## Wallet transactions

`GET /customers/{customer_id}/wallet/transactions` uses cursor pagination.

| Parameter | Description |
|---|---|
| `kind` | `TOPUP`, `PURCHASE`, `REFUND`, `PROMO`, `GOODWILL` |
| `limit`, `cursor` | Pagination |

| Field | Type | Description |
|---|---|---|
| `id` | string | `wtx_...` |
| `customer_id` | string | |
| `amount` | integer | Paise. Positive = credit, negative = debit |
| `kind` | enum | See above |
| `reference_id` | string or null | Related order (`PURCHASE`) or refund (`REFUND`) |
| `note` | string or null | |
| `created_at` | timestamp | |

The balance always equals the sum of all transaction amounts.

## Credit a wallet

`POST /customers/{customer_id}/wallet/credits` creates a manual credit. Accepts `Idempotency-Key`.

| Field | Required | Description |
|---|---|---|
| `amount` | yes | Paise, 1 – 1,000,000 |
| `kind` | yes | `GOODWILL` or `PROMO` |
| `note` | no | Up to 200 characters |

Returns `201` with the wallet transaction.

> To compensate a customer **for a specific order**, use `POST /refunds` with `destination:
> WALLET`, not a manual credit. Manual credits are not linked to the order, so they don't count
> as compensation for that order.
