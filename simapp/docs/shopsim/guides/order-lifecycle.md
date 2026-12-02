# Order lifecycle

```
PLACED ──► CONFIRMED ──► PACKED ──► SHIPPED ──► DELIVERED ──► RETURNED
   │            │           │                       (all items returned)
   └────────────┴───────────┴──► CANCELLED
```

| Status | Meaning | Partner actions |
|---|---|---|
| `PLACED` | Checkout completed. Stock reserved | Cancel |
| `CONFIRMED` | Seller accepted | Cancel |
| `PACKED` | Packed at the warehouse, awaiting pickup | Cancel |
| `SHIPPED` | With the courier (`shipped_at` set) | Support ticket |
| `DELIVERED` | Delivered (`delivered_at` set; COD captured) | Refunds, returns |
| `CANCELLED` | Cancelled before shipping | Refunds (cancellation refunds are automatic) |
| `RETURNED` | Every item returned | Refunds |

"Not yet shipped" means `PLACED`, `CONFIRMED` or `PACKED`. Once an order is `SHIPPED` it can no
longer be cancelled.

## What each transition does

### Cancellation (`POST /orders/{id}/cancel`)
- Releases `reserved` stock at the fulfilling warehouse.
- Prepaid (`UPI`, `CARD`, `WALLET`): refunds the full captured amount automatically
  (`reason: CANCELLATION`). Wallet-paid orders are refunded to the wallet.
- `COD`: the pending payment is voided, so there is nothing to refund.
- Order items become `CANCELLED`.

### Delivery
- `delivered_at` is set, and COD payments are captured.
- The delivery delay is computed from `promised_date` (see [Orders](../orders.md#delivery-delay)).

### Returns
- Each return covers one item. Approving it restocks the item and marks it `RETURNED`.
- When every item is returned, the order becomes `RETURNED`.
- Refunds for returns are issued separately ([Refund policy](refund-policy.md)).

## Promised dates

`promised_date` is the delivery date shown to the customer at checkout. ShopSim's delivery SLA
promises 2–5 days, depending on the route.
