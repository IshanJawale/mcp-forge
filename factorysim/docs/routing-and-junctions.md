# Routing Junctions and Batch Rerouting

## Crossover Junction Configuration

Use `POST /v1/factory/junctions/{junction_id}/route` to configure junction routing rules:

- `J1-INBOUND`: accepts `line_a_share` (`0.0` to `1.0`).
- `J2-XOVER-1`: accepts `divert_a_to_b` (bool) and `divert_b_to_a` (bool). Enabling `divert_a_to_b: true` routes Line A Stage-1 output across `C-X12` into `M5-PRESS-B`.
- `J3-XOVER-2`: accepts `divert_b_to_a` (bool) and `return_a_ratio` (`0.0` to `1.0`). Setting `divert_b_to_a: true` and `return_a_ratio: 1.0` returns Line-A-origin batches across `C-X23` back to `M3-AOI-A` so `M6-TEST-B` is not overloaded.

## Stranded Batch Rerouting

To evacuate batches already stuck on a jammed belt such as `C-A2`, call `POST /v1/factory/batches/{batch_id}/reroute` with JSON body:

```json
{"target_machine_id": "M5-PRESS-B", "return_to_line": "LINE-A"}
```

This returns HTTP `409` if the target machine is `FAILED` or if its input queue is already at `max_queue`.
