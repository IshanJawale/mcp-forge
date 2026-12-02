# Inventory operations

## Available vs on-hand stock

- `on_hand`: units physically in the warehouse.
- `reserved`: units promised to orders that haven't shipped.
- **Available = `on_hand − reserved`.** Replenishment decisions and transfer limits always use
  available stock.

Example: `on_hand: 90, reserved: 40` → available **50**. A request to transfer 60 units from this
warehouse fails with `409 insufficient_stock`.

## Rebalancing between warehouses

A typical rebalancing job:

1. `GET /warehouses` to map codes (`WH-BOM`) to IDs (`wh_...`).
2. `GET /inventory?warehouse_id=<destination id>` (every page) to find low-stock products.
3. For each candidate, `GET /inventory?product_id=...&warehouse_id=<source id>` to check the source
   has enough available stock.
4. Skip inactive products (`GET /products/{id}`, `active: false`). They are not sold, so they
   are never replenished.
5. `POST /inventory/transfers` with an `Idempotency-Key`. Retry `503` with the same key.

One transfer per product per job. A repeated transfer moves stock twice.

## Recalled products

Recalled products are inactive and must not be transferred or replenished.
