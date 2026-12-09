"""FactorySim public (agent-facing) API: `/health` and `/v1/factory/*`.

Read endpoints never move the plant clock. Every successful write requires an `Idempotency-Key`
and advances the plant by `ticks_per_write` ticks. Errors use one envelope:
`{"error": {"code", "message"}}`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import secrets
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from factorysim.api import BatchRerouteRequest, JunctionRouteRequest, LineThrottleRequest
from factorysim.config import API_KEY
from factorysim.engine import FactorySimError
from factorysim.state import FactoryState, StoredResponse, strip_ui

PREFIX = "/v1/factory"
MAX_PAGE = 50
DEFAULT_PAGE = 20
_J1_FIELDS = {"line_a_share"}
_CROSSOVER_FIELDS = {"divert_a_to_b", "divert_b_to_a", "return_a_ratio", "return_b_ratio"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def error_response(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


# ---------------------------------------------------------------------- pure helpers
def encode_cursor(seq: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"after": seq}).encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        after = json.loads(raw)["after"]
        if isinstance(after, int) and not isinstance(after, bool) and after >= 0:
            return after
    except (binascii.Error, ValueError, KeyError, TypeError):
        pass
    raise ApiError(400, "invalid_cursor", "cursor is not a value returned by this API")


def batch_seq(batch_id: str) -> int:
    return int(batch_id.rsplit("-", 1)[1])


def paginate_batches(batches: list[dict[str, Any]], limit: int, cursor: str | None) -> dict[str, Any]:
    ordered = sorted(batches, key=lambda b: batch_seq(b["id"]))
    if cursor is not None:
        after = decode_cursor(cursor)
        ordered = [b for b in ordered if batch_seq(b["id"]) > after]
    page = ordered[:limit]
    has_more = len(ordered) > limit
    return {"data": page, "has_more": has_more, "next_cursor": encode_cursor(batch_seq(page[-1]["id"])) if has_more else None}


def request_fingerprint(method: str, path: str, body: Any) -> str:
    canonical = json.dumps([method, path, body], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_limit(raw: str | None) -> int:
    if raw is None:
        return DEFAULT_PAGE
    try:
        limit = int(raw)
    except ValueError:
        limit = 0
    if limit < 1:
        raise ApiError(422, "validation_error", "limit must be a positive integer")
    return min(limit, MAX_PAGE)  # larger values are reduced, as documented


def validate(model: type[BaseModel], body: Any) -> Any:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "body"
        raise ApiError(422, "validation_error", f"{where}: {first['msg']}") from None


# ---------------------------------------------------------------------- app
def create_app(state: FactoryState) -> FastAPI:
    app = FastAPI(title="FactorySim API", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None)

    def bump(name: str) -> None:
        state.stats[name] += 1

    # ------------------------------------------------------------ errors
    @app.exception_handler(ApiError)
    async def _api_error(_r: Request, exc: ApiError) -> JSONResponse:
        with state.lock:
            bump("error_responses")
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(FactorySimError)
    async def _domain_error(_r: Request, exc: FactorySimError) -> JSONResponse:
        with state.lock:
            bump("error_responses")
        return error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_r: Request, exc: StarletteHTTPException) -> JSONResponse:
        with state.lock:
            bump("error_responses")
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, "no such endpoint" if exc.status_code == 404 else str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(_r: Request, exc: RequestValidationError) -> JSONResponse:
        with state.lock:
            bump("error_responses")
        return error_response(422, "validation_error", str(exc.errors()[0]["msg"]))

    @app.exception_handler(Exception)
    async def _unexpected(_r: Request, exc: Exception) -> JSONResponse:
        return error_response(500, "internal_error", f"{type(exc).__name__}")

    # ------------------------------------------------------------ auth + counters
    @app.middleware("http")
    async def _guard(request: Request, call_next: Callable[[Request], Any]) -> Any:
        if not request.url.path.startswith(PREFIX + "/"):
            return await call_next(request)
        with state.lock:
            state.request_seq += 1
            key = request.headers.get("x-api-key") or ""
            if not secrets.compare_digest(key.encode(), API_KEY.encode()):
                bump("auth_failures")
                bump("error_responses")
                return error_response(401, "invalid_api_key", "missing or invalid X-API-Key header")
            bump("reads" if request.method == "GET" else "writes")
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok"}

    # ------------------------------------------------------------ reads
    def snap() -> dict[str, Any]:
        return state.snapshot()

    @app.get(PREFIX + "/state")
    async def get_state() -> dict[str, Any]:
        with state.lock:
            s = snap()
        batches = s.pop("batches")
        for hidden in ("seed", "scenario", "audit"):
            s.pop(hidden)
        s["batch_count"] = len(batches)
        return s

    @app.get(PREFIX + "/machines")
    async def list_machines(request: Request) -> dict[str, Any]:
        q = request.query_params
        with state.lock:
            machines = snap()["machines"]
        return {"data": [m for m in machines
                         if (q.get("line_id") is None or m["line_id"] == q["line_id"])
                         and (q.get("status") is None or m["status"] == q["status"])]}

    @app.get(PREFIX + "/machines/{machine_id}")
    async def get_machine(machine_id: str) -> dict[str, Any]:
        with state.lock:
            for m in snap()["machines"]:
                if m["id"] == machine_id:
                    return m
        raise ApiError(404, "unknown_machine", f"Unknown machine {machine_id}")

    @app.get(PREFIX + "/telemetry")
    async def get_telemetry(request: Request) -> dict[str, Any]:
        wanted = request.query_params.get("machine_id")
        with state.lock:
            s = snap()
        items = [{
            "machine_id": m["id"], "line_id": m["line_id"], "status": m["status"],
            "failure_mode": m["failure_mode"], "failure_reason": m["failure_reason"],
            "temperature_c": m["temperature_c"], "temp_limit_c": m["temp_limit_c"],
            "vibration_mm_s": m["vibration_mm_s"], "power_kw": m["power_kw"],
            "wip": len(m["active_batches"]), "max_wip": m["max_wip"],
            "queue_depth": len(m["queue"]), "max_queue": m["max_queue"],
        } for m in s["machines"] if wanted is None or m["id"] == wanted]
        if wanted is not None and not items:
            raise ApiError(404, "unknown_machine", f"Unknown machine {wanted}")
        return {"tick": s["tick"], "factory_status": s["metrics"]["factory_status"], "machines": items,
                "alarms": s["alarms"][:10]}

    @app.get(PREFIX + "/conveyors")
    async def list_conveyors(request: Request) -> dict[str, Any]:
        jammed = request.query_params.get("jammed")
        if jammed not in (None, "true", "false"):
            raise ApiError(422, "validation_error", "jammed must be true or false")
        with state.lock:
            belts = snap()["conveyors"]
        return {"data": [c for c in belts if jammed is None or c["jammed"] == (jammed == "true")]}

    @app.get(PREFIX + "/junctions")
    async def list_junctions() -> dict[str, Any]:
        with state.lock:
            return {"data": snap()["junctions"]}

    @app.get(PREFIX + "/batches")
    async def list_batches(request: Request) -> dict[str, Any]:
        q = request.query_params
        limit = parse_limit(q.get("limit"))
        with state.lock:
            batches = snap()["batches"]
        batches = [b for b in batches
                   if (q.get("status") is None or b["status"] == q["status"])
                   and (q.get("location_id") is None or b["location_id"] == q["location_id"])
                   and (q.get("sku") is None or b["sku"] == q["sku"])
                   and (q.get("line_id") is None or b["target_line"] == q["line_id"])]
        return paginate_batches(batches, limit, q.get("cursor"))

    @app.get(PREFIX + "/inventory")
    async def get_inventory() -> dict[str, Any]:
        with state.lock:
            return snap()["inventory"]

    @app.get(PREFIX + "/qc")
    async def get_qc() -> dict[str, Any]:
        with state.lock:
            return snap()["qc"]

    @app.get(PREFIX + "/metrics")
    async def get_metrics() -> dict[str, Any]:
        with state.lock:
            return snap()["metrics"]

    # ------------------------------------------------------------ writes
    async def write(request: Request, apply: Callable[[Any], Callable[[], dict[str, Any]]],
                    model: type[BaseModel] | None = None) -> JSONResponse:
        """Idempotent write: apply the change, advance the clock if it changed anything, store the response."""
        key = request.headers.get("idempotency-key")
        if not key or len(key) > 255:
            raise ApiError(400, "idempotency_key_required",
                           "POST requests need an Idempotency-Key header (1-255 characters)")
        raw = await request.body()
        try:
            body = json.loads(raw) if raw.strip() else {}
        except ValueError:
            raise ApiError(400, "invalid_json", "request body is not valid JSON") from None
        if not isinstance(body, dict):
            raise ApiError(422, "validation_error", "request body must be a JSON object")
        fingerprint = request_fingerprint(request.method, request.url.path, body)
        with state.lock:
            stored = state.idempotency.get(key)
            if stored is not None:
                if stored.fingerprint != fingerprint:
                    raise ApiError(409, "idempotency_conflict",
                                   "this Idempotency-Key was already used with a different request")
                bump("writes_replayed")
                return JSONResponse(stored.body, status_code=stored.status, headers={"Idempotent-Replay": "true"})
            payload = validate(model, body) if model is not None else None
            before = state.engine.snapshot().model_dump_json()
            render = apply(payload)
            if state.engine.snapshot().model_dump_json() != before:  # a write that changes nothing is a no-op:
                state.advance(state.config.ticks_per_write)            # the plant does not run on it
                state.writes += 1
            result = render()
            state.idempotency[key] = StoredResponse(fingerprint, 200, result)
        return JSONResponse(result)

    def machine_view(machine_id: str) -> dict[str, Any]:
        return strip_ui(state.engine.machines[machine_id].model_dump(mode="json"))

    @app.post(PREFIX + "/junctions/{junction_id}/route")
    async def route_junction(junction_id: str, request: Request) -> JSONResponse:
        def apply(req: JunctionRouteRequest) -> Callable[[], dict[str, Any]]:
            given = req.model_fields_set
            if junction_id not in state.engine.junctions:
                raise FactorySimError("unknown_junction", f"Unknown junction {junction_id}", 404)
            if not given:
                raise ApiError(422, "validation_error", "give at least one routing field")
            allowed = _J1_FIELDS if junction_id == "J1-INBOUND" else (
                _CROSSOVER_FIELDS if junction_id in ("J2-XOVER-1", "J3-XOVER-2") else set())
            bad = sorted(given - allowed)
            if bad:
                raise ApiError(422, "unsupported_junction_option",
                               f"{junction_id} does not support: {', '.join(bad)}")
            state.engine.set_junction_route(junction_id, **{k: getattr(req, k) for k in given})
            return lambda: {"junction": strip_ui(state.engine.junctions[junction_id].model_dump(mode="json")),
                            "tick": state.engine.tick_count}
        return await write(request, apply, JunctionRouteRequest)

    @app.post(PREFIX + "/lines/{line_id}/throttle")
    async def throttle_line(line_id: str, request: Request) -> JSONResponse:
        def apply(req: LineThrottleRequest) -> Callable[[], dict[str, Any]]:
            state.engine.throttle_line(line_id, req.feed_rate)  # type: ignore[arg-type]
            return lambda: {"line": state.engine.lines[line_id].model_dump(mode="json"),  # type: ignore[index]
                            "tick": state.engine.tick_count}
        return await write(request, apply, LineThrottleRequest)

    @app.post(PREFIX + "/batches/{batch_id}/reroute")
    async def reroute_batch(batch_id: str, request: Request) -> JSONResponse:
        def apply(req: BatchRerouteRequest) -> Callable[[], dict[str, Any]]:
            state.engine.reroute_batch(batch_id, req.target_machine_id, return_to_line=req.return_to_line)
            return lambda: {"batch": state.engine.batches[batch_id].model_dump(mode="json"),
                            "tick": state.engine.tick_count}
        return await write(request, apply, BatchRerouteRequest)

    @app.post(PREFIX + "/machines/{machine_id}/repair")
    async def repair_machine(machine_id: str, request: Request) -> JSONResponse:
        def apply(_req: None) -> Callable[[], dict[str, Any]]:
            machine = state.engine.machines.get(machine_id)
            if machine is None:
                raise FactorySimError("unknown_machine", f"Unknown machine {machine_id}", 404)
            if machine.status != "FAILED":
                raise ApiError(409, "machine_not_failed", f"{machine_id} is {machine.status}; nothing to repair")
            state.engine.repair_machine(machine_id)
            state.repair_calls[machine_id] = state.repair_calls.get(machine_id, 0) + 1
            return lambda: {"machine": machine_view(machine_id), "tick": state.engine.tick_count}
        return await write(request, apply)

    return app
