# Authentication

Every endpoint under `/v1/factory/` requires an API key in the `X-API-Key` header. There are no tokens to obtain or refresh: the same key is valid for every request. `GET /health` needs no key.

```http
GET /v1/factory/metrics
X-API-Key: sk_test_factorysim_7d41c2e9
```

The key above is the sandbox credential of the training plant. Send it on **every** request, including the write requests described on the Idempotency page.

## Failure

A missing or wrong key returns `401` with the standard error envelope:

```json
{"error": {"code": "invalid_api_key", "message": "missing or invalid X-API-Key header"}}
```

A request with an invalid key is rejected before anything else is checked, and it never changes the plant.

## Notes

- Header names are case-insensitive; the key value is case-sensitive.
- The key is not accepted as a query parameter.
- Unknown paths under `/v1/factory/` also require the key; without it you get `401`, with it you get `404 not_found`.
