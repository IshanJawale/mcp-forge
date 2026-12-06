"""Bound the single-lead write prompt by section (PLAN §9.4)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from pydantic import BaseModel, Field

from agentos.llm import Message
from agentos.rag.index import Chunk


class ContextLimits(BaseModel):
    """Estimated tokens per section, using a conservative UTF-8 byte allowance."""

    system: int = Field(default=600, ge=1)
    task: int = Field(default=200, ge=1)
    memory: int = Field(default=800, ge=1)
    knowledge: int = Field(default=2500, ge=1)
    artifacts: int = Field(default=1800, ge=1)
    recent: int = Field(default=1500, ge=1)
    attempts: int = Field(default=400, ge=1)


def _truncate(text: str, limit: int) -> str:
    encoded = text.encode()
    if len(encoded) <= limit:
        return text
    return encoded[:limit - 3].decode(errors="ignore") + "…"


def _section(entries: Iterable[str], tokens: int) -> str:
    remaining = tokens * 3
    parts = []
    for entry in entries:
        if remaining < 3:
            break
        if not entry:
            continue
        part = _truncate(entry, remaining)
        parts.append(part)
        remaining -= len(part.encode()) + 2
    return "\n\n".join(parts)


def write_messages(
    limits: ContextLimits, *, system: str, task: str, knowledge: Iterable[Chunk],
    artifacts: Iterable[str], memory: Iterable[str], recent: Iterable[str], attempts: Iterable[str],
) -> list[Message]:
    chunks = list(knowledge)
    docs = [f"Verified correction for {chunk.chunk_id}: {chunk.correction}" for chunk in chunks if chunk.correction]
    docs.extend(f"{chunk.chunk_id} ({chunk.heading})\n{chunk.text}" for chunk in chunks)
    sections: Mapping[str, tuple[Iterable[str], int]] = {
        "Working memory": (memory, limits.memory),
        "Public docs": (docs, limits.knowledge),
        "Tool artifacts": (artifacts, limits.artifacts),
        "Recent observations (newest first)": (recent, limits.recent),
        "Failed attempts (newest first)": (attempts, limits.attempts),
    }
    user = [_section([task], limits.task)]
    for label, (entries, limit) in sections.items():
        if content := _section(entries, limit):
            user.append(f"{label}:\n{content}")
    return [{"role": "system", "content": _section([system], limits.system)},
            {"role": "user", "content": "\n\n".join(user)}]
