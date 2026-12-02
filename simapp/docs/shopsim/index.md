# ShopSim Developer Documentation

ShopSim is an online marketplace that operates in India. Customers buy from independent sellers, and
ShopSim fulfils orders from its own warehouses. The **ShopSim Partner API** is a JSON REST API for
reading and operating marketplace data: customers, orders, payments, refunds, returns, inventory,
support tickets and more.

Base URL: `http://simapp-live:8000/v1`. The sandbox and staging environments use the same paths on
their own hosts.

## Start here

| Page | What you will learn |
|---|---|
| [Getting started](getting-started.md) | Your first authenticated request in 3 steps |
| [Authentication](authentication.md) | Access tokens, refresh tokens, token lifetime |
| [Conventions](conventions.md) | IDs, money (paise), dates, time zones, enums, state codes |
| [Pagination](pagination.md) | Cursor pagination and the legacy page-based pagination |
| [Errors](errors.md) | Error envelope and every error code |
| [Rate limits](rate-limits.md) | Write limits and `Retry-After` |
| [Idempotency](idempotency.md) | Safely retrying creates with `Idempotency-Key` |
| [Versioning](versioning.md) | How API versions are released and retired |

## Resources

| Resource | Endpoints |
|---|---|
| [Customers](customers.md) | `/customers` |
| [Wallet](wallet.md) | `/customers/{id}/wallet`, wallet transactions and credits |
| [Sellers](sellers.md) | `/sellers` |
| [Products](products.md) | `/products` |
| [Reviews](reviews.md) | `/reviews`, `/products/{id}/reviews` |
| [Warehouses](warehouses.md) | `/warehouses` |
| [Inventory](inventory.md) | `/inventory`, `/inventory/transfers` |
| [Orders](orders.md) | `/orders`, cancellation |
| [Shipments](shipments.md) | `/shipments` |
| [Payments](payments.md) | `/payments` |
| [Refunds](refunds.md) | `/refunds` |
| [Returns](returns.md) | `/returns`, approve and reject |
| [Support tickets](tickets.md) | `/tickets`, notes, batch updates |
| [Coupons](coupons.md) | `/coupons` |
| [Reports](reports.md) | `/reports/sales` |

## Guides

- [Order lifecycle](guides/order-lifecycle.md): statuses, allowed transitions, what each action does
- [Refund policy](guides/refund-policy.md): delay compensation, COD refunds, return refunds
- [Support operations](guides/support-operations.md): priorities, teams, escalations, legal hold
- [Inventory operations](guides/inventory-operations.md): available stock, transfers, warehouses
- [Building a robust client](guides/robust-client.md): checklist for production integrations
- [FAQ](faq.md)

## Release information

- [Changelog](changelog.md)
- [Migrating to v2](migration-v2.md)
