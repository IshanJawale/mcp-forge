# Kestrel Electronics Plant 2: Overview

This manual describes the Plant 2 operations API (FactorySim) and the operating rules of the plant it controls. Read the pages in this order if you are new: Overview, Authentication, Conventions, Clock and writes, then the resource pages.

## The plant

Plant 2 assembles electronics boards on two production lines. Raw stock enters at the inbound splitter `J1-INBOUND`, travels over conveyor belts through three machine stages, merges at `J4-QC-MERGE` and is inspected by the shared quality station `QC-1` before it reaches finished goods.

| Line | Stage 1 | Stage 2 | Stage 3 |
|---|---|---|---|
| `LINE-A` (Precision SMT) | `M1-SMT-A` | `M2-REFLOW-A` | `M3-AOI-A` |
| `LINE-B` (Flexible Module) | `M4-SMT-B` | `M5-PRESS-B` | `M6-TEST-B` |

Two crossover belts connect the lines. `C-X12` runs from junction `J2-XOVER-1` (between stage 1 and stage 2) and `C-X23` runs from junction `J3-XOVER-2` (between stage 2 and stage 3). They are idle until a junction is told to divert batches.

All six machines process all three product SKUs: `PCB-CTRL`, `SENSOR-MOD` and `PWR-BOARD`. Work moves through the plant in **batches** of 6 units.

## What the API lets you do

- Read the live state of the plant: machines, telemetry, conveyors, junctions, batches, inventory, quality control and plant metrics.
- Change how work flows: route junctions, throttle a line's feed rate, reroute a single batch.
- Request a machine repair. This is a maintenance action with safety rules; see the Recovery SOP before you use it.

All endpoints live under `/v1/factory/`. There is also an unauthenticated `GET /health` that returns `{"status": "ok"}`.

## Pages in this manual

- Authentication, Conventions (ids, units, errors), Pagination, Idempotency, Clock and writes
- Resources: Machines, Telemetry, Conveyors, Junctions and routing, Batches, Lines and throttle, Inventory and QC, Metrics
- Operating rules: Capacity and quality limits, Recovery SOP

## First calls

```http
GET /health
```

```http
GET /v1/factory/state
X-API-Key: <your key>
```

`/v1/factory/state` returns the whole plant except the batch list (use `GET /v1/factory/batches` for that).

```json
{
  "tick": 12,
  "lines": [{"id": "LINE-A", "name": "Line A · Precision SMT", "feed_rate": 1.0, "active": true,
             "bottleneck": false, "throughput_upm": 9.6, "wip_count": 7}],
  "machines": ["..."],
  "junctions": ["..."],
  "conveyors": ["..."],
  "inventory": {"...": "..."},
  "qc": {"...": "..."},
  "metrics": {"...": "..."},
  "alarms": ["..."],
  "batch_count": 44
}
```

| Field | Meaning |
|---|---|
| `tick` | The plant clock; see Clock and writes. |
| `lines` | Both production lines. See Lines and throttle. |
| `machines`, `junctions`, `conveyors` | The same objects as the list endpoints. |
| `inventory`, `qc`, `metrics` | The same objects as their endpoints. |
| `alarms` | The 40 most recent alarms, newest first. See Telemetry. |
| `batch_count` | Number of batches on record. |
