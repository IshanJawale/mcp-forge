# Pagination

Only the batch list is paginated. The plant records every batch it has created, so the list is long: it never fits in one page. All other list endpoints return their complete contents in `data`.

## Cursor pagination

`GET /v1/factory/batches`

| Query parameter | Description |
|---|---|
| `limit` | Page size. Default **20**, maximum **50**. Larger values are reduced to 50. |
| `cursor` | The `next_cursor` from the previous page. Leave it out for the first page. |

Response:

```json
{
  "data": [{"id": "B-101", "status": "completed", "...": "..."}],
  "has_more": true,
  "next_cursor": "eyJhZnRlciI6IDEyMH0"
}
```

`next_cursor` is `null` on the last page. To read every result, keep requesting with the same filters plus `cursor=<next_cursor>` until `has_more` is `false`.

```http
GET /v1/factory/batches?status=blocked&limit=50
GET /v1/factory/batches?status=blocked&limit=50&cursor=eyJhZnRlciI6IDEyMH0
```

## Rules

- Batches are ordered by creation: oldest first (`B-101` before `B-102`).
- Cursors are opaque: do not decode or build your own. A cursor that was not returned by this API gives `400 invalid_cursor`.
- Use the same filters on every page of one listing.
- A cursor stays valid while the plant moves on: batches created after your first request appear at the end, so a full read always finishes.
- Filters apply before pagination, so `has_more` refers to the filtered list.

```python
params = {"status": "blocked", "limit": 50}
items = []
while True:
    page = get("/v1/factory/batches", params)
    items += page["data"]
    if not page["has_more"]:
        break
    params["cursor"] = page["next_cursor"]
```
