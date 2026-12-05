# Conveyors

Belts carry batches between machines and stations. Each belt has a fixed `capacity`; when the machine at the end of a belt cannot take the next batch, batches stop at the exit, the belt becomes `jammed` and the belts and machines behind it back up.

```http
GET /v1/factory/conveyors?jammed=true
X-API-Key: sk_test_factorysim_7d41c2e9
```

| Query parameter | Description |
|---|---|
| `jammed` | `true` or `false`. Any other value returns `422 validation_error`. |

Response: `{"data": [conveyor, ...]}`; there are 12 belts and the list is not paginated.

```json
{
  "id": "C-A2",
  "from_node": "M1-SMT-A",
  "to_node": "M2-REFLOW-A",
  "line_id": "LINE-A",
  "speed": 0.34,
  "capacity": 5,
  "jammed": true,
  "active_route": true,
  "batch_ids": ["B-128", "B-130", "B-132", "B-134", "B-136"]
}
```

| Field | Meaning |
|---|---|
| `id` | Belt id. |
| `from_node`, `to_node` | Upstream and downstream node (machine, junction or station). For `C-X12` and `C-X23`, `to_node` is the machine the crossover currently feeds. |
| `line_id` | `LINE-A`, `LINE-B`, `XOVER` (crossover belts) or `QC` (belts to and from quality control). |
| `speed` | Fraction of the belt travelled per tick. |
| `capacity` | Maximum number of batches on the belt. |
| `jammed` | `true` if a batch is waiting at the belt exit this tick. |
| `active_route` | Whether the belt is in use. Crossover belts are inactive until a junction diverts onto them. |
| `batch_ids` | Batches on the belt. |

## The belts

| Belt | From to | Capacity |
|---|---|---|
| `C-A1`..`C-A4` | `J1-INBOUND` to `M1-SMT-A` to `M2-REFLOW-A` to `M3-AOI-A` to `J4-QC-MERGE` | 5 |
| `C-B1`..`C-B4` | `J1-INBOUND` to `M4-SMT-B` to `M5-PRESS-B` to `M6-TEST-B` to `J4-QC-MERGE` | 5 |
| `C-X12` | `J2-XOVER-1` crossover between stage 1 and stage 2 | 6 |
| `C-X23` | `J3-XOVER-2` crossover between stage 2 and stage 3 | 6 |
| `C-QC-IN` | `J4-QC-MERGE` to `QC-1` | 6 |
| `C-QC-OUT` | `QC-1` to `FINISHED-GOODS` | 8 |

A jammed belt directly in front of a failed machine is the first visible sign of a machine failure (for example `C-A2` in front of a failed `M2-REFLOW-A`).
