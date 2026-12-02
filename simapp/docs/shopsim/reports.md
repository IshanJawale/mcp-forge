# Reports

## Sales report

`GET /reports/sales` gives delivered-order sales grouped by a dimension.

| Parameter | Required | Description |
|---|---|---|
| `from` | yes | Start date, `DD-MM-YYYY` (IST, inclusive) |
| `to` | yes | End date, `DD-MM-YYYY` (IST, inclusive) |
| `group_by` | no | `city` (default), `category`, `payment_method`, `courier` |

```http
GET /v1/reports/sales?from=01-03-2026&to=31-03-2026&group_by=courier
```

```json
{
  "from": "01-03-2026", "to": "31-03-2026", "group_by": "courier",
  "rows": [{"key": "SwiftShip", "orders": 140, "revenue": 86057800}, "..."],
  "note": "DELIVERED orders only, grouped by IST placement date. Revenue in paise. City = shipping city."
}
```

Notes:

- Only orders whose **current** status is `DELIVERED` are counted, and the date range applies to
  the **placement** date. Returned and cancelled orders are excluded.
- `city` groups by **shipping** city, not by the customer's registered city.
- `category` revenue is the sum of line totals before discounts.
- The report has no delivery-performance metrics. For those, use `GET /orders` with the delivery
  filters.
