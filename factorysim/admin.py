"""Operator/admin API for FactorySim. Served on a separate port that agents must never reach.

Same contract as ShopSim's admin API (reset, version, snapshot, stats) plus the plant controls the
control plane needs: fault injection, scenario, explicit ticks and the demo-only realtime clock.
"""

from __future__ import annotations

import os
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from factorysim.config import APP_ID, DEFAULT_ADMIN_TOKEN, FactoryConfig, FailureMode
from factorysim.state import FactoryState


class VersionBody(BaseModel):
    version: str


class FaultBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    machine_id: str
    mode: FailureMode
    record: bool = True


class ScenarioBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: list[dict[str, Any]]


class TickBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: int = Field(default=1, ge=1, le=200)


class ClockBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    running: bool | None = None
    speed: float | None = Field(default=None, ge=0.25, le=8.0)


def config_view(state: FactoryState) -> dict[str, Any]:
    c = state.config
    return {"app": APP_ID, "seed": c.seed, "version": c.version, "role": c.role,
            "ticks_per_write": c.ticks_per_write,
            "clock": {"running": state.clock.running, "speed": state.clock.speed},
            "scenario": [dict(s) for s in c.scenario]}


def create_admin_app(state: FactoryState, admin_token: str | None = None) -> FastAPI:
    token = admin_token or os.environ.get("SIMAPP_ADMIN_TOKEN", DEFAULT_ADMIN_TOKEN)
    app = FastAPI(title="FactorySim Admin", docs_url=None, redoc_url=None, openapi_url=None)

    def check(x_admin_token: str | None = Header(default=None)) -> None:
        if x_admin_token != token:
            raise HTTPException(status_code=401, detail="invalid admin token")

    guard = [Depends(check)]

    @app.get("/admin/health", dependencies=guard)
    async def health() -> dict[str, Any]:
        return {"ok": True, "status": "ok", "app": APP_ID, "role": state.config.role}

    @app.get("/admin/config", dependencies=guard)
    async def get_config() -> dict[str, Any]:
        with state.lock:
            return config_view(state)

    @app.post("/admin/reset", dependencies=guard)
    async def reset(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        merged = state.config.model_dump()
        for key, value in (overrides or {}).items():
            if key == "traps":
                continue  # ShopSim-style trap switches do not exist here; accepted and ignored
            merged[key] = value
        try:
            cfg = FactoryConfig.model_validate(merged)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)[:500]) from None
        with state.lock:
            state.reset(cfg)
            return {"config": config_view(state), "row_counts": state.row_counts()}

    @app.post("/admin/version", dependencies=guard)
    async def set_version(body: VersionBody) -> dict[str, str]:
        if body.version not in ("v1", "v2"):
            raise HTTPException(status_code=422, detail="version must be v1 or v2")
        version: Literal["v1", "v2"] = "v1" if body.version == "v1" else "v2"
        with state.lock:
            state.config = state.config.model_copy(update={"version": version})
        return {"version": version}

    @app.get("/admin/snapshot", dependencies=guard)
    async def snapshot() -> dict[str, Any]:
        return state.snapshot()

    @app.get("/admin/stats", dependencies=guard)
    async def stats() -> dict[str, Any]:
        with state.lock:
            return {"request_seq": state.request_seq, "sim_now": str(state.engine.tick_count),
                    "stats": dict(state.stats), "flaky_counts": {}}

    @app.post("/admin/fault", dependencies=guard)
    async def fault(body: FaultBody) -> dict[str, Any]:
        try:
            machine = state.inject_fault(body.machine_id, body.mode, body.record)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc.args[0])) from None
        return {"machine": machine, "scenario": [dict(s) for s in state.config.scenario]}

    @app.get("/admin/scenario", dependencies=guard)
    async def get_scenario() -> dict[str, Any]:
        return {"scenario": [dict(s) for s in state.config.scenario]}

    @app.post("/admin/scenario", dependencies=guard)
    async def set_scenario(body: ScenarioBody) -> dict[str, Any]:
        try:
            return {"scenario": state.set_scenario(body.scenario)}
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)[:500]) from None

    @app.post("/admin/tick", dependencies=guard)
    async def tick(body: TickBody | None = None) -> dict[str, Any]:
        with state.lock:
            state.advance((body or TickBody()).steps)
            return state.engine.snapshot().metrics.model_dump(mode="json")

    @app.post("/admin/clock", dependencies=guard)
    async def clock(body: ClockBody) -> dict[str, Any]:
        with state.lock:
            if body.speed is not None:
                state.clock.speed = body.speed
            if body.running is True:
                state.clock.running = True
                state.start_clock()
            elif body.running is False:
                state.stop_clock()
            return {"clock": {"running": state.clock.running, "speed": state.clock.speed}}

    return app
