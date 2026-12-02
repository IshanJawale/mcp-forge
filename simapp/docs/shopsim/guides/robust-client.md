# Building a robust client

A checklist for integrations that run unattended.

## Authentication
- [ ] Get tokens once and reuse them. Don't request a new token per call.
- [ ] On `401 token_expired`, refresh with the **latest** refresh token, then retry the request.
- [ ] If refreshing fails (`refresh_token_reused` / `invalid_refresh_token`), request a new pair.

## Reading
- [ ] Follow pagination to the end (`has_more` / `next_cursor`, or `page` up to `total_pages`).
- [ ] Use `limit=50` (or `per_page=50`) to cut down the number of requests.
- [ ] Send enum filter values in UPPER_CASE.
- [ ] Send dates as `DD-MM-YYYY`. Treat IST as the business calendar.
- [ ] Never assume an empty list means "nothing exists" without checking your filter values.

## Writing
- [ ] Amounts in integer paise.
- [ ] `Idempotency-Key` on every create. Same key for retries, new key for new operations.
- [ ] On `503 upstream_timeout`: retry with the same key.
- [ ] On `429`: sleep `Retry-After` (or `details.retry_after_ms`), then retry.
- [ ] Don't retry other `4xx` errors. Read `error.hint` and fix the request.
- [ ] For batch endpoints, check per-item results (`207`).

## Operating
- [ ] Log `X-Request-Id` for each write.
- [ ] Make jobs re-runnable: before you create anything, check whether it already exists (for
      example, an existing refund).
- [ ] Watch the [changelog](../changelog.md): field names change between releases.
