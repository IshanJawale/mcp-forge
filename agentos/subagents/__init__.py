"""Parallel scoped worker management (PLAN §10).

Owner: Soham (TEAM.md S8).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from agentos.controller import BudgetLeft
from agentos.events import EventBus
from agentos.llm import CompletionClient
from agentos.rag.index import DocsIndex
from agentos.schemas.actions import Phase, SubagentTask
from agentos.subagents.researcher import Probe, ResearchError, ResearchResult, research, resources_for
from agentos.subagents.tool_workers import ToolWorkerResult, WorkInput, do_tool_work

MAX_WORKERS = 3


@dataclass(frozen=True)
class Assignment:
    task: SubagentTask
    scope: frozenset[str]
    budget: BudgetLeft
    phase: Phase
    inputs: WorkInput | None = None


@dataclass
class _Job:
    assignment: Assignment
    future: asyncio.Task[ResearchResult | ToolWorkerResult]


class SubagentManager:
    """Own child tasks for one run. Only explicit collection releases results and budget reservations."""

    def __init__(
        self, model_for: Callable[[str], CompletionClient], docs: DocsIndex, probe_for: Callable[[], Probe],
        events: EventBus, *, timeout_s: float = 90,
    ) -> None:
        self._model_for = model_for
        self._docs = docs
        self._probe_for = probe_for
        self._events = events
        self._timeout_s = timeout_s
        self._jobs: dict[str, _Job] = {}
        self._next_id = 1
        self._used = BudgetLeft(steps=0, generated_tokens=0, probes=0)

    @property
    def open_count(self) -> int:
        return len(self._jobs)

    @property
    def pending_ids(self) -> tuple[str, ...]:
        return tuple(self._jobs)

    def has_role(self, archetype: str) -> bool:
        return any(job.assignment.task.archetype == archetype for job in self._jobs.values())

    @property
    def committed(self) -> BudgetLeft:
        reservations = [job.assignment.budget for job in self._jobs.values()]
        return BudgetLeft(
            steps=self._used.steps + sum(item.steps for item in reservations),
            generated_tokens=self._used.generated_tokens + sum(item.generated_tokens for item in reservations),
            probes=self._used.probes + sum(item.probes for item in reservations),
        )

    def plan(
        self, tasks: Sequence[SubagentTask], remaining: BudgetLeft, total_steps: int,
        *, phase: Phase = Phase.RESEARCH, inputs: WorkInput | None = None,
    ) -> list[Assignment]:
        if not 1 <= len(tasks) <= MAX_WORKERS or len(tasks) + self.open_count > MAX_WORKERS:
            raise ResearchError("At most three workers can be active or waiting to be collected.")
        if remaining.steps * 10 < total_steps * 3:
            raise ResearchError("At least 30% of the original step budget is required to spawn.")
        if sum(task.budget_steps for task in tasks) >= remaining.steps:
            raise ResearchError("Worker allocations must leave the lead a step to collect results.")
        active = set().union(*(job.assignment.scope for job in self._jobs.values()))
        tokens = min(1536, remaining.generated_tokens // (2 * len(tasks)))
        probes = min(4, remaining.probes // (2 * len(tasks)))
        if tokens == 0 or (phase == Phase.RESEARCH and probes == 0):
            raise ResearchError("Keep enough token and probe budget for the lead and its workers.")
        roles = {Phase.RESEARCH: {"researcher"}, Phase.BUILD: {"builder", "test_writer"}, Phase.REPAIR: {"debugger"}}
        assignments = []
        for task in tasks:
            if task.archetype not in roles.get(phase, set()):
                raise ResearchError("This worker archetype is unavailable in the current phase.")
            if phase == Phase.RESEARCH:
                scope = resources_for(task)
            else:
                if inputs is None or task.scope != f"tool:{inputs.spec.tool_name}":
                    raise ResearchError("Use tool:<name> for the current tool.")
                scope = frozenset({f"{task.scope}:{task.archetype}"})
            if active & scope:
                raise ResearchError("Worker scopes may not overlap.")
            active.update(scope)
            assignments.append(Assignment(
                task, scope, BudgetLeft(steps=task.budget_steps, generated_tokens=tokens,
                                        probes=probes if phase == Phase.RESEARCH else 0), phase, inputs,
            ))
        return assignments

    def spawn(self, assignments: Sequence[Assignment], reason: str) -> list[str]:
        spawned = []
        for assignment in assignments:
            agent_id = f"{assignment.task.archetype}-{self._next_id}"
            self._next_id += 1
            model = self._model_for(agent_id)
            future = asyncio.create_task(self._run(agent_id, assignment, model))
            self._jobs[agent_id] = _Job(assignment, future)
            spawned.append(agent_id)
            self._events.emit("subagent.spawned", agent_id=agent_id, phase=assignment.phase, payload={
                "archetype": assignment.task.archetype, "scope": assignment.task.scope, "brief": assignment.task.brief,
                "budget": assignment.budget.model_dump(mode="json"), "reason": reason,
            })
        return spawned

    async def _run(
        self, agent_id: str, assignment: Assignment, model: CompletionClient,
    ) -> ResearchResult | ToolWorkerResult:
        result: ResearchResult | ToolWorkerResult
        if assignment.inputs is None:
            result = await research(agent_id, assignment.task, assignment.scope, assignment.budget,
                                    self._timeout_s, model, self._docs, self._probe_for(), self._events)
        else:
            result = await do_tool_work(agent_id, assignment.task, assignment.inputs, assignment.budget,
                                        self._timeout_s, model, self._events)
        self._events.emit("subagent.completed", agent_id=agent_id, phase=assignment.phase,
                          payload=result.model_dump(mode="json"))
        return result

    async def wait(self, ids: Sequence[str]) -> dict[str, ResearchResult | ToolWorkerResult]:
        if not ids or len(set(ids)) != len(ids) or any(agent_id not in self._jobs for agent_id in ids):
            raise ResearchError("Wait for distinct worker IDs from the current run.")
        results = await asyncio.gather(*(self._jobs[agent_id].future for agent_id in ids))
        for agent_id, result in zip(ids, results, strict=True):
            del self._jobs[agent_id]
            self._used = BudgetLeft(
                steps=self._used.steps + result.usage.steps,
                generated_tokens=self._used.generated_tokens + result.usage.generated_tokens,
                probes=self._used.probes + result.usage.probes,
            )
        return dict(zip(ids, results, strict=True))

    async def close(self) -> None:
        for job in self._jobs.values():
            job.future.cancel()
        await asyncio.gather(*(job.future for job in self._jobs.values()), return_exceptions=True)
        for agent_id, job in self._jobs.items():
            if job.future.cancelled():
                self._events.emit("subagent.completed", agent_id=agent_id, phase=job.assignment.phase,
                                  payload={"partial": True, "reason": "Run ended before the worker completed."})
        self._jobs.clear()
