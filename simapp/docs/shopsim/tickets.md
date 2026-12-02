# Support tickets

Customer support cases. See [Support operations](guides/support-operations.md) for how ShopSim
support teams prioritise and escalate.

## The ticket object

| Field | Type | Description |
|---|---|---|
| `id` | string | `tkt_...` |
| `customer_id` | string | |
| `order_id` | string or null | Linked order |
| `category` | enum | `DELIVERY`, `PAYMENT`, `REFUND`, `PRODUCT_QUALITY`, `ACCOUNT`, `OTHER` |
| `priority` | enum | `LOW`, `MEDIUM`, `HIGH`, `URGENT` |
| `status` | enum | `OPEN`, `PENDING`, `RESOLVED`, `CLOSED` |
| `assigned_team` | enum or null | `support-l1`, `support-l2`, `payments`, `logistics`, `escalations`, `trust-safety` |
| `subject` | string | |
| `legal_hold` | boolean | Under legal hold: **read-only** |
| `created_at` | timestamp | |
| `updated_at` | timestamp | |

## List tickets

`GET /tickets` uses cursor pagination.

| Parameter | Description |
|---|---|
| `status`, `priority`, `category`, `assigned_team` | Enum filters |
| `customer_id`, `order_id` | |
| `created_from`, `created_to` | Creation date range, `DD-MM-YYYY`, inclusive IST days |
| `limit`, `cursor` | Pagination |

## Retrieve a ticket

`GET /tickets/{ticket_id}` returns the ticket plus `notes[]` (`id`, `body`, `author`, `created_at`).

## Create a ticket

`POST /tickets` accepts `Idempotency-Key`.

| Field | Required | Description |
|---|---|---|
| `customer_id` | yes | |
| `order_id` | no | Must belong to `customer_id` (`422 order_customer_mismatch`) |
| `category` | yes | |
| `priority` | yes | |
| `subject` | yes | 5–150 characters |
| `body` | no | First note, up to 2000 characters |

New tickets are `OPEN` and unassigned. Returns `201`.

## Update a ticket

`PATCH /tickets/{ticket_id}`

| Field | Description |
|---|---|
| `priority` | |
| `status` | |
| `assigned_team` | |

Tickets under legal hold return `423 ticket_locked`. `CLOSED` tickets return `409 ticket_closed`.

## Batch update

`POST /tickets/batch-update` updates many tickets in one request. A batch can contain **up to 50
updates**, and counts as one write for [rate limiting](rate-limits.md).

```json
{"updates": [
  {"id": "tkt_000310", "priority": "HIGH", "assigned_team": "escalations"},
  {"id": "tkt_000311", "status": "RESOLVED"}
]}
```

Each update is applied **independently**. The response is always `207 Multi-Status` with a result
per update:

```json
{
  "results": [
    {"id": "tkt_000310", "status": 200, "ticket": { ... }, "error": null},
    {"id": "tkt_000311", "status": 423, "ticket": null,
     "error": {"code": "ticket_locked", "message": "Ticket tkt_000311 is under legal hold and cannot be modified."}}
  ],
  "succeeded": 1,
  "failed": 1
}
```

A `207` does **not** mean that every update succeeded. Always check `failed` and each result's
`status`.

## Add a note

`POST /tickets/{ticket_id}/notes` with `{"body": "..."}` (2–2000 characters). Locked and closed
tickets can't take notes.
