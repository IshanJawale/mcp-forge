"""Sandbox Broker HTTP API: the harness asks for tools over a narrow API, never Docker (PLAN §14.2, TEAM I14).

Security point: the harness container has no Docker socket and no admin access. It sits on the agent
network and talks to this service only, which exposes five operations (start/stop a tool, reset and
count staging changes, teardown). The session id comes from the app, never from the request, so one
app serves exactly one session. Tool bundles are data; the broker renders and checks them itself, and
the hardening profile is the broker's, not the request's.

Owner: Ishan (TEAM.md). PLAN.md §14.2. TEAM I14. Status: built.
"""

from __future__ import annotations

import argparse
import os
from typing import Any, Literal

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from agentos.sandbox.broker import BrokerConfig, BrokerError, SandboxBroker, ToolBundle, ToolHandle
from agentos.schemas.tools import StaticFinding

Target = Literal["staging", "live"]


class _Refused(Exception):
    """A request the service refuses before it reaches a broker (status, code, message)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Target
    bundle: ToolBundle


class StopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Target
    handle: ToolHandle


def _envelope(code: str, message: str, findings: list[StaticFinding] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "findings": [f.model_dump() for f in findings or []]}}


def create_app(session: str, staging: SandboxBroker, live: SandboxBroker | None = None) -> FastAPI:
    """One FastAPI app per session. Every route acts for `session` only."""
    app = FastAPI(title="AgentOS Sandbox Broker", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(BrokerError)
    async def _broker_error(_: Request, exc: BrokerError) -> JSONResponse:
        return JSONResponse(status_code=422, content=_envelope(exc.code, exc.message, exc.findings))

    @app.exception_handler(_Refused)
    async def _refused(_: Request, exc: _Refused) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=_envelope(exc.code, exc.message))

    def broker_for(target: Target) -> SandboxBroker:
        if target == "staging":
            return staging
        if live is None:
            raise _Refused(404, "no_live", "this session has no live broker")
        return live

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"session": session}

    @app.post("/tools/start")
    async def start_tool(req: StartRequest) -> dict[str, Any]:
        handle = await broker_for(req.target).start_tool(session, req.bundle)
        return handle.model_dump()

    @app.post("/tools/stop")
    async def stop_tool(req: StopRequest) -> dict[str, bool]:
        if req.handle.session != session:
            raise _Refused(403, "wrong_session", "that tool belongs to another session")
        await broker_for(req.target).stop_tool(req.handle)
        return {"ok": True}

    @app.post("/staging/reset")
    async def reset_staging() -> dict[str, bool]:
        await staging.reset_staging(session)
        return {"ok": True}

    @app.get("/staging/changes")
    async def staging_changes() -> dict[str, Any]:
        return {"changes": await staging.staging_changes(session)}

    @app.post("/teardown")
    async def teardown() -> dict[str, list[str]]:
        return {"left": await staging.teardown(session)}

    return app


class RemoteBroker:
    """Drop-in client for `SandboxBroker` over the broker HTTP API (same method signatures).

    `session` is accepted for compatibility but never sent: the server decides which session it serves.
    A new httpx client is opened per call and closed again, so nothing is left open.
    """

    def __init__(self, base_url: str, role: Target = "staging", *, transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 60.0) -> None:
        self.config = BrokerConfig(role=role)
        self._base_url = base_url
        self._role: Target = role
        self._transport = transport
        self._timeout = timeout

    async def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            async with httpx.AsyncClient(base_url=self._base_url, transport=self._transport,
                                         timeout=self._timeout) as client:
                r = await client.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise BrokerError("broker_unreachable", f"{method} {path}: {exc.__class__.__name__}") from exc
        if r.status_code >= 300:
            try:
                err = r.json()["error"]
                code, message = str(err["code"]), str(err["message"])
                findings = [StaticFinding.model_validate(f) for f in err.get("findings", [])]
            except (ValueError, KeyError, TypeError) as exc:
                raise BrokerError("remote_failed", f"{method} {path} -> HTTP {r.status_code}") from exc
            raise BrokerError(code, message, findings)
        return r.json()

    async def start_tool(self, session: str, bundle: ToolBundle) -> ToolHandle:
        data = await self._request("POST", "/tools/start", {"target": self._role,
                                                             "bundle": bundle.model_dump(mode="json")})
        return ToolHandle.model_validate(data)

    async def stop_tool(self, handle: ToolHandle) -> None:
        await self._request("POST", "/tools/stop", {"target": self._role, "handle": handle.model_dump(mode="json")})

    async def reset_staging(self, session: str) -> None:
        await self._request("POST", "/staging/reset")

    async def staging_changes(self, session: str) -> dict[str, int] | None:
        data = await self._request("GET", "/staging/changes")
        return data["changes"]

    async def teardown(self, session: str) -> list[str]:
        data = await self._request("POST", "/teardown")
        return list(data["left"])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Sandbox Broker HTTP API for one session (PLAN §14.2)")
    parser.add_argument("--session", required=True)
    parser.add_argument("--network", default="agentos_sim", help="the session's sim network name")
    parser.add_argument("--host", default="0.0.0.0")  # nosec B104  # the broker listens inside its container on the internal agent network
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--image", default="agentos/sandbox:dev")
    parser.add_argument("--staging-url", default="http://simapp-staging:8000")
    parser.add_argument("--live-url", default="http://simapp-live:8000")
    args = parser.parse_args(argv)

    reset_hook = changes_hook = None
    admin_url, admin_token = os.environ.get("STAGING_ADMIN_URL"), os.environ.get("SIMAPP_ADMIN_TOKEN")
    if admin_url and admin_token:
        from agentos.env.simenv import SimEnv
        from agentos.env.staging import StagingHooks

        hooks = StagingHooks(SimEnv(args.staging_url, admin_url, admin_token))
        reset_hook, changes_hook = hooks.reset, hooks.changes

    key = {"api_key": k} if (k := os.environ.get("APP_API_KEY")) else {}  # the app's fake task credential
    staging = SandboxBroker(BrokerConfig(role="staging", network=args.network, app_base_url=args.staging_url,
                                         image=args.image, **key), reset_staging=reset_hook, staging_changes=changes_hook)
    live = SandboxBroker(BrokerConfig(role="live", network=args.network, app_base_url=args.live_url,
                                      image=args.image, **key))
    import uvicorn

    uvicorn.run(create_app(args.session, staging, live), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
