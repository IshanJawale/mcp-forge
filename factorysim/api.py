"""Modular FastAPI router & standalone app for FactorySim."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from factorysim.engine import FactorySimEngine, FactorySimError
from factorysim.models import FailureMode, LineId


class FailMachineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: FailureMode = "overheat"
    temp_c: float | None = None


class JunctionRouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_a_share: float | None = Field(default=None, ge=0.0, le=1.0)
    divert_a_to_b: bool | None = None
    divert_b_to_a: bool | None = None
    return_a_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    return_b_ratio: float | None = Field(default=None, ge=0.0, le=1.0)


class BatchRerouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_machine_id: str
    return_to_line: LineId | None = None


class LineThrottleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feed_rate: float = Field(ge=0.1, le=2.0)


class TickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: int = Field(default=1, ge=1, le=200)


class ResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int | None = None


class SimControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    running: bool | None = None
    speed_multiplier: float | None = Field(default=None, ge=0.25, le=8.0)


def create_factory_router(engine: FactorySimEngine) -> APIRouter:
    """Create documented granular inspection and action routes for FactorySim."""
    router = APIRouter(prefix="/v1/factory", tags=["factorysim"])

    @router.get("/state")
    def get_state():
        return engine.snapshot()

    @router.get("/machines")
    def list_machines(
        line_id: LineId | None = None,
        status: Literal["RUNNING", "IDLE", "FAILED", "OVERLOADED", "MAINTENANCE"] | None = None,
    ):
        snap = engine.snapshot()
        return [
            m for m in snap.machines
            if (line_id is None or m.line_id == line_id) and (status is None or m.status == status)
        ]

    @router.get("/machines/{machine_id}")
    def get_machine(machine_id: str):
        snap = engine.snapshot()
        for m in snap.machines:
            if m.id == machine_id:
                return m
        raise HTTPException(404, f"Unknown machine {machine_id}")

    @router.get("/telemetry")
    def get_telemetry(machine_id: str | None = None):
        snap = engine.snapshot()
        items = [
            {
                "machine_id": m.id,
                "line_id": m.line_id,
                "status": m.status,
                "failure_mode": m.failure_mode,
                "failure_reason": m.failure_reason,
                "temperature_c": m.temperature_c,
                "temp_limit_c": m.temp_limit_c,
                "vibration_mm_s": m.vibration_mm_s,
                "power_kw": m.power_kw,
                "wip": len(m.active_batches),
                "max_wip": m.max_wip,
                "queue_depth": len(m.queue),
                "max_queue": m.max_queue,
            }
            for m in snap.machines
            if machine_id is None or m.id == machine_id
        ]
        if machine_id is not None and not items:
            raise HTTPException(404, f"Unknown machine {machine_id}")
        return {
            "tick": snap.tick,
            "factory_status": snap.metrics.factory_status,
            "machines": items,
            "alarms": [a.model_dump(mode="json") for a in snap.alarms[:10]],
        }

    @router.get("/conveyors")
    def list_conveyors(jammed: bool | None = None):
        snap = engine.snapshot()
        return [c for c in snap.conveyors if jammed is None or c.jammed == jammed]

    @router.get("/junctions")
    def list_junctions():
        return engine.snapshot().junctions

    @router.get("/batches")
    def list_batches(
        status: str | None = None,
        location_id: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
    ):
        snap = engine.snapshot()
        items = [
            b for b in snap.batches
            if (status is None or b.status == status) and (location_id is None or b.location_id == location_id)
        ]
        return {"items": items[:limit], "total": len(items)}

    @router.get("/inventory")
    def get_inventory():
        return engine.snapshot().inventory

    @router.get("/qc")
    def get_qc():
        return engine.snapshot().qc

    @router.get("/metrics")
    def get_metrics():
        return engine.snapshot().metrics

    @router.post("/machines/{machine_id}/fail")
    def fail_machine(machine_id: str, body: FailMachineRequest | None = None):
        req = body or FailMachineRequest()
        machine = engine.inject_failure(machine_id, mode=req.mode, temp_c=req.temp_c)
        return {"machine": machine, "state": engine.snapshot()}

    @router.post("/machines/{machine_id}/repair")
    def repair_machine(machine_id: str):
        machine = engine.repair_machine(machine_id)
        return {"machine": machine, "state": engine.snapshot()}

    @router.post("/junctions/{junction_id}/route")
    def configure_junction(junction_id: str, body: JunctionRouteRequest):
        junction = engine.set_junction_route(
            junction_id,
            line_a_share=body.line_a_share,
            divert_a_to_b=body.divert_a_to_b,
            divert_b_to_a=body.divert_b_to_a,
            return_a_ratio=body.return_a_ratio,
            return_b_ratio=body.return_b_ratio,
        )
        return {"junction": junction, "state": engine.snapshot()}

    @router.post("/lines/{line_id}/throttle")
    def throttle_line(line_id: LineId, body: LineThrottleRequest):
        line = engine.throttle_line(line_id, body.feed_rate)
        return {"line": line, "state": engine.snapshot()}

    @router.post("/batches/{batch_id}/reroute")
    def reroute_batch(batch_id: str, body: BatchRerouteRequest):
        batch = engine.reroute_batch(batch_id, body.target_machine_id, return_to_line=body.return_to_line)
        return {"batch": batch, "state": engine.snapshot()}

    @router.post("/sim/tick")
    def step_simulation(body: TickRequest | None = None):
        req = body or TickRequest()
        return engine.step(req.steps)

    @router.post("/sim/reset")
    def reset_simulation(body: ResetRequest | None = None):
        req = body or ResetRequest()
        return engine.reset(seed=req.seed)

    @router.post("/sim/control")
    def control_simulation(body: SimControlRequest):
        if body.running is not None:
            engine.running = body.running
        if body.speed_multiplier is not None:
            engine.speed_multiplier = body.speed_multiplier
        return engine.snapshot()

    return router


def create_factory_app(engine: FactorySimEngine | None = None) -> FastAPI:
    """Standalone FastAPI app for running FactorySim independently."""
    sim = engine or FactorySimEngine(seed=42)
    app = FastAPI(title="FactorySim API", version="1.0.0")

    @app.exception_handler(FactorySimError)
    def handle_factory_error(_request, exc: FactorySimError):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": exc.message}})

    @app.get("/health")
    def health():
        return {"status": "ok", "tick": sim.tick_count, "seed": sim.seed}

    app.include_router(create_factory_router(sim))
    return app
