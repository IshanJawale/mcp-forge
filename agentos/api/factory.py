"""Control-plane view and operator actions for FactorySim environments (PLAN §17).

Everything here is driven by the Env Manager: the twin is the *live* app's admin snapshot (control plane
only; the agent never reads it), operator actions go to the admin API, and chat messages only choose a
public objective that then runs as a normal session. Nothing is simulated or scripted in this module.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from agentos.apps import load_objectives
from agentos.env.manager import EnvError, EnvManager
from agentos.env.simenv import SimEnv, SimEnvError
from agentos.registry import Registry
from factorysim.engine import FactorySimEngine
from factorysim.models import FailureMode

APP = "factorysim"
POLL_S = 0.6
RECOVER_WORDS = ("recover", "restore", "fix", "repair", "mitigate", "bring back", "resume production", "rebalance")
QUESTION_WORDS = {
    "factorysim-offline-machine": ("offline", "which machine", "tripped", "down", "failed", "failure mode"),
    "factorysim-sensor-batches-completed": ("sensor", "how many batches", "completed batches", "batches"),
    "factorysim-throughput-gap": ("throughput", "shortfall", "baseline", "below normal", "how much slower"),
}
Json = dict[str, Any]


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    machine_id: str
    mode: FailureMode = "overheat"


class ClockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    running: bool | None = None
    speed: float | None = Field(default=None, ge=0.25, le=8.0)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=1000)


# ------------------------------------------------------------------------------------------ pure helpers
@lru_cache(maxsize=1)
def layout() -> dict[str, dict[str, tuple[float, float]]]:
    """Canvas coordinates of machines and junctions (static; the app's admin snapshot strips them)."""
    snap = FactorySimEngine(seed=42).snapshot()
    return {"machines": {m.id: (m.x, m.y) for m in snap.machines},
            "junctions": {j.id: (j.x, j.y) for j in snap.junctions}}


def twin_view(snapshot: Json, config: Json) -> Json:
    """The dashboard's snapshot: the admin snapshot plus layout coordinates and the realtime clock."""
    where = layout()
    view = {k: v for k, v in snapshot.items() if k not in {"scenario", "audit"}}
    view["machines"] = [{**m, "x": where["machines"][m["id"]][0], "y": where["machines"][m["id"]][1]}
                        for m in snapshot["machines"]]
    view["junctions"] = [{**j, "x": where["junctions"][j["id"]][0], "y": where["junctions"][j["id"]][1]}
                         for j in snapshot["junctions"]]
    clock = config.get("clock") or {}
    view["running"], view["speed_multiplier"] = bool(clock.get("running")), float(clock.get("speed", 1.0))
    view["role"] = config.get("role", "live")
    return view


def twin_compact(view: Json) -> Json:
    """Payload of an `env.twin` event: just what is needed to animate the twin."""
    machines = [{"id": m["id"], "status": m["status"], "failure_mode": m["failure_mode"],
                 "temperature_c": m["temperature_c"], "power_kw": m["power_kw"],
                 "utilisation": round(len(m["active_batches"]) / max(1, m["max_wip"]), 2),
                 "queue": len(m["queue"])} for m in view["machines"]]
    lines = [{"id": x["id"], "feed_rate": x["feed_rate"], "throughput_upm": x["throughput_upm"],
              "bottleneck": x["bottleneck"]} for x in view["lines"]]
    keys = ("id", "line_a_share", "divert_a_to_b", "divert_b_to_a", "return_a_ratio", "return_b_ratio")
    junctions = [{k: j[k] for k in keys} for j in view["junctions"]]
    alarms = [{k: a[k] for k in ("id", "severity", "code", "source", "message", "tick")} for a in view["alarms"][:5]]
    return {"tick": view["tick"], "machines": machines, "lines": lines, "junctions": junctions,
            "metrics": view["metrics"], "alarms": alarms}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _fault_machine(entry: Json) -> str | None:
    return next((s["machine_id"] for s in entry.get("scenario", []) if s.get("action") == "fault"), None)


def match_objective(message: str, objectives: dict[str, Json], failed: list[str] | None = None) -> str | None:
    """Deterministic message -> public objective id, or None when there is no confident match."""
    text, words = message.lower(), _words(message)
    if any(w in text for w in RECOVER_WORDS):
        actions = {oid: _fault_machine(e) for oid, e in objectives.items() if e.get("kind") == "action"}
        hits = [oid for oid, machine in actions.items() if machine and
                any(p in words for p in re.findall(r"[a-z]{3,}|m\d", machine.lower()))]
        if len(hits) == 1:
            return hits[0]
        named = [oid for oid, m in actions.items() if m and m.lower() in text]
        if not hits and not named and failed:  # no machine named: recover whatever is down, if unambiguous
            by_failed = [oid for oid, m in actions.items() if m in failed]
            return by_failed[0] if len(by_failed) == 1 else None
        return named[0] if len(named) == 1 else None
    scored = sorted(((sum(w in text for w in keys), oid) for oid, keys in QUESTION_WORDS.items()
                     if oid in objectives), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


# ------------------------------------------------------------------------------------------ control
class FactoryControl:
    """Operator-side access to one environment's FactorySim apps, through the Env Manager."""

    def __init__(self, manager: EnvManager, busy: Callable[[str], bool]) -> None:
        self.manager = manager
        self.busy = busy

    async def _app(self, env_id: str) -> Any:
        status = await self.manager.status(env_id)
        if status.app.app != APP:
            raise HTTPException(400, "This environment is not a FactorySim plant")
        if status.state in {"CREATED", "ERROR", "TORN_DOWN"}:
            raise HTTPException(409, f"The environment is {status.state}")
        return status

    def _sim(self, env_id: str, role: str) -> SimEnv:
        return self.manager.simenv(env_id, role)  # type: ignore[attr-defined]

    def _idle(self, env_id: str) -> None:
        if self.busy(env_id):
            raise HTTPException(409, "A session is running on this environment; operator actions are locked")

    async def view(self, env_id: str) -> Json:
        await self._app(env_id)
        live = self._sim(env_id, "live")
        try:
            return twin_view(await live.snapshot(), await live.config())
        except SimEnvError as exc:
            raise HTTPException(502, exc.message) from exc

    async def fault(self, env_id: str, request: FaultRequest) -> Json:
        """Trip a machine on the live plant, then rebuild staging from the same recorded scenario."""
        await self._app(env_id)
        self._idle(env_id)
        live, staging = self._sim(env_id, "live"), self._sim(env_id, "staging")
        try:
            body = await live._admin_call("POST", "/admin/fault",
                                          json={"machine_id": request.machine_id, "mode": request.mode, "record": True})
            await staging.set_scenario(body["scenario"])
            await staging.reset()
        except SimEnvError as exc:
            raise HTTPException(404 if "404" in exc.message else 502, exc.message) from exc
        return await self.view(env_id)

    async def clock(self, env_id: str, request: ClockRequest) -> Json:
        await self._app(env_id)
        self._idle(env_id)
        await self._sim(env_id, "live")._admin_call("POST", "/admin/clock", json=request.model_dump(exclude_none=True))
        return await self.view(env_id)

    async def reset(self, env_id: str) -> Json:
        """Both roles back to the launch scenario (clock stopped)."""
        status = await self._app(env_id)
        self._idle(env_id)
        for role in ("live", "staging"):
            sim = self._sim(env_id, role)
            await sim._admin_call("POST", "/admin/clock", json={"running": False})
            await sim.set_scenario(status.app.scenario)
            await sim.reset()
        return await self.view(env_id)

    async def stop_clock(self, env_id: str) -> None:
        """Determinism: during a run time advances only through writes and settle ticks."""
        for role in ("live", "staging"):
            await self._sim(env_id, role)._admin_call("POST", "/admin/clock", json={"running": False})

    async def sync_staging(self, env_id: str) -> None:
        """Before a run: rebuild staging as the live plant stands now (its recorded faults plus the ticks the
        realtime clock ran), so sandbox tests see the plant the tool will act on. Ticks only, so deterministic."""
        live, staging = self._sim(env_id, "live"), self._sim(env_id, "staging")
        scenario = list((await live.config()).get("scenario") or [])
        live_tick = (await live.snapshot())["tick"]
        await staging.set_scenario(scenario)
        await staging.reset()
        behind = live_tick - (await staging.snapshot())["tick"]
        while behind > 0:  # a scenario tick step holds at most 1000
            scenario.append({"action": "tick", "steps": min(behind, 1000)})
            behind -= 1000
        if len(scenario) > len((await staging.config()).get("scenario") or []):
            await staging.set_scenario(scenario)
            await staging.reset()

    async def failed_machines(self, env_id: str) -> list[str]:
        return [m["id"] for m in (await self.view(env_id))["machines"] if m["status"] == "FAILED"]

    async def pump(self, env_id: str, emit: Callable[[Json], None], interval: float = POLL_S) -> None:
        """Emit a compact twin payload whenever the live plant changes (until cancelled)."""
        last: Json | None = None
        while True:
            try:
                compact = twin_compact(await self.view(env_id))
                if compact != last:
                    emit(compact)
                    last = compact
            except (HTTPException, EnvError):
                pass  # the plant may be restarting; try again
            await asyncio.sleep(interval)

    async def snapshot_once(self, env_id: str, emit: Callable[[Json], None]) -> None:
        try:
            emit(twin_compact(await self.view(env_id)))
        except (HTTPException, EnvError):
            pass

    def tools(self, registry_path: Path | None) -> Json:
        if registry_path is None or not registry_path.is_file():
            return {"generated": []}
        db = Registry(registry_path, readonly=True)
        generated = []
        for name in db.tools():
            revisions = []
            for ver in db.versions(name):
                rev = db.get(name, ver)
                if rev is not None:
                    revisions.append({
                        "version": ver, "lifecycle": db.lifecycle(name, ver), "model": rev.model,
                        "passed": rev.report.passed, "passed_count": rev.report.passed_count,
                        "total": rev.report.total,
                        "results": [r.model_dump(mode="json") for r in rev.report.results],
                        "findings": [f.model_dump(mode="json") for f in rev.report.static_findings],
                        "slots": rev.slots,
                    })
            generated.append({"name": name, "revisions": revisions})
        return {"generated": generated}


# ------------------------------------------------------------------------------------------ routes
def mount_factory_routes(
    app: FastAPI, control: FactoryControl, *,
    start_session: Callable[[str, str], Awaitable[Json]],
    registry_for_env: Callable[[str], Path | None],
) -> None:
    @app.get("/factory/{env_id}/state")
    async def state(env_id: str):
        return await control.view(env_id)

    @app.get("/factory/{env_id}/stream")
    async def stream(env_id: str, request: Request):
        await control.view(env_id)  # fail early for an unknown environment

        async def feed():
            last = ""
            while not await request.is_disconnected():
                try:
                    data = json.dumps(await control.view(env_id), separators=(",", ":"))
                except (HTTPException, EnvError):
                    data = last
                if data != last:
                    last = data
                    yield f"data: {data}\n\n"
                else:
                    yield ": keepalive\n\n"
                await asyncio.sleep(POLL_S)

        return StreamingResponse(feed(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/factory/{env_id}/fault")
    async def fault(env_id: str, request: FaultRequest):
        return await control.fault(env_id, request)

    @app.post("/factory/{env_id}/clock")
    async def clock(env_id: str, request: ClockRequest):
        return await control.clock(env_id, request)

    @app.post("/factory/{env_id}/reset")
    async def reset(env_id: str):
        return await control.reset(env_id)

    @app.post("/factory/{env_id}/chat")
    async def chat(env_id: str, request: ChatRequest):
        await control.view(env_id)
        objectives = load_objectives(APP)
        failed = await control.failed_machines(env_id)
        objective_id = match_objective(request.message, objectives, failed)
        if objective_id is None:
            return {"matched": None, "session": None,
                    "objectives": [{"id": o["id"], "title": o["title"], "kind": o["kind"]}
                                   for o in objectives.values()]}
        return {"matched": objective_id, "session": await start_session(env_id, objective_id), "objectives": []}

    @app.get("/factory/{env_id}/tools")
    async def tools(env_id: str):
        await control.manager.status(env_id)
        return control.tools(registry_for_env(env_id))
