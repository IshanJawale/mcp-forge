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

MAX_WORKERS = 3


@dataclass(frozen=True)
class ResearchAssignment:
    task: SubagentTask
    scope: frozenset[str]
    budget: BudgetLeft


@dataclass
class _Job:
    assignment: ResearchAssignment
    future: asyncio.Task[ResearchResult]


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

    @property
    def committed(self) -> BudgetLeft:
        reservations = [job.assignment.budget for job in self._jobs.values()]
        return BudgetLeft(
            steps=self._used.steps + sum(item.steps for item in reservations),
            generated_tokens=self._used.generated_tokens + sum(item.generated_tokens for item in reservations),
            probes=self._used.probes + sum(item.probes for item in reservations),
        )

    def plan(self, tasks: Sequence[SubagentTask], remaining: BudgetLeft, total_steps: int) -> list[ResearchAssignment]:
        if not 1 <= len(tasks) <= MAX_WORKERS or len(tasks) + self.open_count > MAX_WORKERS:
            raise ResearchError("At most three research tasks can be active or waiting to be collected.")
        if remaining.steps * 10 < total_steps * 3:
            raise ResearchError("At least 30% of the original step budget is required to spawn.")
        if sum(task.budget_steps for task in tasks) >= remaining.steps:
            raise ResearchError("Research allocations must leave the lead a step to collect results.")
        active = set().union(*(job.assignment.scope for job in self._jobs.values()))
        tokens = min(1536, remaining.generated_tokens // (2 * len(tasks)))
        probes = min(4, remaining.probes // (2 * len(tasks)))
        if tokens == 0 or probes == 0:
            raise ResearchError("Keep enough token and probe budget for both the researchers and the lead.")
        assignments = []
        for task in tasks:
            if task.archetype != "researcher":
                raise ResearchError("Only the researcher archetype is available.")
            scope = resources_for(task)
            if active & scope:
                raise ResearchError("Research scopes may not overlap.")
            active.update(scope)
            assignments.append(ResearchAssignment(
                task, scope, BudgetLeft(steps=task.budget_steps, generated_tokens=tokens, probes=probes),
            ))
        return assignments

    def spawn(self, assignments: Sequence[ResearchAssignment], reason: str) -> list[str]:
        spawned = []
        for assignment in assignments:
            agent_id = f"researcher-{self._next_id}"
            self._next_id += 1
            model = self._model_for(agent_id)
            probe = self._probe_for()
            future = asyncio.create_task(self._run(agent_id, assignment, model, probe))
            self._jobs[agent_id] = _Job(assignment, future)
            spawned.append(agent_id)
            self._events.emit("subagent.spawned", agent_id=agent_id, phase=Phase.RESEARCH, payload={
                "archetype": "researcher", "scope": assignment.task.scope, "brief": assignment.task.brief,
                "budget": assignment.budget.model_dump(mode="json"), "reason": reason,
            })
        return spawned

    async def _run(
        self, agent_id: str, assignment: ResearchAssignment, model: CompletionClient, probe: Probe,
    ) -> ResearchResult:
        result = await research(agent_id, assignment.task, assignment.scope, assignment.budget,
                                self._timeout_s, model, self._docs, probe, self._events)
        self._events.emit("subagent.completed", agent_id=agent_id, phase=Phase.RESEARCH,
                          payload=result.model_dump(mode="json"))
        return result

    async def wait(self, ids: Sequence[str]) -> dict[str, ResearchResult]:
        if not ids or len(set(ids)) != len(ids) or any(agent_id not in self._jobs for agent_id in ids):
            raise ResearchError("Wait for distinct research IDs from the current run.")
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
                self._events.emit("subagent.completed", agent_id=agent_id, phase=Phase.RESEARCH,
                                  payload={"partial": True, "reason": "Run ended before research completed."})
        self._jobs.clear()
