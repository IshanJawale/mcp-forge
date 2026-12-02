# Returns

A return request covers **one order item**. Customers raise returns in the app; partners
review and resolve them through the API.

## The return object

| Field | Type | Description |
|---|---|---|
| `id` | string | `ret_...` |
| `order_id` | string | |
| `order_item_id` | string | The item being returned (see `items[]` in order detail) |
| `reason` | enum | `DAMAGED`, `WRONG_ITEM`, `NOT_AS_DESCRIBED`, `SIZE_ISSUE`, `CHANGED_MIND` |
| `status` | enum | `REQUESTED`, `APPROVED`, `REJECTED` |
| `requested_at` | timestamp | |
| `resolved_at` | timestamp or null | |
| `resolution_note` | string or null | |

## List returns

`GET /returns` uses cursor pagination. Filters: `status`, `reason`, `order_id`.

## Retrieve a return

`GET /returns/{return_id}`

## Approve a return

`POST /returns/{return_id}/approve`

| Field | Required | Description |
|---|---|---|
| `note` | no | Resolution note, up to 300 characters (default `Approved`) |

Approving:

1. sets the return to `APPROVED`;
2. marks the order item `RETURNED` and puts the units back in stock at the fulfilling warehouse;
3. sets the order to `RETURNED` once no `ACTIVE` items are left.

**Approving does not refund the customer.** Issue the refund separately with `POST /refunds`,
`reason: RETURN`, for the item's `line_total` (see [Refund policy](guides/refund-policy.md)). The
return must be approved **before** you create the `RETURN` refund.

## Reject a return

`POST /returns/{return_id}/reject`

| Field | Required | Description |
|---|---|---|
| `note` | **yes** | Reason shown to the customer, 5–300 characters |

Only `REQUESTED` returns can be approved or rejected. Others return `409 return_not_pending`.

## Return windows

| Reason | Window |
|---|---|
| `DAMAGED` | Partner policy. Commonly 30 days from delivery |
| Others | 7 days from delivery |

The API does not enforce windows. Partners apply their own policy when they approve or reject.
