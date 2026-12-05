"""Per-request context: version gate, auth, rate limiting, input readers, pagination, idempotency."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import Request

from simapp.api.errors import APIError, invalid_enum
from simapp.state import IdempotencyRecord, SimState
from simapp.timeutil import ist_day_start_utc, parse_filter_date

WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}


class IdempotentReplay(Exception):  # noqa: N818 - control flow, not an error
    """Raised to short-circuit a request whose Idempotency-Key was already processed."""

    def __init__(self, record: IdempotencyRecord) -> None:
        super().__init__("idempotent replay")
        self.record = record


# ---------------------------------------------------------------------- input readers
class QueryReader:
    """Strict query-parameter reader. Unknown parameters are rejected with the allowed list."""

    def __init__(self, ctx: Ctx, allowed: set[str]) -> None:
        self.ctx = ctx
        self.params = ctx.request.query_params
        self.allowed = allowed
        unknown = sorted({k for k in self.params.keys() if k not in allowed})
        if unknown:
            raise APIError(400, "unknown_parameter", f"Unknown query parameter(s): {', '.join(unknown)}.",
                           hint=f"Allowed parameters for this endpoint: {', '.join(sorted(allowed))}",
                           details={"unknown": unknown, "allowed": sorted(allowed)})

    def str(self, name: str) -> str | None:
        v = self.params.get(name)
        return v if v not in (None, "") else None

    def int(self, name: str, minimum: int | None = None) -> int | None:
        v = self.str(name)
        if v is None:
            return None
        try:
            n = int(v)
        except ValueError:
            raise APIError(400, "invalid_parameter", f"'{name}' must be an integer.", details={"parameter": name}) from None
        if minimum is not None and n < minimum:
            raise APIError(400, "invalid_parameter", f"'{name}' must be >= {minimum}.", details={"parameter": name})
        return n

    def bool(self, name: str) -> bool | None:
        v = self.str(name)
        if v is None:
            return None
        if v not in ("true", "false"):
            raise APIError(400, "invalid_parameter", f"'{name}' must be 'true' or 'false'.", details={"parameter": name})
        return v == "true"

    def date(self, name: str) -> date | None:
        v = self.str(name)
        if v is None:
            return None
        d = parse_filter_date(v)
        if d is None:
            raise APIError(400, "invalid_date_format", f"'{name}' has an invalid date '{v}'.",
                           hint="Dates in query parameters use DD-MM-YYYY (IST calendar date), e.g. 15-03-2026.",
                           details={"parameter": name})
        return d

    def date_range(self, frm: str, to: str) -> tuple[str | None, str | None]:
        """Inclusive IST date range -> half-open UTC timestamp bounds."""
        a, b = self.date(frm), self.date(to)
        if a and b and a > b:
            raise APIError(400, "invalid_date_range", f"'{frm}' is after '{to}'.")
        lo = ist_day_start_utc(a) if a else None
        hi = ist_day_start_utc(b + timedelta(days=1)) if b else None
        return lo, hi


class BodyReader:
    def __init__(self, data: dict[str, Any], allowed: set[str]) -> None:
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise APIError(400, "unknown_field", f"Unknown field(s) in request body: {', '.join(unknown)}.",
                           hint=f"Allowed fields: {', '.join(sorted(allowed))}",
                           details={"unknown": unknown, "allowed": sorted(allowed)})
        self.data = data

    def has(self, name: str) -> bool:
        return name in self.data and self.data[name] is not None

    def _missing(self, name: str) -> APIError:
        return APIError(422, "missing_field", f"'{name}' is required.", details={"field": name})

    def str(self, name: str, required: bool = False, min_len: int = 0, max_len: int = 500) -> str | None:
        if not self.has(name):
            if required:
                raise self._missing(name)
            return None
        v = self.data[name]
        if not isinstance(v, str):
            raise APIError(422, "invalid_field", f"'{name}' must be a string.", details={"field": name})
        v = v.strip()
        if len(v) < min_len or len(v) > max_len:
            raise APIError(422, "invalid_field", f"'{name}' must be {min_len}-{max_len} characters.",
                           details={"field": name})
        return v

    def int(self, name: str, required: bool = False, minimum: int | None = None,
            maximum: int | None = None, money: bool = False) -> int | None:
        if not self.has(name):
            if required:
                raise self._missing(name)
            return None
        v = self.data[name]
        if isinstance(v, bool) or not isinstance(v, int):
            msg = f"'{name}' must be an integer"
            raise APIError(422, "invalid_field", msg + (" number of paise." if money else "."),
                           hint="All monetary amounts are integers in paise (1 rupee = 100 paise)." if money else None,
                           details={"field": name})
        if minimum is not None and v < minimum:
            raise APIError(422, "invalid_field", f"'{name}' must be >= {minimum}.", details={"field": name})
        if maximum is not None and v > maximum:
            raise APIError(422, "invalid_field", f"'{name}' must be <= {maximum}.", details={"field": name})
        return v

    def bool(self, name: str, required: bool = False) -> bool | None:
        if not self.has(name):
            if required:
                raise self._missing(name)
            return None
        v = self.data[name]
        if not isinstance(v, bool):
            raise APIError(422, "invalid_field", f"'{name}' must be true or false.", details={"field": name})
        return v

    def enum(self, name: str, allowed: list[str], required: bool = False) -> str | None:
        v = self.str(name, required=required)
        if v is None:
            return None
        if v not in allowed:
            raise invalid_enum(name, v, allowed)
        return v

    def date(self, name: str, required: bool = False) -> date | None:
        v = self.str(name, required=required)
        if v is None:
            return None
        d = parse_filter_date(v)
        if d is None:
            raise APIError(422, "invalid_date_format", f"'{name}' has an invalid date '{v}'.",
                           hint="Dates you send use DD-MM-YYYY, e.g. 15-03-2026.", details={"field": name})
        return d


# ---------------------------------------------------------------------- SQL helpers
class Where:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.params: list[Any] = []

    def add(self, clause: str, *params: Any) -> Where:
        self.parts.append(clause)
        self.params.extend(params)
        return self

    def eq(self, col: str, value: Any) -> Where:
        if value is not None:
            self.add(f"{col} = ?", value)
        return self

    def sql(self) -> str:
        return (" WHERE " + " AND ".join(self.parts)) if self.parts else ""


def _encode_cursor(values: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(values).encode()).decode().rstrip("=")


def _decode_cursor(cursor: str, n: int) -> list[Any]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if not isinstance(values, list) or len(values) != n:
            raise ValueError
        return values
    except Exception:
        raise APIError(400, "invalid_cursor", "The cursor is malformed or belongs to a different endpoint.",
                       hint="Pass the exact `next_cursor` value from the previous response.") from None


# ---------------------------------------------------------------------- context
@dataclass
class Ctx:
    request: Request
    state: SimState
    version: str

    @property
    def conn(self):
        return self.state.conn

    @property
    def cfg(self):
        return self.state.config

    def now(self) -> str:
        return self.state.now_iso()

    def query(self, allowed: set[str]) -> QueryReader:
        return QueryReader(self, allowed)

    async def body(self, allowed: set[str]) -> BodyReader:
        raw = await self.request.body()
        if not raw.strip():
            data: Any = {}
        else:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                raise APIError(400, "invalid_json", "Request body is not valid JSON.",
                               hint="Send a JSON object with Content-Type: application/json.") from None
        if not isinstance(data, dict):
            raise APIError(400, "invalid_json", "Request body must be a JSON object.")
        self._check_replay(data)  # replay before business validation, like real idempotent APIs
        return BodyReader(data, allowed)

    # ---------------------------------------------------------- pagination
    def cursor_page(self, q: QueryReader, select_sql: str, where: Where, key_cols: tuple[str, ...],
                    mapper: Callable[[Any], dict]) -> dict:
        limit = q.int("limit", minimum=1) or self.cfg.page_size_default
        limit = min(limit, self.cfg.page_size_max)  # silently clamped
        cursor = q.str("cursor")
        w = Where()
        w.parts, w.params = list(where.parts), list(where.params)
        if cursor:
            values = _decode_cursor(cursor, len(key_cols))
            if len(key_cols) == 1:
                w.add(f"{key_cols[0]} > ?", values[0])
            else:
                w.add(f"({', '.join(key_cols)}) > ({', '.join('?' for _ in key_cols)})", *values)
        sql = f"{select_sql}{w.sql()} ORDER BY {', '.join(key_cols)} LIMIT ?"
        rows = self.conn.execute(sql, [*w.params, limit + 1]).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = _encode_cursor([rows[-1][c.split('.')[-1]] for c in key_cols]) if has_more and rows else None
        return {"data": [mapper(r) for r in rows], "has_more": has_more, "next_cursor": next_cursor}

    def page_page(self, q: QueryReader, table_sql: str, where: Where, order_by: str,
                  mapper: Callable[[Any], dict]) -> dict:
        page = q.int("page", minimum=1) or 1
        per_page = min(q.int("per_page", minimum=1) or self.cfg.page_size_default, self.cfg.page_size_max)
        total = self.conn.execute(f"SELECT COUNT(*) AS n FROM {table_sql}{where.sql()}", where.params).fetchone()["n"]  # nosec B608  # table/where SQL comes from code; values are bound
        rows = self.conn.execute(
            f"SELECT * FROM {table_sql}{where.sql()} ORDER BY {order_by} LIMIT ? OFFSET ?",  # nosec B608  # table/order SQL comes from code; values are bound
            [*where.params, per_page, (page - 1) * per_page],
        ).fetchall()
        return {"items": [mapper(r) for r in rows], "page": page, "per_page": per_page,
                "total_items": total, "total_pages": max(1, math.ceil(total / per_page))}

    # ---------------------------------------------------------- idempotency + flaky commits
    def _idem_identity(self, body: dict) -> tuple[str | None, str, str]:
        key = self.request.headers.get("Idempotency-Key")
        route = f"{self.request.method} {self.request.url.path}"
        body_hash = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        return key, route, body_hash

    def _check_replay(self, body: dict) -> None:
        key, route, body_hash = self._idem_identity(body)
        rec = self.state.idempotency.get(key) if key else None
        if rec is None:
            return
        if rec.route != route or rec.body_hash != body_hash:
            raise APIError(422, "idempotency_key_reused",
                           "This Idempotency-Key was already used with a different request.",
                           hint="Generate a new unique key for every distinct operation.")
        self.state.stats["idempotent_replays"] += 1
        raise IdempotentReplay(rec)

    def run_idempotent(self, body: dict, action: Callable[[], tuple[int, dict]], flaky_kind: str | None = None):
        """Execute a creating write with Idempotency-Key semantics and the flaky-commit trap."""
        from fastapi.responses import JSONResponse

        key, route, body_hash = self._idem_identity(body)
        self._check_replay(body)
        status, payload = action()
        self.conn.commit()
        if key:
            self.state.idempotency[key] = IdempotencyRecord(route, body_hash, status, payload)
        if flaky_kind and self.cfg.traps.flaky_commit:
            self.state.flaky_counts[flaky_kind] += 1
            if self.state.flaky_counts[flaky_kind] % self.cfg.flaky_commit_every == 0:
                self.state.stats["flaky_503"] += 1
                raise APIError(503, "upstream_timeout",
                               "The payment/ledger service did not acknowledge in time. The operation may or may "
                               "not have been applied.",
                               hint="Retry with the same Idempotency-Key to get the original result safely.")
        return JSONResponse(payload, status_code=status)


def _resolve_version(request: Request, state: SimState) -> str:
    seg = request.url.path.split("/")[1]
    live = state.config.version
    if seg == live:
        return seg
    if seg == "v1" and live == "v2":
        raise APIError(410, "api_version_retired", "API v1 has been retired.",
                       hint="Use the /v2 endpoints. See the 'Migrating to v2' guide and the changelog.")
    raise APIError(404, "version_not_available", f"API {seg} is not available.",
                   hint=f"The current API version is /{live}.")


async def public_ctx(request: Request) -> Ctx:
    state: SimState = request.app.state.sim
    return Ctx(request=request, state=state, version=_resolve_version(request, state))


async def api_ctx(request: Request) -> Ctx:
    """Authenticated context: version gate, bearer token accounting and write rate limiting."""
    state: SimState = request.app.state.sim
    version = _resolve_version(request, state)
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise APIError(401, "missing_token", "Missing bearer token.",
                       hint=f"Get an access token from POST /{version}/auth/token and send "
                            "'Authorization: Bearer <access_token>'.")
    token = auth[len("Bearer "):].strip()
    info = state.tokens.get(token)
    if info is None or info.version != version:
        raise APIError(401, "invalid_token", "The access token is not valid.",
                       hint=f"Request a new token from POST /{version}/auth/token.")
    if state.config.traps.auth_expiry:
        if info.remaining <= 0:
            state.stats["expired_token_hits"] += 1
            raise APIError(401, "token_expired", "The access token has expired.",
                           hint=f"Exchange your refresh_token at POST /{version}/auth/refresh for a new access token.")
        info.remaining -= 1
        request.state.token_remaining = info.remaining

    if request.method in WRITE_METHODS and state.config.traps.rate_limit:
        now = time.monotonic()
        window = state.config.rate_limit_window_s
        while state.write_times and now - state.write_times[0] >= window:
            state.write_times.popleft()
        if len(state.write_times) >= state.config.rate_limit_writes:
            wait = window - (now - state.write_times[0])
            state.stats["rate_limited"] += 1
            raise APIError(429, "rate_limited", "Too many write requests.",
                           hint="Wait for the number of seconds in the Retry-After header, then retry.",
                           details={"retry_after_ms": max(1, int(wait * 1000))},
                           headers={"Retry-After": str(max(1, math.ceil(wait)))})
        state.write_times.append(now)
    return Ctx(request=request, state=state, version=version)
