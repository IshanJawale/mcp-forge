# Orders

An order is one checkout by a customer. Each order ships from one warehouse through one courier,
and has exactly one payment.

## The order object

| Field | Type | Description |
|---|---|---|
| `id` | string | `ord_...` |
| `customer_id` | string | Customer who placed the order |
| `status` | enum | `PLACED`, `CONFIRMED`, `PACKED`, `SHIPPED`, `DELIVERED`, `CANCELLED`, `RETURNED`. See [Order lifecycle](guides/order-lifecycle.md) |
| `placed_at` | timestamp | When the order was placed (UTC) |
| `payment_method` | enum | `UPI`, `CARD`, `COD` (cash on delivery), `WALLET` |
| `subtotal` | integer | Sum of line totals, paise |
| `discount` | integer | Coupon discount, paise |
| `shipping_fee` | integer | Paise |
| `total` | integer | `subtotal − discount + shipping_fee`: the amount the customer pays |
| `coupon_code` | string or null | |
| `shipping_city` | string | City this order was **shipped to**. May differ from the customer's registered city (for example, gifts) |
| `shipping_state` | string | State code |
| `shipping_pincode` | string | |
| `warehouse_id` | string | Fulfilling warehouse ID |
| `courier` | string | Courier partner: `SwiftShip`, `Kavach Logistics`, `MetroDash` or `Pigeon Express` |
| `promised_date` | date | Delivery date promised at checkout (IST, `YYYY-MM-DD`) |
| `shipped_at` | timestamp or null | |
| `delivered_at` | timestamp or null | Delivery time (UTC) |
| `delay_days` | integer or null | Days delivered after `promised_date`; see below |
| `cancelled_at` | timestamp or null | |
| `cancel_reason` | enum or null | See [Cancel an order](#cancel-an-order) |

### Delivery delay

`delay_days` is the number of IST calendar days between `promised_date` and the IST date of
`delivered_at`, with a minimum of 0. An order delivered on or before its promised date has
`delay_days: 0`. It is `null` for orders that haven't been delivered.

Example: promised `2026-03-10`, delivered `2026-03-15T20:00:00Z` (16 Mar 01:30 IST) → `delay_days: 6`.

### Order detail

`GET /orders/{order_id}` also returns:

| Field | Description |
|---|---|
| `items[]` | Line items: `id`, `product_id`, `sku`, `name`, `quantity`, `unit_price`, `line_total`, `status` (`ACTIVE`, `CANCELLED`, `RETURNED`) |
| `payment` | `id`, `method`, `amount`, `refunded_amount`, `status` |
| `shipment` | `id`, `courier`, `tracking_no`, `status`, or `null` if not shipped |

## List orders

`GET /orders` uses cursor pagination.

| Parameter | Description |
|---|---|
| `status` | Order status (case-sensitive) |
| `customer_id` | Orders of one customer |
| `shipping_city` | Exact shipping city |
| `payment_method` | `UPI`, `CARD`, `COD`, `WALLET` |
| `warehouse_id` | Fulfilling warehouse ID |
| `courier` | Exact courier name |
| `product_id` | Orders containing this product |
| `placed_from`, `placed_to` | Placement date range, `DD-MM-YYYY`, inclusive IST days |
| `delivered_from`, `delivered_to` | Delivery date range, `DD-MM-YYYY`, inclusive IST days |
| `min_delay_days` | Only delivered orders with delay of at least this many days |
| `limit`, `cursor` | Pagination |

Filters combine with AND.

```http
GET /v1/orders?status=DELIVERED&placed_from=01-03-2026&placed_to=31-03-2026&min_delay_days=3
```

> `shipping_city` filters on where the order was delivered, **not** on where the customer is
> registered. To find orders of customers registered in a city, list the customers
> (`GET /customers?city=...`), then query orders by `customer_id`.

## Retrieve an order

`GET /orders/{order_id}` returns the order detail described above.

## Cancel an order

`POST /orders/{order_id}/cancel`

| Field | Required | Description |
|---|---|---|
| `reason` | yes | `CUSTOMER_REQUEST`, `OUT_OF_STOCK`, `PRODUCT_RECALL`, `FRAUD_SUSPECTED`, `PAYMENT_FAILED`, `OTHER` |
| `note` | no | Up to 300 characters |

Only orders in `PLACED`, `CONFIRMED` or `PACKED` can be cancelled. Others return `409
invalid_state_transition`. Cancelling:

1. sets `status: CANCELLED`, `cancelled_at` and `cancel_reason`;
2. releases the reserved stock at the fulfilling warehouse;
3. voids a pending payment (COD), or **automatically refunds** a captured prepaid payment in full
   with refund reason `CANCELLATION`.

Returns `200` with the updated order detail. Cancelling an already-cancelled order returns `409`.

Shipped and delivered orders can't be cancelled. Use [returns](returns.md) or open a
[support ticket](tickets.md).
