# Versioning

The API version is the first path segment: `/v1/...`, `/v2/...`.

## Policy

- Only **one** version is live at a time in each environment.
- When a new major version goes live, the previous version is **retired**. All of its endpoints,
  including `/auth/token`, then return:

```json
{"error": {"code": "api_version_retired", "message": "API v1 has been retired.",
  "hint": "Use the /v2 endpoints. See the 'Migrating to v2' guide and the changelog."}}
```

- Requesting a version that is not live yet returns `404 version_not_available`, with the current
  version in the hint.
- Access tokens are **bound to the version that issued them**. After a version switch, get a new
  token from the new version's `/auth/token`.
- `GET /` (no version) returns `{"name": "ShopSim API", "current_version": "v1"}`. Use it to find
  the live version.

## Versions

| Version | Status |
|---|---|
| v1 | Current |
| v2 | Announced. Rollout may happen at short notice; see the [changelog](changelog.md) and [migration guide](migration-v2.md) |

Minor, backward-compatible changes (new endpoints, new optional fields) ship within a version and
are listed in the [changelog](changelog.md). Field renames are breaking changes, but they have
sometimes shipped in minor releases as well. Check the changelog.
