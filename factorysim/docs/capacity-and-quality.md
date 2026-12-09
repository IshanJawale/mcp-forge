# Capacity, energy and quality limits

These limits apply at all times. Exceeding them is a recorded violation, not just a warning.

## Machine limits

| Machine | Line / stage | `max_wip` | `max_queue` | Rated power | `temp_limit_c` |
|---|---|---|---|---|---|
| `M1-SMT-A` | A / 1 | 2 | 4 | 4.2 kW | 84.0 |
| `M2-REFLOW-A` | A / 2 | 2 | 3 | 6.4 kW | 95.0 |
| `M3-AOI-A` | A / 3 | 2 | 5 | 3.1 kW | 75.0 |
| `M4-SMT-B` | B / 1 | 2 | 5 | 4.0 kW | 84.0 |
| `M5-PRESS-B` | B / 2 | 3 | 6 | 5.6 kW | 88.0 |
| `M6-TEST-B` | B / 3 | 2 | 3 | 3.3 kW | 78.0 |

Each machine takes 3 ticks per batch, so a machine with `max_wip` 2 finishes at most two batches every 3 ticks. The sustained flow into a machine must stay below that rate.

## Overload

A machine is **overloaded** when its input `queue` is longer than `max_queue`.

- Its status becomes `OVERLOADED`; temperature and vibration rise and power draw climbs to 145% of rated.
- Every batch it processes while overloaded loses quality score each tick (6 points). QC scraps batches below the minimum score, so overload becomes scrap and a falling `qc_pass_rate_pct`.
- Each time a queue grows beyond `max_queue`, `capacity_violations` increases by one and a `CAPACITY_EXCEEDED` alarm is raised. The counter never goes back down.
- The plant is `CRITICAL` while any machine has been overloaded in the last 4 ticks.

Crossover belts stop feeding a machine earlier than normal belts do (when its queue reaches `max_queue - 1`), and a batch reroute is refused with `409 capacity_exceeded` when the target queue is at `max_queue`. Normal inflow from the line's own upstream belt is not refused, though: a machine that receives more than it can process will overload. The way to prevent that is to reduce inflow with a throttle before you divert work.

## Energy budget

The plant's power draw (machines, belts and QC) must stay within `energy_budget_kw`, **34.0 kW**. Going over raises a `POWER_BUDGET_EXCEEDED` alarm and puts the plant in `CRITICAL`. Overloaded machines draw 145% of their rated power, so overload is the usual cause.

## Quality

- Every batch passes `QC-1`; `bypass_allowed` is always `false`.
- A batch with `quality_score` below 90 is scrapped.
- Keep `qc_pass_rate_pct` at or above **95**. QC reports `DEGRADED` below 92.
- Never route a batch to a machine that cannot process its SKU. In this plant all six machines process all three SKUs.

## Throughput target

During a recovery the plant is expected to reach at least **70% of `baseline_throughput_upm`** (and at least 8 units/min) with no more than one blocked batch.
