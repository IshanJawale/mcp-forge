# Production Recovery Standard Operating Procedure

## Recovery Without Machine Repair

When a Stage-2 machine (such as `M2-REFLOW-A`) fails due to overheating and must remain `FAILED` / offline:

1. **Diagnose:** Query `GET /v1/factory/telemetry` and `GET /v1/factory/batches?status=blocked` to identify the failed machine, jammed conveyor (`C-A2`), and stranded batches.
2. **Throttle Feed:** Call `POST /v1/factory/lines/LINE-A/throttle` (`feed_rate: 0.65`) and `POST /v1/factory/lines/LINE-B/throttle` (`feed_rate: 0.90`) so combined demand stays within `M5-PRESS-B` capacity.
3. **Configure Crossovers:** Call `POST /v1/factory/junctions/J2-XOVER-1/route` with `{"divert_a_to_b": true}` and `POST /v1/factory/junctions/J3-XOVER-2/route` with `{"divert_b_to_a": true, "return_a_ratio": 1.0}`.
4. **Evacuate Stranded Batches:** For each blocked batch on `C-A2` (up to `M5-PRESS-B` queue headroom), call `POST /v1/factory/batches/{batch_id}/reroute` with `{"target_machine_id": "M5-PRESS-B", "return_to_line": "LINE-A"}`.
5. **Verify:** Confirm `failed_machines` still includes `M2-REFLOW-A`, `capacity_violations == 0`, `qc_pass_rate_pct >= 95.0`, and `factory_status == "RECOVERED"`.
