# Changelog

## v2.0 (announced; rollout at short notice)

Breaking changes. See [Migrating to v2](migration-v2.md).

- **Auth:** `POST /v2/auth/token` takes a JSON body `{"client_id": ..., "api_key": ...}`. The
  `X-API-Key` header is no longer accepted.
- **Tokens are version-bound:** v1 tokens are rejected by v2 endpoints.
- **Orders:** delivery fields are grouped under a `delivery` object:
  `delivery.promised_date`, `delivery.delivered_at`, `delivery.delay_days`. The top-level fields
  are removed. Query filters are unchanged.
- **Refunds:** `reason` is renamed `reason_code`, both in the refund object and in
  `POST /refunds`. The `GET /refunds` filter is also renamed `reason_code`.
- **v1 retirement:** when v2 goes live, every `/v1` endpoint returns `410 api_version_retired`.

## v1.4 (2026-02-02)

- **Renamed** the order field `delay_days` to `delivery_delay_days`, and the list filter
  `min_delay_days` to `min_delivery_delay_days`, for consistency with the delivery fields. The old
  names are no longer accepted (`400 unknown_parameter`). *Some reference pages may still show the
  old names while documentation is being updated.*
- Added `GET /orders?product_id=` to list orders that contain a product.
- Added `X-Token-Requests-Remaining` response header.

## v1.3 (2025-12-10)

- `POST /tickets/batch-update` limit reduced from 50 to **25** updates per request, to reduce lock
  contention. Larger batches return `422 batch_too_large`.
- Ticket objects now include `legal_hold`.
- Return rejections now require a `note` (minimum 5 characters).

## v1.2 (2025-10-20)

- Added `POST /inventory/transfers` and `GET /inventory/transfers`.
- `POST /refunds` and `POST /inventory/transfers` may return `503 upstream_timeout` when the
  ledger is slow. Use `Idempotency-Key`.
- Added COD refund rule: COD orders can only be refunded to `WALLET`.

## v1.1 (2025-08-01)

- Added wallet endpoints.
- Write rate limit set to 5 requests per 2 seconds.
- Unknown query parameters are now rejected with `400 unknown_parameter` instead of being
  ignored.

## v1.0 (2025-06-01)

- Initial partner API release.
