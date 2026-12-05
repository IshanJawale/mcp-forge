# Clock, rate and writes

## The plant clock

The plant runs on a discrete clock measured in **ticks**. One tick is 15 simulated seconds (4 ticks per minute). The current tick is returned as `tick` in `/v1/factory/state`, `/v1/factory/telemetry` and in every write response. The plant does not run on wall-clock time: if you send no requests, nothing happens.

## Reads do not move time

`GET` requests never advance the clock. You can read the plant as often as you like and it will look the same until something is written. There is no rate limit on reads.

## Every successful write that changes the plant advances it by one tick

Each successful `POST` applies its change and then lets the plant run for **one tick** before the response is returned. Consequences:

- The effect of a routing change shows up in the plant state after the write: the response already contains one tick of its consequences.
- A recovery that needs five writes takes five ticks. Batches keep moving, queues keep filling and machines keep heating while you work, so order your writes by urgency.
- A failed write (any `4xx` or `5xx`) does not advance the plant.
- A replayed write (same `Idempotency-Key`, see Idempotency) does not advance the plant either.
- A write that changes nothing (for example setting a line to the feed rate it already has) is a no-op: it succeeds, returns the current state and does not advance the plant. Re-applying a recovery that is already in place therefore leaves the plant exactly as it was.

```json
{"line": {"id": "LINE-A", "feed_rate": 0.65, "...": "..."}, "tick": 13}
```

The `tick` in a write response is the tick after the write, so two consecutive writes return consecutive ticks.

## Ticks and throughput

Throughput figures (`throughput_upm`) are averaged over the last 10 ticks, so they react to a change over several ticks rather than instantly. After a change, give the plant some ticks before judging the result. Reads do not advance time, so to let the plant run you have to make writes; a plant that is left alone between your requests does not advance.

## What is not on the clock

Machine temperatures, power draw and conveyor positions are all functions of ticks. There is no per-request rate limit and no `429` response.
