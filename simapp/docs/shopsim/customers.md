# Customers

A customer is a registered ShopSim shopper. The customer's **registered address** (`city`, `state`)
is set at sign-up. It can differ from the shipping address of any one order (see
[Orders](orders.md): `shipping_city`).

## The customer object

| Field | Type | Description |
|---|---|---|
| `id` | string | `cus_...` |
| `name` | string | Full name |
| `email` | string | Email address |
| `phone` | string | Mobile number, `+91` format |
| `city` | string | Registered city, e.g. `Pune` |
| `state` | string | Registered state code, e.g. `MH` (see [Conventions](conventions.md#indian-state-codes)) |
| `tier` | enum | Loyalty tier: `STANDARD`, `GOLD`, `PLATINUM` |
| `wallet_balance` | integer | ShopSim wallet balance in paise |
| `marketing_opt_in` | boolean | Marketing consent |
| `created_at` | timestamp | Registration time (UTC) |

## List customers

`GET /customers` uses cursor pagination.

| Parameter | Description |
|---|---|
| `city` | Exact registered city, e.g. `Pune` |
| `state` | Registered state code, e.g. `MH` |
| `tier` | `STANDARD`, `GOLD` or `PLATINUM` |
| `q` | Case-insensitive substring match on name or email |
| `limit`, `cursor` | See [Pagination](pagination.md) |

```http
GET /v1/customers?state=MH&tier=GOLD&limit=50
```

## Retrieve a customer

`GET /customers/{customer_id}`

## List a customer's orders

`GET /customers/{customer_id}/orders` uses cursor pagination.

| Parameter | Description |
|---|---|
| `status` | Order status filter |
| `limit`, `cursor` | Pagination |

Returns order objects in the same shape as `GET /orders`. For other filters (dates, delay), use
`GET /orders?customer_id=...`.

## Wallet

See [Wallet](wallet.md) for `/customers/{id}/wallet`, transactions and credits.
