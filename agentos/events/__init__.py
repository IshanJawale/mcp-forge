"""Session event envelopes and sinks. Owner: Soham (TEAM.md, PLAN.md §16)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentos.schemas.actions import Phase

EventType = Literal[
    "session.started", "phase.changed", "decision.made", "llm.call",
    "action.proposed", "action.rejected", "docs.retrieved", "api.probe", "note.added",
    "subagent.spawned", "subagent.completed", "tool.spec_written", "tool.code_written",
    "tool.tests_written", "tool.static_check", "tool.test_run", "tool.diagnosis", "tool.repair",
    "tool.registered", "tool.called", "tool.result", "doc.correction_accepted",
    "app.version_changed", "run.submitted", "run.gave_up", "verifier.result", "budget.warning",
    "env.reset", "env.app_ready",  # control plane (SimEnv / Env Manager, PLAN §14.1, §17.1)
    "env.twin",  # control plane: compact live-plant snapshot (FactorySim digital twin, replayable)
]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    session_id: UUID
    agent_id: str
    seq: int = Field(ge=1)
    ts: datetime
    type: EventType
    phase: Phase | None = None
    payload: dict[str, JsonValue] = Field(default_factory=dict)


class JsonlSink:
    """Append one complete event per line to a fresh session log."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=False)

    def __call__(self, event: Event) -> None:
        with self.path.open("a", encoding="utf-8") as log:
            log.write(event.model_dump_json() + "\n")


class EventBus:
    """One ordered event stream per session. Use list.append for an in-memory sink."""

    def __init__(self, session_id: UUID, sink: Callable[[Event], None]) -> None:
        self.session_id = session_id
        self._sink = sink
        self._seq = 0

    def emit(
        self,
        event_type: EventType,
        *,
        agent_id: str = "lead",
        phase: Phase | None = None,
        payload: dict[str, JsonValue] | None = None,
    ) -> Event:
        event = Event(
            event_id=uuid4(),
            session_id=self.session_id,
            agent_id=agent_id,
            seq=self._seq + 1,
            ts=datetime.now(UTC),
            type=event_type,
            phase=phase,
            payload={} if payload is None else payload,
        )
        self._sink(event)
        self._seq = event.seq
        return event
