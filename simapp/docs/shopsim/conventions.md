# Conventions

## Requests and responses

- All bodies are JSON (`Content-Type: application/json`).
- Field names are `snake_case`.
- **Unknown query parameters and unknown body fields are rejected** with `400 unknown_parameter`
  or `400 unknown_field`. The error `hint` lists the names that are accepted.
- Each response has an `X-Request-Id` header. Quote it when you contact partner support.

## IDs

IDs are opaque strings with a type prefix. Don't parse them or build them yourself.

| Resource | Example |
|---|---|
| Customer | `cus_00042` |
| Seller | `sel_017` |
| Product | `prd_00311` |
| Warehouse | `wh_1a2b` (opaque, see note) |
| Order | `ord_100231` |
| Order item | `itm_0001234` |
| Shipment | `shp_000120` |
| Payment | `pay_000231` |
| Refund | `ref_000045` |
| Return | `ret_000012` |
| Ticket | `tkt_000310` |
| Inventory transfer | `trf_000003` |

> Warehouses also have a human-readable **code** such as `WH-BOM`. Codes are for display only.
> Endpoints that take a warehouse expect the warehouse **ID** (`wh_...`). Use `GET /warehouses` to
> map codes to IDs.

## Money

**Every amount is an integer number of paise** (1 rupee = 100 paise). ₹1,299.00 is `129900`.
Requests that send decimals (`1299.0`) or strings (`"1299"`) are rejected with `422 invalid_field`.
All prices are in INR.

## Timestamps and dates

| Kind | Format | Example | Time zone |
|---|---|---|---|
| Timestamps in responses (`placed_at`, `delivered_at`, `created_at`, ...) | ISO-8601 | `2026-03-14T18:45:00Z` | **UTC** |
| Calendar dates in responses (`promised_date`, `valid_from`) | `YYYY-MM-DD` | `2026-03-16` | IST calendar date |
| Dates you send (query filters and body fields) | `DD-MM-YYYY` | `14-03-2026` | IST calendar date |

ShopSim's business day is the **Indian Standard Time (IST, UTC+05:30)** calendar day. For example, an
order placed at `2026-02-28T20:00:00Z` was placed on **1 March 2026** in IST.

Date-range filters (`placed_from` / `placed_to`, and so on) are **inclusive IST calendar days**:
`placed_from=01-03-2026&placed_to=31-03-2026` covers 1 March 00:00 IST to 31 March 23:59:59 IST.

Any other date format, such as `2026-03-01`, is rejected with `400 invalid_date_format`.

## Enumerations

Enum values are **UPPER_CASE and case-sensitive** (`DELIVERED`, `PLATINUM`, `COD`). In request bodies,
an unknown value returns `422 invalid_enum_value` with the allowed values. In list **filters**, a
value that matches nothing just returns an empty list.

## Indian state codes

Customer, seller and warehouse addresses use two-letter state codes:

| Code | State / UT | Code | State / UT |
|---|---|---|---|
| `MH` | Maharashtra | `TG` | Telangana |
| `GJ` | Gujarat | `DL` | Delhi |
| `KA` | Karnataka | `UP` | Uttar Pradesh |
| `TN` | Tamil Nadu | `RJ` | Rajasthan |
| `KL` | Kerala | `CH` | Chandigarh |
| `WB` | West Bengal | `HR` | Haryana |

City names are title case, for example `Pune`, `Mumbai`, `Bengaluru`.

## Booleans

Query parameters accept `true` or `false` (lower case). Bodies use JSON `true` / `false`.
