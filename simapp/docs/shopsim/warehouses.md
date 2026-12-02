# Warehouses

ShopSim runs six fulfilment centres. Each order ships from one warehouse (`order.warehouse_id`).

## The warehouse object

| Field | Type | Description |
|---|---|---|
| `id` | string | Opaque ID, e.g. `wh_7c1d`. **Use this in API calls** |
| `code` | string | Human-readable code, e.g. `WH-BOM` |
| `name` | string | e.g. `Bhiwandi Fulfilment Centre` |
| `city`, `state` | string | Location |
| `capacity` | integer | Storage capacity in units |

## Fulfilment network

| Code | Location | Serves |
|---|---|---|
| `WH-BOM` | Bhiwandi (Mumbai region), MH | Mumbai, Gujarat |
| `WH-PNQ` | Chakan (Pune region), MH | Pune, Nagpur |
| `WH-BLR` | Hoskote (Bengaluru region), KA | Karnataka, Tamil Nadu, Kerala |
| `WH-DEL` | Manesar (Delhi NCR), HR | Delhi, Uttar Pradesh, Rajasthan, Chandigarh |
| `WH-HYD` | Shamshabad (Hyderabad), TG | Telangana |
| `WH-CCU` | Dankuni (Kolkata region), WB | West Bengal |

IDs are assigned per environment and are **not** derived from the code. Look them up and don't
hard-code them.

## List warehouses

`GET /warehouses` returns all warehouses, unpaginated: `{"data": [...]}`.

## Retrieve a warehouse

`GET /warehouses/{warehouse_id}`. Passing a code such as `WH-BOM` here returns `404
warehouse_not_found`.
