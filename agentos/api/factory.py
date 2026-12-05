"""Control API extensions for FactorySim live digital twin and FORGE chat orchestration."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from agentos.events import Event, EventBus, JsonlSink
from agentos.factory_agent import (
    BUILTIN_MCP_TOOLS,
    DEFAULT_LLM_URL,
    ChatTurnOutcome,
    build_factory_docs,
    run_factory_chat,
)
from agentos.registry import Registry
from factorysim.api import create_factory_router
from factorysim.engine import FactorySimEngine, FactorySimError


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=1000)


class FactoryResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int = 42
    clear_generated_tools: bool = True


class ChatSessionState(BaseModel):
    session_id: UUID
    message: str
    status: Literal["RUNNING", "COMPLETED", "ERROR"] = "RUNNING"
    execution_mode: str = "pending"
    model_name: str = ""
    reply: str = ""
    error: str | None = None
    components_used: list[str] = Field(default_factory=list)
    retrieved_docs: list[dict[str, Any]] = Field(default_factory=list)
    api_calls: list[dict[str, Any]] = Field(default_factory=list)
    generated_tool: dict[str, Any] | None = None
    verdict: dict[str, Any] | None = None


class FactoryControlHub:
    """Owns the live FactorySim instance, SSE subscribers, and FORGE chat sessions."""

    def __init__(self, data_dir: Path, *, seed: int = 42, llm_base_url: str = DEFAULT_LLM_URL) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.engine = FactorySimEngine(seed=seed)
        self.llm_base_url = llm_base_url
        self.registry_path = self.data_dir / "factory_tools.sqlite"
        self.registry = Registry(self.registry_path)
        self.sessions: dict[UUID, ChatSessionState] = {}
        self.session_events: dict[UUID, list[Event]] = {}
        self.session_tasks: dict[UUID, asyncio.Task[None]] = {}
        self._state_subscribers: set[asyncio.Queue[str]] = set()
        self._ticker_task: asyncio.Task[None] | None = None

    def broadcast_state(self) -> None:
        payload = self.engine.snapshot().model_dump_json()
        for queue in list(self._state_subscribers):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with suppress(asyncio.QueueFull):
                queue.put_nowait(payload)

    async def start_ticker(self) -> None:
        if self._ticker_task is not None and not self._ticker_task.done():
            return

        async def _loop() -> None:
            while True:
                interval = max(0.18, 0.95 / max(0.25, self.engine.speed_multiplier))
                await asyncio.sleep(interval)
                if self.engine.running:
                    self.engine.step(1)
                    self.broadcast_state()

        self._ticker_task = asyncio.create_task(_loop())

    async def stop_ticker(self) -> None:
        if self._ticker_task is not None:
            self._ticker_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._ticker_task
            self._ticker_task = None
        for task in list(self.session_tasks.values()):
            task.cancel()
        if self.session_tasks:
            await asyncio.gather(*self.session_tasks.values(), return_exceptions=True)

    def reset_all(self, *, seed: int = 42, clear_generated_tools: bool = True) -> dict[str, Any]:
        snap = self.engine.reset(seed=seed)
        if clear_generated_tools:
            if self.registry_path.exists():
                self.registry_path.unlink()
            self.registry = Registry(self.registry_path)
        self.broadcast_state()
        return snap.model_dump(mode="json")

    def start_chat(self, message: str) -> ChatSessionState:
        session_id = uuid4()
        state = ChatSessionState(session_id=session_id, message=message)
        self.sessions[session_id] = state
        self.session_events[session_id] = []
        log_path = self.data_dir / "factory_runs" / f"{session_id}.jsonl"
        jsonl = JsonlSink(log_path)

        def sink(event: Event) -> None:
            jsonl(event)
            self.session_events[session_id].append(event)

        bus = EventBus(session_id, sink)

        async def _run() -> None:
            try:
                outcome: ChatTurnOutcome = await run_factory_chat(
                    message=message,
                    engine=self.engine,
                    session_id=session_id,
                    bus=bus,
                    registry=self.registry,
                    on_state_change=self.broadcast_state,
                    llm_base_url=self.llm_base_url,
                )
                state.status = "COMPLETED"
                state.execution_mode = outcome.execution_mode
                state.model_name = outcome.model_name
                state.reply = outcome.reply
                state.components_used = outcome.components_used
                state.retrieved_docs = outcome.retrieved_docs
                state.api_calls = outcome.api_calls
                state.generated_tool = outcome.generated_tool
                state.verdict = outcome.verdict
                self.broadcast_state()
            except asyncio.CancelledError:
                state.status = "ERROR"
                state.error = "Cancelled"
                raise
            except Exception as exc:
                state.status = "ERROR"
                state.error = str(exc)
            finally:
                self.session_tasks.pop(session_id, None)

        self.session_tasks[session_id] = asyncio.create_task(_run())
        return state


def mount_factory_routes(app: FastAPI, *, data_dir: Path, hub: FactoryControlHub | None = None) -> FactoryControlHub:
    """Attach FactorySim REST + SSE + FORGE chat routes to an existing FastAPI app."""
    factory_hub = hub or FactoryControlHub(data_dir=data_dir)
    app.state.factory_hub = factory_hub

    @app.exception_handler(FactorySimError)
    def handle_factory_error(_request: Request, exc: FactorySimError):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": exc.message}})

    router = create_factory_router(factory_hub.engine)
    app.include_router(router)

    # Broadcast state after mutating FactorySim POST actions
    @app.middleware("http")
    async def broadcast_factory_mutations(request: Request, call_next):
        response = await call_next(request)
        if request.method == "POST" and request.url.path.startswith("/v1/factory/") and response.status_code < 400:
            factory_hub.broadcast_state()
        return response

    @app.get("/v1/factory/stream")
    async def stream_factory_state(request: Request):
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=16)
        factory_hub._state_subscribers.add(queue)

        async def feed():
            try:
                yield f"data: {factory_hub.engine.snapshot().model_dump_json()}\n\n"
                while not await request.is_disconnected():
                    try:
                        data = await asyncio.wait_for(queue.get(), timeout=1.5)
                        yield f"data: {data}\n\n"
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                factory_hub._state_subscribers.discard(queue)

        return StreamingResponse(
            feed(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/factory/reset")
    def reset_factory_and_tools(body: FactoryResetRequest | None = None):
        req = body or FactoryResetRequest()
        return factory_hub.reset_all(seed=req.seed, clear_generated_tools=req.clear_generated_tools)

    @app.post("/factory/chat", status_code=202)
    async def launch_factory_chat(body: ChatRequest):
        return factory_hub.start_chat(body.message)

    @app.get("/factory/chat/{session_id}")
    def get_factory_chat(session_id: UUID):
        state = factory_hub.sessions.get(session_id)
        if state is None:
            raise HTTPException(404, "Unknown chat session")
        return state

    @app.get("/factory/chat/{session_id}/events")
    async def stream_factory_chat_events(session_id: UUID, request: Request, from_seq: int = 0):
        state = factory_hub.sessions.get(session_id)
        if state is None:
            raise HTTPException(404, "Unknown chat session")

        async def feed():
            cursor = max(0, from_seq)
            events = factory_hub.session_events[session_id]
            while not await request.is_disconnected():
                if cursor < len(events):
                    ev = events[cursor]
                    cursor += 1
                    yield f"id: {ev.seq}\ndata: {ev.model_dump_json()}\n\n"
                elif state.status != "RUNNING":
                    yield f"event: finished\ndata: {state.model_dump_json()}\n\n"
                    return
                else:
                    yield ": waiting\n\n"
                    await asyncio.sleep(0.15)

        return StreamingResponse(
            feed(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/factory/tools")
    def list_factory_tools():
        db = factory_hub.registry
        generated = []
        for name in db.tools():
            revisions = []
            for ver in db.versions(name):
                rev = db.get(name, ver)
                if rev is not None:
                    revisions.append({
                        "version": ver,
                        "lifecycle": db.lifecycle(name, ver),
                        "model": rev.model,
                        "passed": rev.report.passed,
                        "passed_count": rev.report.passed_count,
                        "total": rev.report.total,
                        "results": [r.model_dump(mode="json") for r in rev.report.results],
                        "findings": [f.model_dump(mode="json") for f in rev.report.static_findings],
                        "slots": rev.slots,
                    })
            generated.append({"name": name, "revisions": revisions})
        return {"builtin": BUILTIN_MCP_TOOLS, "generated": generated, "timestamp": datetime.now(UTC).isoformat()}

    @app.get("/factory/docs")
    def list_factory_docs(q: str | None = None):
        docs = build_factory_docs()
        if q:
            return [c.model_dump(mode="json") for c in docs.search(q, k=4)]
        return [c.model_dump(mode="json") for c in docs.chunks]

    return factory_hub
