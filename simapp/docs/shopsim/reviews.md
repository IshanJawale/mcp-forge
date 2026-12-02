# Reviews

Product reviews left by customers. Reviews use **page-based** pagination.

## The review object

| Field | Type | Description |
|---|---|---|
| `id` | string | `rev_...` |
| `product_id` | string | |
| `customer_id` | string | |
| `rating` | integer | 1–5 |
| `title` | string | |
| `body` | string | |
| `verified_purchase` | boolean | Reviewer bought the product on ShopSim |
| `created_at` | timestamp | |

## List reviews

`GET /reviews`

| Parameter | Description |
|---|---|
| `product_id`, `customer_id` | Exact-match filters |
| `min_rating` | Only reviews with `rating >= min_rating` |
| `verified` | `true` / `false` |
| `page`, `per_page` | Pagination |

## Reviews for one product

`GET /products/{product_id}/reviews` accepts `min_rating`, `verified`, `page` and `per_page`.
