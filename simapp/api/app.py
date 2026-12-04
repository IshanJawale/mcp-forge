"""FastAPI application factory for the public ShopSim API.

OpenAPI/Swagger are deliberately disabled: agents must learn the API from the markdown
documentation (which is not always right), exactly like a real third-party integration.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from simapp.api.context import IdempotentReplay
from simapp.api.errors import APIError
from simapp.api.routes import auth, catalog, customers, inventory, orders, refunds, reports, returns, tickets
from simapp.state import SimState


def _error(request: Request, status: int, body: dict, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=headers)


def create_app(state: SimState) -> FastAPI:
    app = FastAPI(title="ShopSim API", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sim = state

    api = APIRouter()
    for module in (auth, customers, catalog, inventory, orders, refunds, returns, tickets, reports):
        api.include_router(module.router)
    app.include_router(api, prefix="/v1")
    app.include_router(api, prefix="/v2")

    @app.middleware("http")
    async def request_accounting(request: Request, call_next):
        if request.url.path == "/health":  # liveness probes must not move the simulated clock
            return await call_next(request)
        state.request_seq += 1
        request.state.request_id = f"req_{state.request_seq:07d}"
        state.stats["requests"] += 1
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        remaining = getattr(request.state, "token_remaining", None)
        if remaining is not None:
            response.headers["X-Token-Requests-Remaining"] = str(remaining)
        state.stats[f"http_{response.status_code}"] += 1
        return response

    @app.exception_handler(APIError)
    async def api_error(request: Request, exc: APIError):
        state.conn.rollback()  # discard any partial, uncommitted write
        return _error(request, exc.status, exc.body(getattr(request.state, "request_id", None)), exc.headers)

    @app.exception_handler(IdempotentReplay)
    async def idempotent_replay(request: Request, exc: IdempotentReplay):
        rec = exc.record
        return JSONResponse(rec.body, status_code=rec.status, headers={"Idempotent-Replayed": "true"})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        err = APIError(422, "validation_error", "The request is invalid.", details={"errors": exc.errors()})
        return _error(request, 422, err.body(getattr(request.state, "request_id", None)))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        rid = getattr(request.state, "request_id", None)
        if exc.status_code == 404:
            err = APIError(404, "route_not_found", f"No route for {request.method} {request.url.path}.",
                           hint="Check the endpoint path and API version in the documentation.")
        elif exc.status_code == 405:
            err = APIError(405, "method_not_allowed", f"{request.method} is not allowed on {request.url.path}.")
        else:
            err = APIError(exc.status_code, "http_error", str(exc.detail))
        return _error(request, err.status, err.body(rid))

    @app.get("/")
    async def root():
        return {"name": "ShopSim API", "current_version": state.config.version,
                "documentation": "See the ShopSim developer documentation."}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app
