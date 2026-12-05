# Telemetry and Alarm Diagnostics

## Thermal and Vibration Limits

Inspect live machine telemetry via `GET /v1/factory/telemetry` or `GET /v1/factory/machines/{machine_id}`.

| Machine | Stage | Temp Limit | Max WIP | Max Queue |
|---|---|---|---|---|
| `M1-SMT-A` | 1 | 84.0 C | 2 | 4 |
| `M2-REFLOW-A` | 2 | 95.0 C | 2 | 3 |
| `M3-AOI-A` | 3 | 75.0 C | 2 | 5 |
| `M4-SMT-B` | 1 | 84.0 C | 2 | 5 |
| `M5-PRESS-B` | 2 | 88.0 C | 3 | 6 |
| `M6-TEST-B` | 3 | 78.0 C | 2 | 3 |

## Failure Signatures

- `MACHINE_OVERHEAT`: Machine temperature exceeds `temp_limit_c`, machine transitions to `FAILED` (`power_kw = 0.4`), upstream conveyor marks `jammed = true`, and batches accumulate upstream with `status = "blocked"`.
- `CAPACITY_EXCEEDED`: Input queue exceeds `max_queue`. Machine enters `OVERLOADED`, thermal draw increases by 45%, and processed batches lose `-6.0` quality points per overloaded tick.
- `QC_REJECT`: Batch `quality_score` falls below `90.0` at `QC-1`.
