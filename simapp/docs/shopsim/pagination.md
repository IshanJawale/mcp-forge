# Pagination

ShopSim has two pagination styles. Which one an endpoint uses is given on each resource page.

## Cursor pagination (most endpoints)

Used by customers, orders, shipments, payments, refunds, returns, tickets, inventory, inventory
transfers and wallet transactions.

| Query parameter | Description |
|---|---|
| `limit` | Page size. Default **20**, maximum **50**. Larger values are reduced to 50. |
| `cursor` | The `next_cursor` from the previous page. Leave it out for the first page. |

Response:

```json
{
  "data": [ ... ],
  "has_more": true,
  "next_cursor": "WyJvcmRfMTAwMjUxIl0"
}
```

To read every result, keep requesting with the same filters plus `cursor=<next_cursor>` until
`has_more` is `false`. Cursors are opaque: don't decode them or build your own. A cursor is
valid only with the filters it was created with.

```python
params = {"status": "DELIVERED", "limit": 50}
while True:
    page = get("/orders", params)
    handle(page["data"])
    if not page["has_more"]:
        break
    params["cursor"] = page["next_cursor"]
```

> A full page with `has_more: true` means more results exist. Never assume the first page holds everything.

## Page-based pagination (catalogue endpoints)

Used by **sellers, products, reviews and coupons**. These are older endpoints and keep their
original format.

| Query parameter | Description |
|---|---|
| `page` | 1-based page number. Default 1. |
| `per_page` | Page size. Default 20, maximum 50. |

Response:

```json
{
  "items": [ ... ],
  "page": 2,
  "per_page": 50,
  "total_items": 431,
  "total_pages": 9
}
```

Request pages `1 … total_pages`. A page past the end returns an empty `items` array.

Note the different envelope: catalogue endpoints return `items`, not `data`.

## Unpaginated endpoints

`GET /warehouses` returns every warehouse in `{"data": [...]}` with no paging fields.
