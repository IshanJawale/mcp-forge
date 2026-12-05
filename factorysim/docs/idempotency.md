# Idempotency

Every `POST` request needs an `Idempotency-Key` header. It lets you retry a write safely after a timeout or a lost response without applying it twice.

```http
POST /v1/factory/lines/LINE-A/throttle
X-API-Key: sk_test_factorysim_7d41c2e9
Idempotency-Key: 6f1c2f0e-1d0b-4c19-9a38-0d6f5a4f7a11
Content-Type: application/json

{"feed_rate": 0.65}
```

## Rules

- The key is any string of 1 to 255 characters. Use a fresh random value (for example a UUID) for each new write.
- Without the header the request is rejected with `400 idempotency_key_required` and nothing happens.
- If you send the **same key with the same request** (same method, path and JSON body) again, the plant does not apply it a second time. You get the original response again, with the extra response header `Idempotent-Replay: true`, and the plant clock does not move.
- If you send the **same key with a different request** (different path or different body) you get `409 idempotency_conflict` and nothing happens.
- Only successful writes are remembered. A request that failed (`4xx`) can be retried with the same key once you have fixed the problem.
- Reuse the key when you retry the same write. Generate a new key when you want to make a new change, even if the body is identical: sending the same body under a new key is a second, separate write.
- Keys are remembered until the plant is reset.

## Which requests need it

| Endpoint | Idempotency-Key |
|---|---|
| `POST /v1/factory/junctions/{id}/route` | required |
| `POST /v1/factory/lines/{id}/throttle` | required |
| `POST /v1/factory/batches/{id}/reroute` | required |
| `POST /v1/factory/machines/{id}/repair` | required |
| every `GET` | not used |

## Why it matters here

Every successful write advances the plant by a tick (see Clock and writes). Repeating a write under a new key therefore also advances the plant again, while a replay with the same key does not. Rerouting a batch twice under different keys is not harmless: the second call acts on wherever the batch is by then.
