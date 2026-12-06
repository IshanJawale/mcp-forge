"""Guided research (PLAN §8, §10): the harness, not the lead, runs RESEARCH as fixed scoped subagents.

A small lead model is bad at open-ended research: in the FactorySim runs it rewrote one note 26 times,
searched the docs 116 times or never chose start_spec (TASK I19). Here the harness asks a few fixed
questions derived from the objective. For each it retrieves the docs itself (no model) and starts one
researcher subagent that sees only that question and those chunks, and answers in one short cited note.
One public GET confirms the API. The notes and chunks become the lead's memory and knowledge, and the run
moves to SPEC without the lead having to decide when it has read enough.

Owner: Soham (harness, TEAM.md); added with Ishan's FactorySim recovery work, flagged in TASK.md.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agentos.events import EventBus
from agentos.llm import CompletionClient, LLMError
from agentos.rag.index import Chunk, DocsError, DocsIndex
from agentos.schemas.actions import Note, Phase

_PROMPT = (Path(__file__).parents[1] / "subagents" / "prompts" / "research_question.md").read_text(encoding="utf-8")
_NOTE = TypeAdapter(Note)
_NOTE_SCHEMA = _NOTE.json_schema()
NOTE_MAX_TOKENS = 256  # one 50-word note; a cap stops a runaway answer at the source


@dataclass(frozen=True)
class Question:
    key: str
    text: str
    query: str
    also: str | None = None  # a second retrieval (its top chunk), e.g. the rules for the endpoint question


@dataclass(frozen=True)
class Answer:
    question: Question
    agent_id: str
    note: Note | None
    chunks: tuple[Chunk, ...]
    tokens: int


def questions_for(task: str) -> list[Question]:
    """The fixed research questions for one write objective; only the retrieval queries depend on it."""
    return [
        Question("endpoints", "Which documented write endpoints (method and full path) can make the change this "
                 "objective needs? Name each one. Leave out any endpoint the rules in the docs forbid for it.",
                 task, also=f"{task} rules must not forbidden"),
        Question("auth", "How does every request authenticate? Name the exact header or token flow.",
                 "authentication API key header token"),
        Question("rules", "Which rules, limits or safety constraints must the change respect?",
                 f"{task} rules limits constraints"),
        Question("request", "What must a write request send (body fields, Idempotency-Key header) and what "
                 "does it return?", f"{task} request body idempotency response"),
    ]


def _user_message(task: str, question: Question, chunks: list[Chunk]) -> str:
    docs = "\n\n".join(f"[doc:{chunk.chunk_id}]\n{chunk.text[:900]}" for chunk in chunks) or "(no matching docs)"
    return f"Objective: {task}\nQuestion: {question.text}\nDOCS:\n{docs}"


async def ask(
    question: Question, agent_id: str, task: str, model: CompletionClient, docs: DocsIndex, events: EventBus,
) -> Answer:
    """One scoped researcher: retrieve for its question, answer in one note, cite only what it was shown."""
    try:
        chunks = docs.search(question.query, 3)
        if question.also:
            seen = {chunk.chunk_id for chunk in chunks}
            chunks += [chunk for chunk in docs.search(question.also, 3) if chunk.chunk_id not in seen][:1]
    except DocsError:
        chunks = []
    events.emit("subagent.spawned", agent_id=agent_id, phase=Phase.RESEARCH, payload={
        "archetype": "researcher", "scope": f"question:{question.key}", "brief": question.text,
        "budget": {"steps": 1, "generated_tokens": NOTE_MAX_TOKENS, "probes": 0},
        "reason": "Guided research: one scoped question per researcher",
    })
    events.emit("docs.retrieved", agent_id=agent_id, phase=Phase.RESEARCH,
                payload={"chunk_ids": [chunk.chunk_id for chunk in chunks], "action": "search_docs"})
    note, tokens, reason = None, 0, None
    try:
        reply = await model.complete([{"role": "system", "content": _PROMPT},
                                      {"role": "user", "content": _user_message(task, question, chunks)}],
                                     _NOTE_SCHEMA, phase=Phase.RESEARCH)
        tokens = reply.completion_tokens if reply.completion_tokens is not None else len(reply.text)
        note = _NOTE.validate_json(reply.text)
        shown = {f"doc:{chunk.chunk_id}" for chunk in chunks} | {chunk.chunk_id for chunk in chunks}
        note = note.model_copy(update={"sources": [s for s in note.sources if s in shown]})
        if not note.sources or "not in docs" in note.text.lower():
            note, reason = None, "The docs shown did not answer the question."
    except LLMError:
        reason = "Research model unavailable."
    except ValidationError as exc:
        reason = f"Invalid note: {exc.errors(include_input=False)[0]['msg']}"
    events.emit("subagent.completed", agent_id=agent_id, phase=Phase.RESEARCH, payload={
        "partial": note is None, "reason": reason, "question": question.key,
        "note": note.model_dump(mode="json") if note else None,
        "usage": {"steps": 1, "generated_tokens": tokens, "probes": 0},
    })
    return Answer(question, agent_id, note, tuple(chunks), tokens)


async def guided_research(
    task: str, model_for: Callable[[str], CompletionClient], docs: DocsIndex, events: EventBus,
    questions: list[Question] | None = None,
) -> list[Answer]:
    """Run every question's researcher in parallel (the builder server has parallel slots). `questions`
    replaces the fixed ones (a demo playbook's objective-specific questions)."""
    jobs = []
    for number, question in enumerate(questions or questions_for(task), start=1):
        agent_id = f"researcher-{number}"
        model = model_for(agent_id)
        tuned = getattr(model, "tuned", None)
        if callable(tuned):
            model = tuned(max_tokens=NOTE_MAX_TOKENS)
        jobs.append(ask(question, agent_id, task, model, docs, events))
    return list(await asyncio.gather(*jobs))


def note_line(answer: Answer) -> str:
    """How an answer enters the lead's memory: the question, the cited answer."""
    assert answer.note is not None
    return f"[{answer.question.key}] {answer.note.text} ({', '.join(answer.note.sources)})"


def summary(answers: list[Answer]) -> str:
    return json.dumps({a.question.key: bool(a.note) for a in answers})
