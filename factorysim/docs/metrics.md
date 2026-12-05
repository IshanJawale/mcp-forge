# Metrics

`GET /v1/factory/metrics` returns the plant-level numbers used to judge whether production is healthy.

```json
{
  "factory_status": "DEGRADED",
  "throughput_upm": 12.0,
  "baseline_throughput_upm": 19.2,
  "active_machines": 5,
  "failed_machines": 1,
  "total_machines": 6,
  "queued_batches": 7,
  "blocked_batches": 7,
  "completed_batches": 49,
  "completed_units": 294,
  "total_power_kw": 22.68,
  "energy_budget_kw": 34.0,
  "cumulative_energy_kwh": 8.1,
  "qc_pass_rate_pct": 100.0,
  "capacity_violations": 0
}
```

| Field | Meaning |
|---|---|
| `factory_status` | Overall state, see below. |
| `throughput_upm` | Units per minute that reached finished goods, averaged over the last 10 ticks. |
| `baseline_throughput_upm` | Throughput of the healthy plant, measured when the plant was commissioned. |
| `active_machines`, `failed_machines`, `total_machines` | Machines `RUNNING`/`IDLE`/`OVERLOADED`, machines `FAILED`, and all machines. |
| `queued_batches` | Batches waiting in machine queues and the QC queue. |
| `blocked_batches` | Batches with status `blocked`. |
| `completed_batches`, `completed_units` | Batches and units that reached finished goods. |
| `total_power_kw` | Current draw of machines, belts and QC. |
| `energy_budget_kw` | The plant's power limit: 34.0 kW. |
| `cumulative_energy_kwh` | Energy used since the plant started. |
| `qc_pass_rate_pct` | Share of inspected batches that passed QC. |
| `capacity_violations` | Number of times a machine's input queue grew beyond its `max_queue`. It never decreases. |

## factory_status

| Value | When |
|---|---|
| `NORMAL` | No machine is `FAILED` and no limit is exceeded. |
| `DEGRADED` | At least one machine is `FAILED` and the plant has not recovered. |
| `RECOVERED` | A machine is still `FAILED`, but a crossover is in use, `blocked_batches` is at most 1, throughput is at least 70% of baseline (and at least 8 units/min) and `qc_pass_rate_pct` is at least 95. |
| `CRITICAL` | Two or more machines are `FAILED`, or total power is above the budget, or a machine was overloaded within the last 4 ticks. |

`CRITICAL` takes precedence over the other states. A machine that is `FAILED` and stays `FAILED` is the expected condition during recovery: aim for `RECOVERED`, not `NORMAL`.
