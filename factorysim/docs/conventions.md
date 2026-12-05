# Conventions, units and errors

## Format

Requests and responses are JSON (`Content-Type: application/json`). Field names are `snake_case`. Unknown fields in a request body are rejected with `422 validation_error`.

## Identifiers

Identifiers are fixed strings and are case-sensitive.

| Resource | Examples |
|---|---|
| Machines | `M1-SMT-A`, `M2-REFLOW-A`, `M3-AOI-A`, `M4-SMT-B`, `M5-PRESS-B`, `M6-TEST-B` |
| Lines | `LINE-A`, `LINE-B` |
| Junctions | `J1-INBOUND`, `J2-XOVER-1`, `J3-XOVER-2`, `J4-QC-MERGE` |
| Conveyors | `C-A1`..`C-A4`, `C-B1`..`C-B4`, `C-X12`, `C-X23`, `C-QC-IN`, `C-QC-OUT` |
| Batches | `B-101`, `B-102`, ... (the number grows as batches are created) |
| Alarms | `ALM-0001`, `ALM-0002`, ... |
| SKUs | `PCB-CTRL`, `SENSOR-MOD`, `PWR-BOARD` |

## Units

| Quantity | Unit | Fields |
|---|---|---|
| Power | kW | `power_kw`, `nominal_power_kw`, `total_power_kw`, `energy_budget_kw` |
| Energy | kWh | `cumulative_energy_kwh` |
| Temperature | degrees Celsius | `temperature_c`, `nominal_temp_c`, `temp_limit_c` |
| Vibration | mm/s | `vibration_mm_s` |
| Throughput | units per minute | `throughput_upm`, `baseline_throughput_upm` |
| Time | ticks | `tick`, `cycle_ticks`, `created_tick`, `completed_tick`, `wait_ticks`, `remaining_process_ticks` |
| Quality | score 0-100; percent | `quality_score`; `pass_rate_pct`, `qc_pass_rate_pct` |

One tick is 15 simulated seconds, so 4 ticks are one minute. Time in this API is always counted in ticks; see Clock and writes.

## Errors

Every error uses one envelope:

```json
{"error": {"code": "capacity_exceeded", "message": "M5-PRESS-B queue is at capacity (6/6); throttle upstream feed first."}}
```

`code` is stable and meant for programs; `message` is for people.

| HTTP | `code` | When |
|---|---|---|
| 400 | `idempotency_key_required` | A POST has no `Idempotency-Key` header. |
| 400 | `invalid_json` | The request body is not valid JSON. |
| 400 | `invalid_cursor` | `cursor` was not returned by this API. |
| 401 | `invalid_api_key` | `X-API-Key` is missing or wrong. |
| 404 | `not_found` | No such endpoint. |
| 404 | `unknown_machine`, `unknown_junction`, `unknown_line`, `unknown_batch` | The id does not exist. |
| 405 | `method_not_allowed` | The endpoint does not support this HTTP method. |
| 409 | `idempotency_conflict` | The `Idempotency-Key` was already used with a different request. |
| 409 | `capacity_exceeded` | The target machine's input queue is full. |
| 409 | `target_offline` | The target machine is `FAILED` or in `MAINTENANCE`. |
| 409 | `batch_terminal` | The batch is already finished or scrapped. |
| 409 | `batch_in_process` | The batch is inside a machine and cannot be moved. |
| 409 | `machine_not_failed` | Repair was requested for a machine that is not `FAILED`. |
| 422 | `validation_error` | A field is missing, has the wrong type or is out of range. |
| 422 | `unsupported_junction_option` | The junction does not support that routing field. |
| 422 | `incompatible_sku` | The batch's SKU cannot be processed by the target machine. |
| 500 | `internal_error` | Unexpected server error. |

An error response never advances the plant clock and never changes the plant.
