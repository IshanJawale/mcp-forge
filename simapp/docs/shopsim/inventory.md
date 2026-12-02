# Inventory

Stock levels per product per warehouse, and transfers of stock between warehouses.

## The inventory record

There is at most one record per (product, warehouse) pair.

| Field | Type | Description |
|---|---|---|
| `product_id` | string | |
| `warehouse_id` | string | Warehouse **ID** (`wh_...`) |
| `on_hand` | integer | Physical units in the warehouse |
| `reserved` | integer | Units held for orders that haven't shipped yet |
| `updated_at` | timestamp | |

**Available stock = `on_hand − reserved`.** Only available units can be sold or transferred. The
API doesn't return an `available` field, so compute it yourself.

## List inventory

`GET /inventory` uses cursor pagination.

| Parameter | Description |
|---|---|
| `warehouse_id` | Warehouse ID (not code) |
| `product_id` | |
| `limit`, `cursor` | Pagination |

```http
GET /v1/inventory?warehouse_id=wh_7c1d&limit=50
GET /v1/inventory?product_id=prd_00311
```

## Inventory transfers

### The transfer object

| Field | Type | Description |
|---|---|---|
| `id` | string | `trf_...` |
| `product_id` | string | |
| `from_warehouse_id` | string | |
| `to_warehouse_id` | string | |
| `quantity` | integer | Units moved |
| `note` | string or null | |
| `created_at` | timestamp | |

### Create a transfer

`POST /inventory/transfers` moves units immediately: it decreases `on_hand` at the source and
increases it at the destination. If the destination has no inventory record, one is created.
**Send an `Idempotency-Key`**: this endpoint can return `503 upstream_timeout` after the transfer
has been applied (see [Idempotency](idempotency.md)).

| Field | Required | Description |
|---|---|---|
| `product_id` | yes | |
| `from_warehouse_id` | yes | Warehouse **ID** |
| `to_warehouse_id` | yes | Warehouse **ID**, different from the source |
| `quantity` | yes | 1 – 1000 |
| `note` | no | Up to 200 characters |

Errors: `404 warehouse_not_found` (often a code was passed instead of an ID), `409
insufficient_stock` (`details.available`), `422 same_warehouse`.

```http
POST /v1/inventory/transfers
Idempotency-Key: 0d6f...
{"product_id": "prd_00311", "from_warehouse_id": "wh_a3b1", "to_warehouse_id": "wh_1c80", "quantity": 25}
```

### List transfers

`GET /inventory/transfers` filters by `product_id` and by `warehouse_id` (matches either side),
with cursor pagination. `GET /inventory/transfers/{transfer_id}` returns one transfer.

See also [Inventory operations](guides/inventory-operations.md).
