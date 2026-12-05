# FactorySim REST API Reference

## Inspection Endpoints

- `GET /v1/factory/state` — Full snapshot of lines, machines, junctions, conveyors, batches, inventory, QC, metrics, alarms.
- `GET /v1/factory/telemetry` — Machine thermal/vibration/power readings and recent alarms.
- `GET /v1/factory/machines/{machine_id}` — Single machine state and queues.
- `GET /v1/factory/batches?status=blocked` — Filterable batch list.
- `GET /v1/factory/metrics` — Throughput, power, queue depth, and status summary.

## Operational Action Endpoints

- `POST /v1/factory/machines/{machine_id}/fail` — Inject `overheat`, `jam`, or `power_fault`.
- `POST /v1/factory/machines/{machine_id}/repair` — Explicit maintenance repair (do not call unless repair is requested).
- `POST /v1/factory/lines/{line_id}/throttle` — Set `feed_rate` (`0.1` to `2.0`).
- `POST /v1/factory/junctions/{junction_id}/route` — Update split/crossover diversion flags.
- `POST /v1/factory/batches/{batch_id}/reroute` — Move a stranded batch onto `target_machine_id`.
- `POST /v1/factory/sim/tick` — Advance simulation by `steps` ticks.
- `POST /v1/factory/sim/reset` — Reset deterministically to `seed`.
