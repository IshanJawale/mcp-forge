# Products

> Catalogue endpoints use **page-based** pagination (`page`, `per_page`, `items`). See
> [Pagination](pagination.md#page-based-pagination-catalogue-endpoints).

## The product object

| Field | Type | Description |
|---|---|---|
| `id` | string | `prd_...` |
| `sku` | string | Seller SKU, unique, e.g. `MOB-ZEN-1042` |
| `name` | string | Display name |
| `category` | enum | `MOBILES`, `ELECTRONICS`, `APPLIANCES`, `HOME_KITCHEN`, `FASHION`, `BEAUTY`, `BOOKS`, `GROCERY`, `TOYS`, `SPORTS` |
| `brand` | string | |
| `seller_id` | string | |
| `price` | integer | Selling price in paise |
| `mrp` | integer | Maximum retail price in paise (`price` ≤ `mrp`) |
| `active` | boolean | Listed for sale |
| `recalled` | boolean | Under a safety recall. Recalled products are always inactive |
| `created_at` | timestamp | |

Some products have similar names and SKUs, for example variants of the same model. Always identify
a product by its exact `sku` or `id`, never by a name search.

## List products

`GET /products`

| Parameter | Description |
|---|---|
| `sku` | Exact SKU |
| `category` | Category enum |
| `seller_id` | |
| `brand` | Exact brand |
| `active` | `true` / `false` |
| `recalled` | `true` / `false` |
| `q` | Case-insensitive substring of the name |
| `page`, `per_page` | Pagination |

```http
GET /v1/products?sku=MOB-ZEN-1042
```

## Retrieve a product

`GET /products/{product_id}`

## Update a product

`PATCH /products/{product_id}`

| Field | Description |
|---|---|
| `price` | Paise, minimum 100 |
| `mrp` | Paise, minimum 100 |
| `active` | boolean |

Rules: `price` must not exceed `mrp` (`422 price_exceeds_mrp`), and a recalled product cannot be
re-activated (`409 product_recalled`).

## Finding orders for a product

Use `GET /orders?product_id=prd_...`. It returns every order that contains the product, in any
status.

## Reviews

See [Reviews](reviews.md).
