# Authentication

Every endpoint except `/auth/*` needs a bearer access token:

```http
Authorization: Bearer <access_token>
```

## Getting a token pair (v1)

```http
POST /v1/auth/token
X-API-Key: <your API key>
```

Response `200`:

| Field | Type | Description |
|---|---|---|
| `access_token` | string | Send this in the `Authorization` header |
| `refresh_token` | string | Single-use token to get a new pair |
| `token_type` | string | Always `Bearer` |
| `expires_after_requests` | integer | Number of authenticated requests the access token is valid for |

> v2 changes how tokens are requested. See [Migrating to v2](migration-v2.md).

## Token lifetime

Access tokens are **short-lived**: they expire after a fixed number of authenticated API requests
(currently 50), not after a period of time. Each authenticated response includes this header:

```
X-Token-Requests-Remaining: 12
```

Once a token expires, requests fail with:

```json
{"error": {"code": "token_expired", "message": "The access token has expired.", "hint": "Exchange your refresh_token at POST /v1/auth/refresh for a new access token.", "request_id": "req_0000412"}}
```

Expired requests are **not executed**, so it is safe to refresh and send them again.

## Refreshing

```http
POST /v1/auth/refresh
Content-Type: application/json

{"refresh_token": "rt_81cc..."}
```

The response is a new token pair, in the same shape as `/auth/token`.

- Refresh tokens are **single-use**. Reusing one returns `401 refresh_token_reused`. Always store
  the `refresh_token` from the latest response.
- If the refresh token is lost or invalid, request a new pair from `/auth/token` with your API key.

## Auth error codes

| Status | Code | Meaning |
|---|---|---|
| 401 | `missing_api_key` | `X-API-Key` header is missing on `/auth/token` |
| 401 | `invalid_api_key` | Wrong API key |
| 401 | `missing_token` | No `Authorization: Bearer` header |
| 401 | `invalid_token` | Token unknown, or issued for a different API version |
| 401 | `token_expired` | Access token used up; refresh it |
| 401 | `invalid_refresh_token` | Refresh token unknown |
| 401 | `refresh_token_reused` | Refresh token already used |

## Recommended client behaviour

1. Get a token pair once at start-up.
2. On `401 token_expired`, call `/auth/refresh` with the latest refresh token, then retry the
   original request **once**.
3. If refreshing fails, get a new pair from `/auth/token`.
4. Never write tokens or API keys to logs.
