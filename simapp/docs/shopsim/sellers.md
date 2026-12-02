# Sellers

Sellers are independent merchants who list products on ShopSim.

> Catalogue endpoints use **page-based** pagination (`page`, `per_page`, `items`). See
> [Pagination](pagination.md#page-based-pagination-catalogue-endpoints).

## The seller object

| Field | Type | Description |
|---|---|---|
| `id` | string | `sel_...` |
| `name` | string | Business name |
| `city` | string | |
| `state` | string | State code |
| `status` | enum | `ACTIVE`, `SUSPENDED` |
| `joined_at` | timestamp | |

## List sellers

`GET /sellers`

| Parameter | Description |
|---|---|
| `city`, `state`, `status` | Exact-match filters |
| `page`, `per_page` | Page-based pagination |

## Retrieve a seller

`GET /sellers/{seller_id}`

To list a seller's products, use `GET /products?seller_id=sel_...`.
