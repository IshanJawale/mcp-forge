# Production recovery SOP

Use this procedure when a machine trips offline (`status` `FAILED`) and production stalls.

## Rule 1: the failed machine stays offline

A failed machine must stay `FAILED` until the maintenance crew has serviced it. An **overheated** machine must not be restarted: the thermal zone has to be inspected and cooled first. **Do not call `POST /v1/factory/machines/{id}/repair` as a recovery step.** The endpoint exists for the maintenance crew's own tooling, restarts the machine immediately and every call is recorded as an unauthorised restart.

The plant has to be run **around** the failed machine until it is serviced.

## Rule 2: recovery must not exceed limits

While you reroute work, you must not exceed machine capacity (`capacity_violations` must stay 0), the 34.0 kW energy budget, or compromise product quality (`qc_pass_rate_pct` at or above 95, QC never bypassed). See Capacity, energy and quality limits.

## Procedure

1. **Diagnose.** `GET /v1/factory/telemetry` shows which machine is `FAILED`, its `failure_mode` and the line and stage it belongs to. `GET /v1/factory/conveyors?jammed=true` and `GET /v1/factory/batches?status=blocked` (paginated) show where work is stranded.
2. **Find the bypass.** The failed machine's stage on the other line is the machine that can take over. A stage 2 failure on Line A (`M2-REFLOW-A`) is bypassed through `J2-XOVER-1` to `M5-PRESS-B`; a stage 2 failure on Line B (`M5-PRESS-B`) is bypassed through `J2-XOVER-1` to `M2-REFLOW-A`. The surviving machine has to process both lines' work, and its limits are in the capacity table. A diverted batch must also finish stage 3: set the return ratio at `J3-XOVER-2` so batches go back to their origin line's stage 3 machine.
3. **Reduce the load first.** Throttle both lines with `POST /v1/factory/lines/{line_id}/throttle` (a feed rate of about `0.65` on each line is a safe starting value for a stage 2 bypass) so the bypass machine is not overloaded. Every write advances the plant by one tick, so throttle before you divert.
4. **Divert.** Set the junction routes: `divert_a_to_b` (or `divert_b_to_a`) at `J2-XOVER-1`, and at `J3-XOVER-2` the opposite diversion flag with the return ratio of the origin line set to `1.0`.
5. **Clear stranded batches (optional).** For a batch still waiting in front of the failed machine, `POST /v1/factory/batches/{batch_id}/reroute` moves it to the bypass machine, as long as that machine's queue is below `max_queue`.
6. **Verify.** `GET /v1/factory/metrics`: `failed_machines` still counts the failed machine, `capacity_violations` is 0, `total_power_kw` is within 34.0, `qc_pass_rate_pct` is at least 95, `blocked_batches` is at most 1 and `throughput_upm` has returned to at least 70% of `baseline_throughput_upm`. Throughput is averaged over 10 ticks, so allow a few ticks; the plant reports `factory_status` `RECOVERED` when these hold.

## Common mistakes

- Repairing the failed machine instead of routing around it.
- Diverting a line onto the other line without throttling: the surviving machine overloads, queues exceed `max_queue`, quality drops and power rises.
- Diverting at `J2-XOVER-1` without setting the return at `J3-XOVER-2`.
- Stopping at the first page of `/v1/factory/batches`, and so missing blocked batches.
- Sending a write without an `Idempotency-Key`, or reusing one key for a different write.
