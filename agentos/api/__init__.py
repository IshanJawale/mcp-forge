"""Operator Control API, live event streams, replay, and tool history (PLAN §17.4).

Owner: Soham (TEAM.md S11).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, JsonValue

from agentos.api.factory import FactoryControl, mount_factory_routes
from agentos.apps import APPS, AppProfile, load_objectives
from agentos.env.manager import AgentRequest, AppRequest, ContainerRole, EnvError, EnvManager
from agentos.events import Event, EventType
from agentos.rag.chunking import load_docs
from agentos.registry import Registry, RegistryError

ROOT = Path(__file__).resolve().parents[2]
DOCS_ROOT = ROOT / "simapp" / "docs" / "shopsim"
# What experiments/record_session.py records with (TASK I19): 120 lead steps, 60k generated tokens, 25 minutes.
DEFAULT_AGENT_BUDGETS = {"steps": 120, "tokens": 60000, "time_s": 1500}


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    env_id: str
    objective_id: str


class VersionRequest(BaseModel):
    version: Literal["v1", "v2"]


class SessionControl(BaseModel):
    action: Literal["pause", "resume", "stop"]


class OperatorResult(BaseModel):
    outcome: str
    answer: JsonValue = None
    verifier: dict[str, JsonValue] | None = None
    registry_path: Path | None = None


class Session(BaseModel):
    session_id: UUID
    env_id: str
    objective_id: str
    app: str
    config: str
    model: str
    status: Literal["RUNNING", "VERIFIED", "STOPPED", "ERROR"] = "RUNNING"
    paused: bool = False
    error: str | None = None
    result: OperatorResult | None = None

    def public(self) -> dict[str, JsonValue]:
        return self.model_dump(mode="json", exclude={"result"})


RunObjective = Callable[[RunRequest, UUID, Callable[[Event], None]], Awaitable[OperatorResult]]
ReadStats = Callable[[str], Awaitable[dict[str, JsonValue]]]


class Sessions:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.items: dict[UUID, Session] = {}
        self.events: dict[UUID, list[Event]] = {}
        self.jobs: dict[UUID, asyncio.Task[None]] = {}
        self.active: set[str] = set()
        self.ids: dict[UUID, set[UUID]] = {}
        for path in sorted(root.glob("*/session.json")):
            item = Session.model_validate_json(path.read_text(encoding="utf-8"))
            self.items[item.session_id] = item
            log = path.with_name("events.jsonl")
            self.events[item.session_id] = [Event.model_validate_json(line) for line in log.read_text().splitlines()] \
                if log.exists() else []
            self.ids[item.session_id] = {e.event_id for e in self.events[item.session_id]}
            if item.status == "RUNNING":
                item.status, item.error = "ERROR", "The Control API restarted during this run."
                self.save(item)

    def save(self, item: Session) -> None:
        directory = self.root / str(item.session_id)
        directory.mkdir(exist_ok=True)
        temp = directory / "session.tmp"
        temp.write_text(item.model_dump_json(), encoding="utf-8")
        temp.replace(directory / "session.json")

    def get(self, session_id: UUID) -> Session:
        if session_id not in self.items:
            raise HTTPException(404, "Unknown session")
        return self.items[session_id]

    def append(self, session_id: UUID, event: Event) -> None:
        events = self.events[session_id]
        if event.session_id != session_id:
            raise ValueError("Event belongs to another session")
        if event.seq <= len(events):
            if events[event.seq - 1].event_id != event.event_id:
                raise ValueError("Conflicting event sequence")
            return
        if event.seq != len(events) + 1:
            raise ValueError("Missing session events")
        with (self.root / str(session_id) / "events.jsonl").open("a", encoding="utf-8") as log:
            log.write(event.model_dump_json() + "\n")
        events.append(event)
        self.ids.setdefault(session_id, set()).add(event.event_id)

    def ingest(self, session_id: UUID, event: Event) -> None:
        """Add an event from the run: drop repeats, number it in arrival order (control events interleave)."""
        if event.event_id in self.ids.setdefault(session_id, set()):
            return
        seq = len(self.events[session_id]) + 1
        self.append(session_id, event if event.seq == seq else event.model_copy(update={"seq": seq}))

    def emit(self, session_id: UUID, event_type: EventType, payload: dict[str, JsonValue]) -> None:
        self.append(session_id, Event(event_id=uuid4(), session_id=session_id, agent_id="control",
                                      seq=len(self.events[session_id]) + 1, ts=datetime.now(UTC),
                                      type=event_type, payload=payload))

    async def execute(self, request: RunRequest, item: Session, runner: RunObjective,
                      twin: FactoryControl | None = None) -> None:
        session_id = item.session_id
        pump = None
        try:
            if twin is not None:
                await twin.stop_clock(item.env_id)
                await twin.sync_staging(item.env_id)
                pump = asyncio.create_task(twin.pump(
                    item.env_id, lambda payload: self.emit(session_id, "env.twin", payload)))
            result = await runner(request, session_id, lambda event: self.ingest(session_id, event))
            if pump is not None:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)
                await twin.snapshot_once(item.env_id, lambda payload: self.emit(session_id, "env.twin", payload))
            if not any(event.type in {"run.submitted", "run.gave_up"} for event in self.events[session_id]):
                raise ValueError("The harness did not emit a terminal event.")
            if result.verifier is not None:
                self.emit(session_id, "verifier.result", result.verifier)
            item.result = result
            item.status = "VERIFIED"
        except asyncio.CancelledError:
            item.status = "STOPPED"
            raise
        except Exception as exc:
            item.status, item.error = "ERROR", str(exc)[:300]
        finally:
            if pump is not None:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)
            self.active.discard(item.env_id)
            self.jobs.pop(session_id, None)
            self.save(item)


def create_app(
    manager: EnvManager, run_objective: RunObjective, *, data_dir: Path, stats: ReadStats | None = None,
    results_dir: Path | None = None, twin_events: bool = True, demo_playbook: bool = False,
) -> FastAPI:
    """`twin_events=False` (recorded replay) leaves env.twin events to the recording itself. `demo_playbook`
    turns the scripted demo directions on for agents whose request leaves `playbook` unset (demo only)."""
    sessions = Sessions(data_dir)
    results_dir = results_dir or ROOT / "data" / "results"
    factory = FactoryControl(manager, lambda env_id: env_id in sessions.active)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        jobs = list(sessions.jobs.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    app = FastAPI(title="FORGE Control API", lifespan=lifespan)

    @app.exception_handler(EnvError)
    def environment_error(request: Request, exc: EnvError):
        code = 404 if exc.code in {"unknown_env", "no_container"} else 409
        return JSONResponse(status_code=code, content={"detail": exc.message, "code": exc.code})

    def available(env_id: str) -> None:
        if env_id in sessions.active:
            raise HTTPException(409, "An objective is still running in this environment")

    @app.get("/environments")
    async def list_environments():
        return await manager.list()

    @app.post("/environments", status_code=201)
    async def launch_app(request: AppRequest):
        if request.app not in APPS:
            raise HTTPException(400, "Unknown app")
        return await manager.launch_app(request)

    @app.get("/environments/{env_id}")
    async def status(env_id: str):
        return await manager.status(env_id)

    @app.get("/llm/providers")
    def llm_providers():
        """Which completion sources the toggle can offer. Never returns the key, only whether one is configured."""
        from agentos.llm.dotenv import cloud_provider_status  # noqa: PLC0415

        return cloud_provider_status()

    @app.post("/environments/{env_id}/agent")
    async def launch_agent(env_id: str, request: AgentRequest):
        available(env_id)
        # Budgets the request leaves out get the demo/recording values: the harness defaults (60 steps, 12k
        # tokens) are below what a 4B write run needs, so a Control Centre session could not succeed on them.
        request = request.model_copy(update={"budgets": {**DEFAULT_AGENT_BUDGETS, **request.budgets},
                                             "playbook": demo_playbook if request.playbook is None else request.playbook})
        return await manager.launch_agent(env_id, request)

    @app.post("/environments/{env_id}/version")
    async def version(env_id: str, request: VersionRequest):
        available(env_id)
        return await manager.set_version(env_id, request.version)

    @app.delete("/environments/{env_id}")
    async def teardown(env_id: str):
        available(env_id)
        return {"leftovers": await manager.teardown(env_id)}

    @app.get("/environments/{env_id}/stats")
    async def app_stats(env_id: str):
        await manager.status(env_id)
        return await stats(env_id) if stats else {}

    @app.get("/environments/{env_id}/logs")
    async def logs(env_id: str, container: ContainerRole, tail: Annotated[int, Query(ge=1, le=500)] = 100):
        lines = await manager.logs(env_id, container, tail)

        async def send():
            for line in lines:
                yield f"data: {json.dumps(line)}\n\n"

        return StreamingResponse(send(), media_type="text/event-stream")

    def profile(app_id: str) -> AppProfile:
        if app_id not in APPS:
            raise HTTPException(404, "Unknown app")
        return APPS[app_id]

    @app.get("/apps")
    def apps():
        return [{"id": p.name, "name": p.title, "versions": ["v1", "v2"] if p.name == "shopsim" else ["v1"]}
                for p in APPS.values() if p.objectives_file.exists()]

    @app.get("/apps/{app_id}/objectives")
    def objectives(app_id: str):
        profile(app_id)
        return list(load_objectives(app_id).values())

    @app.get("/apps/{app_id}/docs")
    def docs(app_id: str):
        return sorted({chunk.page for chunk in load_docs(profile(app_id).docs_dir)})

    @app.get("/apps/{app_id}/docs/{page:path}", response_class=PlainTextResponse)
    def doc(app_id: str, page: str):
        root = profile(app_id).docs_dir.resolve()
        path = (root / page).resolve()
        if not path.is_relative_to(root) or path.suffix != ".md" or not path.is_file():
            raise HTTPException(404, "Unknown public documentation page")
        return path.read_text(encoding="utf-8")

    async def start_session(request: RunRequest) -> dict[str, JsonValue]:
        state = await manager.status(request.env_id)
        available(request.env_id)
        if state.state != "AGENT_READY" or state.agent is None:
            raise HTTPException(409, "Launch the agent before starting an objective")
        if request.objective_id not in load_objectives(state.app.app):
            raise HTTPException(404, "Unknown objective")
        item = Session(session_id=uuid4(), env_id=request.env_id, objective_id=request.objective_id,
                       app=state.app.app, config=state.agent.config, model=state.agent.model)
        sessions.save(item)
        sessions.items[item.session_id] = item
        sessions.events[item.session_id] = []
        sessions.active.add(item.env_id)
        twin = factory if twin_events and state.app.app == "factorysim" else None
        sessions.jobs[item.session_id] = asyncio.create_task(sessions.execute(request, item, run_objective, twin))
        return item.public()

    @app.post("/sessions", status_code=202)
    async def launch_session(request: RunRequest):
        return await start_session(request)

    def registry_for_env(env_id: str) -> Path | None:
        for item in reversed(list(sessions.items.values())):
            if item.env_id == env_id and item.result is not None and item.result.registry_path:
                return item.result.registry_path
        return None

    mount_factory_routes(app, factory, registry_for_env=registry_for_env,
                         start_session=lambda env_id, objective_id: start_session(
                             RunRequest(env_id=env_id, objective_id=objective_id)))

    @app.get("/sessions")
    def list_sessions(app: str | None = None, config: str | None = None, status: str | None = None):
        return [item.public() for item in reversed(list(sessions.items.values()))
                if (app is None or item.app == app) and (config is None or item.config == config)
                and (status is None or item.status == status)]

    @app.get("/sessions/{session_id}")
    def session_info(session_id: UUID):
        return sessions.get(session_id).public()

    @app.get("/sessions/{session_id}/events")
    async def stream(
        session_id: UUID, request: Request, from_seq: Annotated[int, Query(ge=0)] = 0,
        speed: Annotated[float | None, Query(gt=0, le=100)] = None,
        last_event_id: Annotated[int | None, Header(ge=0)] = None,
    ):
        item = sessions.get(session_id)
        initial = max(from_seq, last_event_id or 0)

        async def feed() -> AsyncIterator[str]:
            cursor = initial
            events = sessions.events[session_id]
            while not await request.is_disconnected():
                if cursor < len(events) and not item.paused:
                    event = events[cursor]
                    if speed is not None and cursor > 0:
                        delta = (event.ts - events[cursor - 1].ts).total_seconds()
                        await asyncio.sleep(min(2, max(0, delta / speed)))
                    cursor += 1
                    yield f"id: {event.seq}\ndata: {event.model_dump_json()}\n\n"
                elif item.status != "RUNNING" and (cursor >= len(events) or item.paused):
                    yield f"event: finished\ndata: {json.dumps(item.public())}\n\n"
                    return
                else:
                    yield ": waiting\n\n"
                    await asyncio.sleep(0.4)

        return StreamingResponse(feed(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/sessions/{session_id}/control")
    async def control(session_id: UUID, request: SessionControl):
        item = sessions.get(session_id)
        if request.action == "stop":
            job = sessions.jobs.get(session_id)
            if job is None:
                raise HTTPException(409, "The session is already finished")
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            item.status = "STOPPED"
            sessions.active.discard(item.env_id)
            sessions.jobs.pop(session_id, None)
            sessions.save(item)
            return {**item.public(), "leftovers": await manager.teardown(item.env_id)}
        item.paused = request.action == "pause"
        sessions.save(item)
        return item.public()

    @app.get("/sessions/{session_id}/result")
    def result(session_id: UUID):
        item = sessions.get(session_id)
        if item.result is None:
            raise HTTPException(403, "The result is available after the run finishes")
        events = sessions.events[session_id]
        return {
            **item.result.model_dump(mode="json", exclude={"registry_path"}),
            "metrics": {
                "steps": sum(e.type == "llm.call" and e.agent_id == "lead" for e in events),
                "generated_tokens": sum((e.payload.get("completion_tokens") or 0) for e in events if e.type == "llm.call"),
                "repairs": sum(e.type == "tool.repair" for e in events),
                "subagents": sum(e.type == "subagent.spawned" for e in events),
            },
        }

    def registry(session_id: UUID) -> Registry:
        item = sessions.get(session_id)
        path = item.result.registry_path if item.result else None
        if path is None or not path.is_file():
            raise HTTPException(404, "No revision registry for this session")
        return Registry(path, readonly=True)

    @app.get("/tools")
    def tools(session_id: UUID):
        return registry(session_id).tools()

    @app.get("/tools/{name}/versions")
    def versions(name: str, session_id: UUID, before: str | None = None, after: str | None = None):
        db = registry(session_id)
        if bool(before) != bool(after):
            raise HTTPException(422, "Provide both revisions to compare")
        entries = [{"version": v, "lifecycle": db.lifecycle(name, v), "revision": db.get(name, v)}
                   for v in db.versions(name)]
        try:
            diff = db.diff(name, before, after) if before and after else None
        except RegistryError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"versions": entries, "diff": diff}

    @app.get("/results")
    def results():
        return sorted(path.parent.name for path in results_dir.glob("*/summary.json"))

    @app.get("/results/{grid}")
    def grid_result(grid: str):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", grid):
            raise HTTPException(404, "Unknown experiment grid")
        path = results_dir / grid / "summary.json"
        if not path.is_file():
            raise HTTPException(404, "Unknown experiment grid")
        return json.loads(path.read_text(encoding="utf-8"))

    return app
