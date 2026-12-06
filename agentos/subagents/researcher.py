"""Scoped, read-only researcher with typed evidence and partial results."""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from agentos.controller import BudgetLeft
from agentos.events import EventBus
from agentos.harness.shop_probe import ProbeError
from agentos.llm import CompletionClient, LLMError
from agentos.rag.index import Chunk, DocsError, DocsIndex
from agentos.schemas.actions import (
    PUBLIC_RESOURCE_PATTERN,
    ApiProbe,
    GiveUp,
    Note,
    Phase,
    ReadDoc,
    SearchDocs,
    SubagentTask,
)
from agentos.schemas.results import ResearchNotes

_RESOURCE = re.compile(r"[a-z][a-z0-9_-]*")
_PROMPT = (Path(__file__).with_name("prompts") / "researcher.md").read_text(encoding="utf-8")


class ResearchError(ValueError):
    """An invalid scope, spawn, or wait request."""


class Probe(Protocol):
    async def get(self, path: str, params: dict[str, str]) -> dict: ...


def resources_for(task: SubagentTask) -> frozenset[str]:
    prefix, sep, raw = task.scope.partition(":")
    names = [item.strip() for item in raw.split(",")]
    if prefix != "docs" or not sep or not all(_RESOURCE.fullmatch(item) for item in names):
        raise ResearchError("Use a scope such as docs:orders,refunds with plain resource names.")
    if len(set(names)) != len(names):
        raise ResearchError("A research scope must list each resource only once.")
    return frozenset(names)


def _resource(path: str) -> str:
    parts = path.strip("/").split("/")
    return parts[1] if len(parts) > 1 and parts[0] in {"v1", "v2"} else parts[0]


def _doc_resource(page: str) -> str:
    return PurePosixPath(page.partition("#")[0]).stem


class SubmitResearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["submit"]
    notes: ResearchNotes


ResearchAction = Annotated[SearchDocs | ReadDoc | ApiProbe | Note | SubmitResearch | GiveUp, Field(discriminator="type")]
_ACTIONS = TypeAdapter(ResearchAction)
_ACTION_SCHEMA = _ACTIONS.json_schema()


class ResearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    notes: ResearchNotes
    partial: bool
    usage: BudgetLeft
    reason: str | None = None


async def research(
    agent_id: str, task: SubagentTask, scope: frozenset[str], budget: BudgetLeft, timeout_s: float,
    model: CompletionClient, docs: DocsIndex, probe: Probe, events: EventBus,
) -> ResearchResult:
    recent: deque[str] = deque(maxlen=6)
    sources: dict[str, None] = {}
    steps = tokens = probes = 0
    confirmed: set[str] = set()
    reason = "Research budget exhausted."

    def reject(message: str) -> None:
        recent.append(message)
        events.emit("action.rejected", agent_id=agent_id, phase=Phase.RESEARCH, payload={"reason": message})

    try:
        async with asyncio.timeout(timeout_s):
            for step in range(budget.steps):
                steps = step + 1
                try:
                    reply = await model.complete([
                        {"role": "system", "content": _PROMPT},
                        {"role": "user", "content": (
                            f"Scope: {', '.join(sorted(scope))}\nBrief: {task.brief}\n"
                            f"Available sources: {', '.join(list(sources)[-12:])}\n"
                            f"Recent observations:\n" + "\n".join(recent)
                        )},
                    ], _ACTION_SCHEMA, phase=Phase.RESEARCH)
                except LLMError:
                    reason = "Research model unavailable."
                    break
                tokens += reply.completion_tokens if reply.completion_tokens is not None else len(reply.text.encode())
                if tokens > budget.generated_tokens:
                    break
                try:
                    action = _ACTIONS.validate_json(reply.text)
                except ValidationError as exc:
                    reject(exc.errors(include_input=False)[0]["msg"])
                    continue
                events.emit("action.proposed", agent_id=agent_id, phase=Phase.RESEARCH,
                            payload=action.model_dump(mode="json"))
                if isinstance(action, GiveUp):
                    reason = action.reason
                    break
                if isinstance(action, SubmitResearch):
                    cited = set(action.notes.sources)
                    if not (cited <= sources.keys() and cited & confirmed and any(ref.startswith("doc:") for ref in cited)):
                        reject("Cite a document and a successful public GET from this research task.")
                    elif any(not re.fullmatch(PUBLIC_RESOURCE_PATTERN, item.path) or _resource(item.path) not in scope
                             for item in action.notes.endpoints):
                        reject("Submit only endpoints within your scope.")
                    else:
                        return ResearchResult(notes=action.notes, partial=False,
                                              usage=BudgetLeft(steps=steps, generated_tokens=tokens, probes=probes))
                elif isinstance(action, Note):
                    if not action.sources or not set(action.sources) <= sources.keys():
                        reject("Cite a document or probe from this research task.")
                    else:
                        recent.append(action.text[:800])
                elif isinstance(action, ApiProbe):
                    if _resource(action.path) not in scope:
                        reject("Probe only public resources in your assigned scope.")
                        continue
                    if probes >= budget.probes:
                        reject("Public GET budget exhausted.")
                        continue
                    probes += 1
                    try:
                        observed = await probe.get(action.path, action.params)
                    except ProbeError as exc:
                        reject(str(exc))
                        continue
                    event = events.emit("api.probe", agent_id=agent_id, phase=Phase.RESEARCH, payload={
                        "path": action.path, "params": action.params, "observation": observed,
                    })
                    reference = f"event:{event.seq}"
                    sources[reference] = None
                    recent.append(f"{reference} GET {action.path} {json.dumps(observed)[:800]}")
                    if 200 <= observed["status"] < 300:
                        confirmed.add(reference)
                else:
                    chunks: list[Chunk]
                    try:
                        if isinstance(action, ReadDoc):
                            if _doc_resource(action.chunk_id) not in scope:
                                reject("Read only documentation pages in your assigned scope.")
                                continue
                            chunks = [docs.read(action.chunk_id)]
                        else:
                            chunks = docs.search(action.query, 12)
                    except DocsError:
                        reject("The requested documentation chunk was unavailable.")
                        continue
                    limit = min(action.k, 3) if isinstance(action, SearchDocs) else 1
                    scoped = [chunk for chunk in chunks if _doc_resource(chunk.page) in scope][:limit]
                    for chunk in scoped:
                        reference = f"doc:{chunk.chunk_id}"
                        sources[reference] = None
                        correction = f"Verified correction: {chunk.correction}\n" if chunk.correction else ""
                        recent.append(f"{reference} {correction}{chunk.text[:700]}")
                    events.emit("docs.retrieved", agent_id=agent_id, phase=Phase.RESEARCH,
                                payload={"chunk_ids": [chunk.chunk_id for chunk in scoped], "action": action.type})
                    if not scoped:
                        recent.append("No matching documentation in your scope.")
    except TimeoutError:
        reason = "Research timed out."

    return ResearchResult(
        notes=ResearchNotes(endpoints=[], auth="", pagination="", limits="", conventions="",
                            gotchas=list(recent)[-3:], contradictions=[], sources=list(sources)[-12:]),
        partial=True, usage=BudgetLeft(steps=steps, generated_tokens=tokens, probes=probes), reason=reason,
    )
