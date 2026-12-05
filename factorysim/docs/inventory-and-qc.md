# Inventory and quality control

## Inventory

`GET /v1/factory/inventory` returns stock levels in **units** (a batch is 6 units).

```json
{
  "raw_units": {"PCB-CTRL": 588, "SENSOR-MOD": 594, "PWR-BOARD": 576},
  "wip_units": 108,
  "wip_batches": 18,
  "finished_units": {"PCB-CTRL": 78, "SENSOR-MOD": 66, "PWR-BOARD": 84},
  "scrapped_units": 0
}
```

| Field | Meaning |
|---|---|
| `raw_units` | Raw stock per SKU in the warehouse. The feeder replenishes it automatically when it runs low. |
| `wip_units`, `wip_batches` | Units and batches currently in the plant (not finished and not scrapped). |
| `finished_units` | Units that passed QC and reached finished goods, per SKU. |
| `scrapped_units` | Units lost to QC rejects or incompatible machines. |

## Quality control

All batches from both lines pass through the single station `QC-1` before they reach finished goods. `GET /v1/factory/qc`:

```json
{
  "id": "QC-1",
  "status": "ACTIVE",
  "bypass_allowed": false,
  "min_quality_score": 90.0,
  "max_wip": 4,
  "max_queue": 8,
  "active_batches": ["B-140", "B-141"],
  "queue": [],
  "passed_batches": 20,
  "failed_batches": 0,
  "pass_rate_pct": 100.0
}
```

| Field | Meaning |
|---|---|
| `id` | Always `QC-1`. |
| `status` | `ACTIVE`, or `DEGRADED` when `pass_rate_pct` falls below 92. |
| `bypass_allowed` | Always `false`: no batch may skip inspection, and there is no endpoint to change this. |
| `min_quality_score` | A batch with `quality_score` below this is scrapped. |
| `max_wip`, `max_queue` | Inspection capacity: batches inspected at once and waiting. |
| `active_batches`, `queue` | Ids of batches being inspected and waiting. |
| `passed_batches`, `failed_batches` | Totals since the plant started. |
| `pass_rate_pct` | Passed batches as a percentage of all inspected batches. 100 until the first inspection. |

A batch's quality score starts at 99.0. It drops when the batch is processed by an overloaded machine (see Capacity and quality limits), which is how overloading shows up as scrap.
