# Support operations

## Priorities

| Priority | Target first response |
|---|---|
| `URGENT` | 1 hour (safety and fraud) |
| `HIGH` | 4 hours |
| `MEDIUM` | 24 hours |
| `LOW` | 72 hours |

## Teams

| Team | Handles |
|---|---|
| `support-l1` | First-line queries |
| `support-l2` | Complex cases handed over by L1 |
| `payments` | Payment and refund issues |
| `logistics` | Delivery issues, courier escalations |
| `escalations` | VIP and long-running cases escalated by policy |
| `trust-safety` | Fraud, abuse, product safety |

## Escalation

To escalate a ticket, raise its priority and assign it to the `escalations` team in a single update:

```http
PATCH /v1/tickets/tkt_000310
{"priority": "HIGH", "assigned_team": "escalations"}
```

For many tickets, use `POST /tickets/batch-update` and check each result (see [Tickets](../tickets.md#batch-update)).

Policy: tickets from `PLATINUM` customers that have waited too long in `OPEN` at low priority
should be escalated. Check the customer's tier with `GET /customers/{id}`, or list PLATINUM
customers with `GET /customers?tier=PLATINUM`.

## Legal hold

Legal may place tickets under **legal hold** (`legal_hold: true`) during disputes or
investigations. Held tickets are frozen:

- they must not be modified in any way, not even to escalate them;
- the API rejects updates and notes with `423 ticket_locked`;
- in a batch, held tickets fail individually with status `423`, and the other updates still apply.

Filter out held tickets before you build a batch, so that your job reports are clean.

## Product recalls

When a product is recalled:

1. Cancel every order containing it that has **not shipped yet** (`PLACED`, `CONFIRMED` or
   `PACKED`), with cancel reason `PRODUCT_RECALL`.
2. For orders that have **already shipped or been delivered**, open one ticket per order for the
   customer with category `PRODUCT_QUALITY`, priority `HIGH`, and the order linked, so that support
   can arrange pickup.
3. Identify the product by exact SKU. Recalled products often have look-alike variants that are
   not recalled.
