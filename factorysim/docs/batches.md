# Batches

A batch is a lot of 6 units of one SKU moving through the plant. The plant keeps every batch it has created, including completed and scrapped ones, so the list is long and is paginated (see Pagination).

## List batches

```http
GET /v1/factory/batches?status=blocked&limit=50
X-API-Key: sk_test_factorysim_7d41c2e9
```

| Query parameter | Description |
|---|---|
| `status` | One batch status (below). |
| `location_id` | A belt, machine or station id, for example `C-A2` or `M5-PRESS-B`. |
| `sku` | `PCB-CTRL`, `SENSOR-MOD` or `PWR-BOARD`. |
| `line_id` | Only batches whose `target_line` is this line. |
| `limit`, `cursor` | Pagination. Default `limit` is 20, maximum 50. |

Response: `{"data": [batch, ...], "has_more": bool, "next_cursor": string|null}`, oldest batch first.

```json
{
  "id": "B-134",
  "sku": "PCB-CTRL",
  "units": 6,
  "origin_line": "LINE-A",
  "target_line": "LINE-A",
  "route": ["M1-SMT-A", "M2-REFLOW-A", "M3-AOI-A", "QC-1"],
  "route_index": 1,
  "location_type": "conveyor",
  "location_id": "C-A2",
  "progress": 0.88,
  "remaining_process_ticks": 0,
  "status": "blocked",
  "rerouted": false,
  "quality_score": 99.0,
  "created_tick": 3,
  "completed_tick": null,
  "wait_ticks": 4
}
```

| Field | Meaning |
|---|---|
| `id`, `sku`, `units` | Identity, product and size. |
| `origin_line`, `target_line` | The line it started on and the line it is currently routed to. |
| `route` | Machines it will visit, ending at `QC-1`. |
| `route_index` | Index in `route` of the next machine to visit. |
| `location_type` | `conveyor`, `queue` (waiting at a machine), `machine` (being processed), `qc`, `finished` or `scrapped`. |
| `location_id` | The belt, machine or station the batch is in. |
| `progress` | 0 to 1: position along a belt, or processing progress. |
| `remaining_process_ticks` | Ticks of processing left while in a machine or QC. |
| `status` | See below. |
| `rerouted` | `true` if the batch was moved across a crossover. |
| `quality_score` | 0 to 100. QC scraps batches below the minimum score. |
| `created_tick`, `completed_tick` | Tick of creation and of completion (`null` until completed). |
| `wait_ticks` | Ticks the batch spent blocked. |

## Statuses

| Status | Meaning |
|---|---|
| `moving` | Travelling on a belt. |
| `rerouted` | Travelling after being moved across a crossover. |
| `queued` | Waiting in a machine or QC queue. |
| `processing` | Being processed by a machine. |
| `inspecting` | Being inspected by QC. |
| `blocked` | Stopped because the next belt or machine has no room, or the machine in front of it is down. |
| `completed` | Passed QC and reached finished goods. |
| `scrapped` | Failed QC or reached an incompatible machine. |

## Reroute a batch

```http
POST /v1/factory/batches/B-134/reroute
X-API-Key: sk_test_factorysim_7d41c2e9
Idempotency-Key: 2d9a1f64-3a34-4ab7-8f6e-6a2e9c5f1b10
Content-Type: application/json

{"target_machine_id": "M5-PRESS-B", "return_to_line": "LINE-A"}
```

| Body field | Required | Description |
|---|---|---|
| `target_machine_id` | yes | The machine that should process the batch next. |
| `return_to_line` | no | `LINE-A` or `LINE-B`: the line whose stage 3 machine the batch should finish on, when `target_machine_id` is a stage 2 machine. |

The batch moves onto the crossover belt towards the target machine (stage 2 targets use `C-X12`, stage 3 targets `C-X23`). Response: `{"batch": {...}, "tick": n}`.

Rules: the batch must be on a belt or waiting in a machine queue (`location_type` `conveyor` or `queue`).

| Error | Cause |
|---|---|
| `404 unknown_batch`, `404 unknown_machine` | Unknown id. |
| `409 batch_terminal` | The batch is `completed` or `scrapped`. |
| `409 batch_in_process` | The batch is inside a machine or QC. |
| `409 target_offline` | The target machine is `FAILED` or in `MAINTENANCE`. |
| `409 capacity_exceeded` | The target machine's input queue is already at `max_queue`. Throttle the feed first. |
| `422 incompatible_sku` | The target machine cannot process the batch's SKU. |
| `422 validation_error` | Missing or invalid body field. |
