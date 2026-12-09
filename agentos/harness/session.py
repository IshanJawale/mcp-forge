"""Shared model turn, budgets, and observations for lead-agent runs."""

from __future__ import annotations

import json
from collections import Counter, deque
from typing import Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from agentos.controller import BudgetLeft, Controller, ControllerState, Decider, ErrorCategory, ObjectiveLevel
from agentos.events import EventBus
from agentos.harness.shop_probe import ProbeError
from agentos.llm import CompletionClient, LLMError, Message
from agentos.rag.index import Chunk, DocsError, DocsIndex
from agentos.schemas.actions import (
    Action,
    ApiProbe,
    Note,
    Phase,
    ProposeDocCorrection,
    ReadDoc,
    SearchDocs,
    SpawnDebugger,
    action_schema,
    parse_action,
    parse_write_action,
    write_action_schema,
)
from agentos.schemas.results import RunOutcome
from agentos.subagents import SubagentManager

StopStatus = Literal["gave_up", "budget_exhausted"]



def schema_action_types(schema: dict) -> list[str]:
    """The action types a phase's action schema allows (named in rejections, so a small model can switch)."""
    if mapping := schema.get("discriminator", {}).get("mapping"):
        return list(mapping)
    const = schema.get("properties", {}).get("type", {}).get("const")
    return [const] if const else []

class Probe(Protocol):
    async def get(self, path: str, params: dict[str, str]) -> dict: ...


class RunBudget(BaseModel):
    steps: int = Field(default=20, ge=1)
    probes: int = Field(default=12, ge=1)
    generated_tokens: int = Field(default=2048, ge=1)
    time_s: int = Field(default=180, ge=1)


class RunStopped(RuntimeError):
    def __init__(self, status: StopStatus, reason: str) -> None:
        super().__init__(reason)
        self.status = status


