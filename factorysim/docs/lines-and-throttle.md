# Lines and feed throttle

Each production line has a **feed rate**: a multiplier on how fast new batches are released onto the line. The default is `1.0`. Lowering it is the main way to keep machines from being overloaded when work is rerouted.

## Line object

Lines appear in `GET /v1/factory/state` (`lines`) and in throttle responses.

```json
{
  "id": "LINE-A",
  "name": "Line A · Precision SMT",
  "feed_rate": 0.65,
  "active": true,
  "bottleneck": true,
  "throughput_upm": 4.8,
  "wip_count": 9
}
```

| Field | Meaning |
|---|---|
| `id`, `name` | `LINE-A` ("Line A · Precision SMT") or `LINE-B` ("Line B · Flexible Module"). |
| `feed_rate` | Current feed multiplier, 0.1 to 2.0. |
| `active` | Whether the line accepts new batches. |
| `bottleneck` | `true` if one of the line's machines is `FAILED` or its queue is full. |
| `throughput_upm` | The line's share of plant throughput, units per minute. |
| `wip_count` | Batches being processed or waiting at the line's machines. |

## Throttle a line

```http
POST /v1/factory/lines/LINE-A/throttle
X-API-Key: sk_test_factorysim_7d41c2e9
Idempotency-Key: 9e1b5f0a-c0a4-4d1e-97a8-8a8d1f3c2a77
Content-Type: application/json

{"feed_rate": 0.65}
```

| Body field | Required | Description |
|---|---|---|
| `feed_rate` | yes | Number from 0.1 to 2.0. Values outside that range return `422 validation_error`. |

Response: `{"line": {...}, "tick": n}`. An unknown line returns `404 unknown_line`.

The rate at which new batches are released onto a line is proportional to its `feed_rate` and to its share at `J1-INBOUND`. Setting `0.65` releases about 65% of the normal number of batches. A throttle takes effect for batches released after the call; batches already on the belts keep moving.

## When to throttle

Throttle both lines when a failure forces work to share fewer machines. A failed machine on one line pushes that line's work through a single machine on the other line, which then has to process its own line's work as well. Compare `queue_depth` with `max_queue` in `/v1/factory/telemetry` for the machines that receive diverted work. See Capacity and quality limits.
