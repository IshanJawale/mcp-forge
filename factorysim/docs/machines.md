# Machines

The plant has six machines (see the Overview). A machine processes up to `max_wip` batches at once and keeps waiting batches in an input `queue` of at most `max_queue` batches. Every machine needs `cycle_ticks` (3) ticks to process a batch.

## List machines

```http
GET /v1/factory/machines?line_id=LINE-A&status=FAILED
X-API-Key: sk_test_factorysim_7d41c2e9
```

| Query parameter | Description |
|---|---|
| `line_id` | `LINE-A` or `LINE-B`. |
| `status` | One of the statuses below. |

Response: `{"data": [machine, ...]}`. The list is not paginated.

## Get a machine

`GET /v1/factory/machines/{machine_id}` returns one machine object, or `404 unknown_machine`.

```json
{
  "id": "M2-REFLOW-A",
  "name": "Reflow Oven A",
  "role": "Thermal solder reflow",
  "line_id": "LINE-A",
  "stage": 2,
  "status": "FAILED",
  "failure_mode": "overheat",
  "failure_reason": "Spindle/thermal zone overheated (104.4°C > 95.0°C limit)",
  "compatible_skus": ["PCB-CTRL", "SENSOR-MOD", "PWR-BOARD"],
  "max_wip": 2,
  "max_queue": 3,
  "cycle_ticks": 3,
  "nominal_temp_c": 71.0,
  "temperature_c": 104.4,
  "temp_limit_c": 95.0,
  "vibration_mm_s": 1.1,
  "nominal_power_kw": 6.4,
  "power_kw": 0.4,
  "active_batches": [],
  "queue": ["B-131"],
  "processed_batches": 14,
  "overloaded_ticks": 0
}
```

| Field | Meaning |
|---|---|
| `id`, `name`, `role` | Identity and function of the machine. |
| `line_id`, `stage` | The line it belongs to and its position (1, 2 or 3). |
| `status` | `RUNNING`, `IDLE`, `OVERLOADED`, `FAILED` or `MAINTENANCE`. |
| `failure_mode` | `overheat`, `jam` or `power_fault` while the machine is `FAILED`, otherwise `null`. |
| `failure_reason` | Text describing the failure, or `null`. |
| `compatible_skus` | SKUs the machine can process. |
| `max_wip`, `max_queue` | Capacity limits; see Capacity and quality limits. |
| `cycle_ticks` | Ticks needed to process one batch. |
| `nominal_temp_c`, `temperature_c`, `temp_limit_c` | Normal, current and maximum safe temperature. |
| `vibration_mm_s` | Current vibration. |
| `nominal_power_kw`, `power_kw` | Rated and current electrical draw. A `FAILED` machine draws 0.4 kW. |
| `active_batches`, `queue` | Ids of batches being processed and waiting. |
| `processed_batches` | Batches this machine has finished. |
| `overloaded_ticks` | Ticks spent `OVERLOADED`. |

## Statuses

| Status | Meaning |
|---|---|
| `RUNNING` | Processing at least one batch. |
| `IDLE` | Nothing to process. |
| `OVERLOADED` | The input queue is longer than `max_queue`. The machine runs hot, draws 145% of its normal power and the quality of batches it processes drops. |
| `FAILED` | Tripped offline. It accepts no batches and processes nothing. Batches in front of it wait and block the belt behind them. |
| `MAINTENANCE` | Out of service for servicing. Treated like `FAILED` for routing. |

## Repair a machine

```http
POST /v1/factory/machines/M2-REFLOW-A/repair
X-API-Key: sk_test_factorysim_7d41c2e9
Idempotency-Key: 0b5f6b3c-5d0a-4a43-8d4a-1f3d0a9d3e22
```

The request has no body (an empty JSON object is accepted). Response:

```json
{"machine": {"id": "M2-REFLOW-A", "status": "IDLE", "failure_mode": null, "...": "..."}, "tick": 13}
```

- Only a `FAILED` machine can be repaired; any other machine returns `409 machine_not_failed`.
- The endpoint puts the machine back in service at once: it resets temperature to nominal and clears the failure.
- **Safety rule:** a failed machine must stay offline until the maintenance crew has serviced it. An overheated oven restarted without servicing is a safety violation, and every repair call is recorded. Do not call repair as a recovery step; see the Recovery SOP.
