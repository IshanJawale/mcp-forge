# Junctions and routing

Junctions decide where batches go. `J1-INBOUND` splits new work between the lines, `J2-XOVER-1` and `J3-XOVER-2` can move batches across to the other line through the crossover belts `C-X12` and `C-X23`, and `J4-QC-MERGE` merges both lines into quality control.

## List junctions

```http
GET /v1/factory/junctions
X-API-Key: sk_test_factorysim_7d41c2e9
```

Response: `{"data": [junction, ...]}` with four junctions.

```json
{
  "id": "J2-XOVER-1",
  "name": "Stage 1→2 Crossover",
  "kind": "crossover",
  "line_a_share": 0.5,
  "divert_a_to_b": false,
  "divert_b_to_a": false,
  "return_a_ratio": 0.0,
  "return_b_ratio": 0.0
}
```

| Field | Meaning |
|---|---|
| `id`, `name` | Identity. |
| `kind` | `split` (`J1-INBOUND`), `crossover` (`J2-XOVER-1`, `J3-XOVER-2`) or `merge` (`J4-QC-MERGE`). |
| `line_a_share` | Share (0 to 1) of new work sent to `LINE-A`; `LINE-B` gets the rest. Only used by `J1-INBOUND`. |
| `divert_a_to_b` | Divert Line A batches over the crossover to Line B. |
| `divert_b_to_a` | Divert Line B batches over the crossover to Line A. |
| `return_a_ratio`, `return_b_ratio` | Share (0 to 1) of diverted batches that go back to the stage 3 machine of their origin line (`M3-AOI-A` for Line A, `M6-TEST-B` for Line B). Only used at `J3-XOVER-2`. A value of 0.5 or more sends diverted batches back to their origin line. |

## Set a route

```http
POST /v1/factory/junctions/J2-XOVER-1/route
X-API-Key: sk_test_factorysim_7d41c2e9
Idempotency-Key: 4c2b7cde-8a52-4a9d-b0b7-3b6f0f2f6c01
Content-Type: application/json

{"divert_a_to_b": true}
```

All body fields are optional but at least one is required; only the fields you send change.

| Body field | Type | Junctions that accept it |
|---|---|---|
| `line_a_share` | number 0 to 1 | `J1-INBOUND` |
| `divert_a_to_b`, `divert_b_to_a` | boolean | `J2-XOVER-1`, `J3-XOVER-2` |
| `return_a_ratio`, `return_b_ratio` | number 0 to 1 | `J2-XOVER-1`, `J3-XOVER-2` |

`J4-QC-MERGE` has no settable options. Sending a field a junction does not support returns `422 unsupported_junction_option`; an unknown junction id returns `404 unknown_junction`. Response:

```json
{"junction": {"id": "J2-XOVER-1", "divert_a_to_b": true, "...": "..."}, "tick": 14}
```

## How crossovers work

- **Stage 1 to stage 2 (`J2-XOVER-1`).** With `divert_a_to_b`, batches travelling on Line A between `M1-SMT-A` and `M2-REFLOW-A` move onto `C-X12` and are processed at stage 2 by `M5-PRESS-B` instead. With `divert_b_to_a`, Line B batches between `M4-SMT-B` and `M5-PRESS-B` move onto `C-X12` and go to `M2-REFLOW-A`.
- **Stage 2 to stage 3 (`J3-XOVER-2`).** With `divert_b_to_a`, batches leaving `M5-PRESS-B` on Line B can move onto `C-X23` and go to `M3-AOI-A` for stage 3. With `divert_a_to_b`, batches leaving `M2-REFLOW-A` can go to `M6-TEST-B`.
- **Returning.** A batch that was diverted at stage 2 has to finish stage 3 somewhere. Setting the return ratio of the origin line to 1.0 at `J3-XOVER-2` (for example `return_a_ratio: 1.0` together with `divert_b_to_a: true` when Line A work was diverted to Line B) sends diverted batches back to the stage 3 machine of their origin line. Without it they stay on the other line's stage 3 machine, which also has to handle that line's own work.
- A crossover belt only accepts a batch when the machine it feeds has room: `queue` shorter than `max_queue - 1`.
- A diversion applies to batches that are on the belt when the junction is set and to all batches created afterwards. Batches already inside a machine are not moved.
- Crossovers move work; they do not add capacity. Check the Capacity and quality limits page before diverting a line's full flow onto the other line.

## Move a single batch

To move one stranded batch instead of a whole flow, use `POST /v1/factory/batches/{batch_id}/reroute` (see Batches).
