# Shipments

A shipment is created when an order leaves the warehouse.

## The shipment object

| Field | Type | Description |
|---|---|---|
| `id` | string | `shp_...` |
| `order_id` | string | |
| `courier` | string | Courier partner |
| `tracking_no` | string | Courier tracking number |
| `status` | enum | `IN_TRANSIT`, `DELIVERED` |
| `shipped_at` | timestamp | |
| `delivered_at` | timestamp or null | |
| `events` | array | Tracking events: `{"at", "status", "location"}` with status `PICKED_UP`, `IN_TRANSIT`, `OUT_FOR_DELIVERY`, `DELIVERED` |

## List shipments

`GET /shipments` uses cursor pagination. Filters: `order_id`, `courier`, `status`.

## Retrieve a shipment

`GET /shipments/{shipment_id}`

For delivery-performance analysis, the order fields (`promised_date`, `delivered_at` and the delay
field) are usually easier to use than shipment events.
