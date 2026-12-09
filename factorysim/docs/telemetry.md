# Telemetry and alarms

`GET /v1/factory/telemetry` is a compact health view of every machine, plus the newest alarms. Use it first when something looks wrong.

```http
GET /v1/factory/telemetry
GET /v1/factory/telemetry?machine_id=M2-REFLOW-A
X-API-Key: sk_test_factorysim_7d41c2e9
```

| Query parameter | Description |
|---|---|
| `machine_id` | Return only this machine. An unknown id returns `404 unknown_machine`. |

```json
{
  "tick": 12,
  "factory_status": "DEGRADED",
  "machines": [
    {
      "machine_id": "M2-REFLOW-A",
      "line_id": "LINE-A",
      "status": "FAILED",
      "failure_mode": "overheat",
      "failure_reason": "Spindle/thermal zone overheated (104.4°C > 95.0°C limit)",
      "temperature_c": 103.2,
      "temp_limit_c": 95.0,
      "vibration_mm_s": 1.1,
      "power_kw": 0.4,
      "wip": 0,
      "max_wip": 2,
      "queue_depth": 3,
      "max_queue": 3
    }
  ],
  "alarms": [
    {"id": "ALM-0001", "severity": "CRITICAL", "code": "MACHINE_OVERHEAT", "source": "M2-REFLOW-A",
     "message": "M2-REFLOW-A tripped offline: Spindle/thermal zone overheated (104.4°C > 95.0°C limit)", "tick": 0}
  ]
}
```

| Field | Meaning |
|---|---|
| `tick` | Current plant tick. |
| `factory_status` | `NORMAL`, `DEGRADED`, `CRITICAL` or `RECOVERED`; see Metrics. |
| `machines[]` | One entry per machine: the same temperature, vibration and power values as the machine object, plus `wip` (batches being processed) and `queue_depth` (batches waiting) with their limits `max_wip` and `max_queue`. |
| `alarms` | The 10 newest alarms, newest first. |

## Alarms

An alarm has `id`, `severity` (`INFO`, `WARNING`, `CRITICAL`), `code`, `source` (machine, station or `PLANT-GRID`), `message` and the `tick` it was raised. The same `code` from the same `source` is raised at most once every 6 ticks.

| Code | Severity | Raised when |
|---|---|---|
| `MACHINE_OVERHEAT` | CRITICAL | A machine tripped offline from overheating. |
| `MACHINE_JAM` | CRITICAL | A machine tripped offline from a mechanical jam. |
| `POWER_FAULT` | CRITICAL | A machine tripped offline from a drive power fault. |
| `THERMAL_HIGH` | WARNING | A running machine is above its `temp_limit_c`. |
| `CAPACITY_EXCEEDED` | WARNING | A machine's input queue grew beyond `max_queue`. |
| `SKU_INCOMPATIBLE` | CRITICAL | A batch reached a machine that cannot process its SKU; the batch was scrapped. |
| `QC_REJECT` | WARNING | A batch failed quality inspection and was scrapped. |
| `POWER_BUDGET_EXCEEDED` | CRITICAL | Total plant draw went above the energy budget. |
| `MACHINE_REPAIRED` | INFO | A machine was returned to service through the repair endpoint. |

Failure modes: `overheat` (the thermal zone is above its limit and stays hot), `jam` (a mechanical transfer jam) and `power_fault` (drive bus undervoltage). A failed machine's input belt backs up and conveyors behind it become `jammed`.