class LeadSession:
    def __init__(
        self, model: CompletionClient, docs: DocsIndex, probe: Probe, events: EventBus, budget: RunBudget,
        *, mode: Literal["read_only", "write"], decider: Decider | None = None,
        subagents: SubagentManager | None = None,
    ) -> None:
        self.model = model
        self.docs = docs
        self.probe = probe
        self.events = events
        self.budget = budget
        self.mode = mode
        self.controller = Controller(events, decider)
        self.subagents = subagents
        self.phase = Phase.RESEARCH
        self.knowledge: dict[str, Chunk] = {}
        self.notes: deque[str] = deque(maxlen=12)
        self.allowed_types: list[str] = []
        self.recent: deque[str] = deque(maxlen=8)
        self.repeats: Counter[str] = Counter()
        self.probes = self.tokens = self.parse_failures = self.rejections = 0
        self.steps_used = self.repair_count = 0
        self.test_pass_ratio: float | None = None
        self.objective_level: ObjectiveLevel | None = None
        self.error_categories: deque[ErrorCategory] = deque(maxlen=3)

    def start(self, objective_id: str, level: ObjectiveLevel | None = None) -> None:
        self.objective_level = level
        self.events.emit("session.started", phase=self.phase, payload={
            "objective_id": objective_id, "mode": self.mode, "budget": self.budget.model_dump(),
        })

    async def next_action(self, messages: list[Message], step: int) -> Action | SpawnDebugger | None:
        self.steps_used = step + 1
        allow_give_up = (step + self.subagent_usage.steps) * 2 >= self.budget.steps
        if self.mode == "write":
            schema = write_action_schema(self.phase, allow_give_up=allow_give_up, research_subagents=self.subagents is not None)
        else:
            schema = action_schema(self.phase, allow_give_up=allow_give_up, read_only=True)
        self.allowed_types = schema_action_types(schema)
        try:
            response = await self.model.complete(messages, schema, phase=self.phase)
        except LLMError as exc:
            raise RunStopped("gave_up", str(exc)) from exc
        self.tokens += response.completion_tokens if response.completion_tokens is not None else len(response.text)
        if self.tokens + self.subagent_usage.generated_tokens > self.budget.generated_tokens:
            await self.controller.choose(self.controller_state(), "D4", ("give_up",))
            raise RunStopped("budget_exhausted", "Generated token budget exhausted")
        try:
            if self.mode == "write":
                action = parse_write_action(response.text, self.phase, allow_give_up=allow_give_up,
                                            research_subagents=self.subagents is not None)
            else:
                action = parse_action(response.text, self.phase, allow_give_up=allow_give_up, read_only=True)
        except ValidationError as exc:
            self.parse_failures += 1
            self.error_categories.append("invalid_action")
            err = exc.errors(include_input=False)[0]
            loc = ".".join(str(part) for part in err.get("loc", ()))
            reason = f"{loc}: {err['msg']}" if loc else err["msg"]
            if getattr(response, "finish_reason", None) == "length":
                reason = ("Your reply was cut off at the token limit. Send a much shorter action: no copied doc "
                          "text, short descriptions, small example args.")
            elif self.mode == "write":
                reason += f" (allowed in {self.phase.value}: {', '.join(self.allowed_types)})"
                if self.phase == Phase.SPEC:
                    reason += (". write_spec needs spec.tool_name, spec.server_name, spec.endpoints_used (1+) "
                               "and spec.examples (2+)")
            self.reject(reason)
            # A write run does not end on invalid replies: its stall watchdog takes the next step instead.
            stop = self.parse_failures >= 3 and self.mode != "write"
            await self.controller.choose(self.controller_state(), "D4", ("give_up",) if stop else ("continue",))
            if stop:
                raise RunStopped("gave_up", "Three consecutive invalid model actions") from exc
            return None

        self.parse_failures = 0
        payload = action.model_dump(mode="json")
        self.events.emit("action.proposed", phase=self.phase, payload=payload)
        signature = json.dumps(payload, sort_keys=True)
        self.repeats[signature] += 1
        if self.repeats[signature] >= 3:
            self.error_categories.append("repetition")
            others = [t for t in self.allowed_types if t != payload["type"]]
            self.reject("This action has already been tried twice. Try a different action"
                        + (f": {', '.join(others)}." if others else "."))
            await self.controller.choose(self.controller_state(), "D4", ("continue",))
            return None
        return action

    async def observe_probe(self, action: ApiProbe) -> bool:
        if self.budget_left().probes == 0:
            await self.controller.choose(self.controller_state(), "D4", ("give_up",))
            raise RunStopped("budget_exhausted", "Public GET budget exhausted")
        self.probes += 1
        try:
            observation = await self.probe.get(action.path, action.params)
        except ProbeError as exc:
            self.error_categories.append("probe")
            self.reject(str(exc))
            return False
        event = self.events.emit("api.probe", phase=self.phase, payload={
            "path": action.path, "params": action.params, "observation": observation,
        })
        # Put page count and cursor before the preview so they survive truncation.
        preview = {key: value for key, value in observation.items() if key != "sample"}
        if "sample" in observation:
            preview["sample"] = observation["sample"]
        self.recent.append(
            f"event:{event.seq} GET {action.path} {json.dumps(action.params)} {json.dumps(preview)[:800]}"
        )
        success = 200 <= observation["status"] < 300
        if not success:
            self.error_categories.append("probe")
        return success

    def observe_research(self, action: Action | SpawnDebugger) -> bool:
        """Record research actions. Only a successful public docs retrieval returns true."""
        if isinstance(action, Note):
            self.events.emit("note.added", phase=self.phase, payload={"text": action.text, "sources": action.sources})
            if self.mode == "write":
                self.notes.append(f"{action.text} ({', '.join(action.sources)})")
            else:
                self.recent.append(f"Note: {action.text}")
            return False
        if isinstance(action, ProposeDocCorrection):
            self._observe_correction(action)
            return False
        if isinstance(action, SearchDocs):
            try:
                chunks = self.docs.search(action.query, min(action.k, 3))
            except DocsError as exc:
                self.reject(exc.message)
                return False
        elif isinstance(action, ReadDoc):
            try:
                chunks = [self.docs.read(action.chunk_id)]
            except DocsError as exc:
                self.reject(exc.message)
                return False
        else:
            self.reject("Action unavailable in this harness.")
            return False
        for chunk in chunks:
            self._remember(chunk)
        ids = [chunk.chunk_id for chunk in chunks]
        self.events.emit("docs.retrieved", phase=self.phase, payload={"chunk_ids": ids, "action": action.type})
        self.recent.append(f"Docs retrieved: {', '.join(ids) if ids else 'no matches'}")
        return bool(chunks)

    def _remember(self, chunk: Chunk) -> None:
        self.knowledge.pop(chunk.chunk_id, None)
        self.knowledge[chunk.chunk_id] = chunk
        while len(self.knowledge) > 4:
            del self.knowledge[next(iter(self.knowledge))]

    def _observe_correction(self, action: ProposeDocCorrection) -> None:
        verdict = self.docs.propose_correction(action.chunk_id, action.claim, action.observed, action.evidence)
        if not verdict.accepted:
            self.reject(verdict.reason)
            return
        self._remember(self.docs.read(verdict.chunk_id))
        self.events.emit("doc.correction_accepted", phase=self.phase, payload=action.model_dump(mode="json"))
        self.recent.append(f"Verified correction accepted for {verdict.chunk_id}")

    def transition(self, after: Phase, reason: str) -> None:
        payload = {"previous": self.phase.value, "next": after.value, "reason": reason}
        self.controller.transition(self.controller_state(), after, reason)
        self.phase = after
        self.repeats.clear()
        self.events.emit("phase.changed", phase=self.phase, payload=payload)

    @property
    def subagent_usage(self) -> BudgetLeft:
        return self.subagents.committed if self.subagents is not None else BudgetLeft(steps=0, generated_tokens=0, probes=0)

    def budget_left(self) -> BudgetLeft:
        children = self.subagent_usage
        return BudgetLeft(
            steps=max(0, self.budget.steps - self.steps_used - children.steps),
            generated_tokens=max(0, self.budget.generated_tokens - self.tokens - children.generated_tokens),
            probes=max(0, self.budget.probes - self.probes - children.probes),
        )

    def controller_state(self) -> ControllerState:
        return ControllerState(
            phase=self.phase,
            steps_used=self.steps_used + self.subagent_usage.steps,
            budget_left=self.budget_left(),
            last_observations=tuple(list(self.recent)[-3:]),
            test_pass_ratio=self.test_pass_ratio,
            error_categories=tuple(self.error_categories),
            repair_count=self.repair_count,
            open_subagents=self.subagents.open_count if self.subagents else 0,
            objective_level_guess=self.objective_level,
        )

    def reject(self, reason: str) -> None:
        self.rejections += 1
        self.events.emit("action.rejected", phase=self.phase, payload={"reason": reason})
        self.recent.append(f"Rejected: {reason}")

    def finish(self, status: StopStatus, reason: str, *, tools_built: list[str] | None = None) -> RunOutcome:
        if status == "budget_exhausted":
            self.events.emit("budget.warning", phase=self.phase, payload={"reason": reason})
        self.events.emit("run.gave_up", phase=self.phase, payload={"status": status, "reason": reason})
        return RunOutcome(status=status, tools_built=tools_built or [], summary=reason, self_check="")
