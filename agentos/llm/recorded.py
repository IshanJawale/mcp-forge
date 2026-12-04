"""Recorded model replies (TEAM.md I16): turn a run's event log back into `FakeLLM` replies.

Live runs happen only on Ishan's laptop (TEAM.md, Machines). Their JSONL event logs already hold every
`llm.call` result (PLAN §16), so a recording is just an event log committed under `tests/fixtures/llm/`.
Soham's harness, prompt and controller tests replay them on any machine, without a model:

    FakeLLM(recorded_replies(Path("tests/fixtures/llm/builder-small/shopsim-platinum-maharashtra.jsonl")))
"""

from __future__ import annotations

import json
from pathlib import Path

from agentos.llm import LLMResult


def recorded_replies(log: Path, *, agent_id: str | None = None) -> list[LLMResult]:
    """Successful `llm.call` results in log order, optionally only one agent's (failed calls are skipped)."""
    replies: list[LLMResult] = []
    for line in log.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") != "llm.call" or "error" in event.get("payload", {}):
            continue
        if agent_id is not None and event.get("agent_id") != agent_id:
            continue
        replies.append(LLMResult.model_validate(event["payload"]))
    return replies
