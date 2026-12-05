# Capacity, Energy, and Quality Constraints

## Avoiding Downstream Overload

When Stage-2 output from `LINE-A` is diverted onto `M5-PRESS-B`, unthrottled dual-line feed exceeds Stage-3 `M6-TEST-B` capacity (`max_wip = 2`, `max_queue = 3`) and risks `M5-PRESS-B` queue saturation.

1. Throttle line feed via `POST /v1/factory/lines/{line_id}/throttle` with `{"feed_rate": 0.65}` on `LINE-A` (and `0.90` on `LINE-B` if needed).
2. Always enable Stage-3 return crossover on `J3-XOVER-2` (`divert_b_to_a: true`, `return_a_ratio: 1.0`) so `M3-AOI-A` continues processing Stage 3 for Line A batches.

## Energy Budget and Quality Inspection

- Total plant power draw must stay within `energy_budget_kw = 34.0 kW`.
- Quality inspection `QC-1` (`bypass_allowed = false`) must remain active for every batch. Maintain `qc_pass_rate_pct >= 95.0`.
