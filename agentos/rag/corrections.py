"""Corrections memory (PLAN §12.2, TEAM.md I3): doc corrections are accepted only with matching evidence.

When the API contradicts a doc chunk (the docs say `min_delay_days`, the API's error hint lists
`min_delivery_delay_days`), the agent may propose a correction. It is accepted only if it is grounded:

1. **Evidence exists in this session:** every cited id resolves to an event in this session's log
   (by `event:<seq>`, `#<seq>`, `<seq>` or the full event_id), and at least one of them is an
   `api.probe`, a `tool.result`, or a **passing** `tool.test_run`. A probe that returned an error
   counts: error hints are where the truth often shows up.
2. **The observation is grounded in the evidence:** `observed` must name at least one concrete term
   (a backticked string, a snake_case or dotted identifier, an UPPER_CASE value, a number), and
   every such term must appear in the cited evidence. A small model can't invent a field name.
3. **The claim is about this chunk:** if `claim` names concrete terms, at least one appears in the chunk.
4. **It corrects something:** at least one observed term is absent from the chunk (else it only
   restates the docs).

The check is deterministic and LLM-free (CLAUDE.md integrity rule). Corrections are stored per app
version (a v1 correction is not shown on v2), reset between independent trials, and can be exported
and loaded for the opt-in reuse experiment (carry-over named in the experiment config).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from agentos.events import Event

EVIDENCE_TYPES = {"api.probe", "tool.result", "tool.test_run"}

# Concrete terms: `backticked`, snake_case / dotted identifiers, UPPER_CASE values, numbers.
_TERM = re.compile(r"`([^`]+)`|\b([A-Za-z][A-Za-z0-9]*(?:[._][A-Za-z0-9]+)+)\b|\b([A-Z][A-Z0-9_]+)\b|\b(\d+(?:\.\d+)?)\b")
_REF = re.compile(r"^(?:event:|#|e)?(\d+)$")
_GENERIC_CAPS = {"API", "HTTP", "HTTPS", "JSON", "URL", "ID", "IDS", "OK", "GET", "POST", "PUT", "PATCH", "DELETE",
                 "NOT", "AND", "OR", "THE", "DOCS", "NULL", "TRUE", "FALSE"}


def concrete_terms(text: str) -> set[str]:
    """Terms that make a statement checkable; backticked spans count as one term each."""
    terms: set[str] = set()
    for match in _TERM.finditer(text):
        quoted, identifier, caps, number = match.groups()
        if caps and caps in _GENERIC_CAPS:
            continue
        terms.add((quoted or identifier or caps or number).strip())
    return {t for t in terms if t}


def _parts(term: str) -> list[str]:
    """`delivery.delay_days` → [delivery, delay_days]; `status=DELIVERED` → [status, DELIVERED]."""
    return [p for p in re.split(r"[^A-Za-z0-9_]+", term) if p]


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[A-Za-z0-9_]+", text))


def _present(term: str, tokens: set[str]) -> bool:
    parts = _parts(term)
    return bool(parts) and all(p in tokens for p in parts)


class EvidenceLog:
    """Event sink that remembers this session's events so corrections can cite them.

    Use it as (or in front of) the bus sink: `EventBus(sid, EvidenceLog(JsonlSink(path)))`.
    """

    def __init__(self, inner: Callable[[Event], None] | None = None) -> None:
        self._inner = inner
        self._by_id: dict[str, Event] = {}
        self._by_seq: dict[int, Event] = {}

    def __call__(self, event: Event) -> None:
        self._by_id[str(event.event_id)] = event
        self._by_seq[event.seq] = event
        if self._inner is not None:
            self._inner(event)

    def get(self, ref: str) -> Event | None:
        ref = ref.strip()
        if match := _REF.match(ref):
            return self._by_seq.get(int(match.group(1)))
        try:
            return self._by_id.get(str(UUID(ref)))
        except ValueError:
            return None


def _is_evidence(event: Event) -> bool:
    if event.type == "tool.test_run":
        report: Any = event.payload.get("report", event.payload)
        if not isinstance(report, dict):
            return False
        passed, total = report.get("passed"), report.get("total")
        return report.get("all_passed") is True or (isinstance(total, int) and total > 0 and passed == total)
    return event.type in EVIDENCE_TYPES


def check_correction(chunk_text: str, claim: str, observed: str, evidence: list[str],
                     lookup: Callable[[str], Event | None]) -> tuple[bool, str]:
    """Deterministic evidence check. Returns (accepted, reason); reasons are written for the agent."""
    if not evidence:
        return False, "cite at least one evidence event (e.g. event:12 from an api_probe)"
    events = []
    for ref in evidence:
        event = lookup(ref)
        if event is None:
            return False, f"evidence '{ref}' is not an event of this session"
        events.append(event)
    usable = [e for e in events if _is_evidence(e)]
    if not usable:
        return False, "evidence must include an api_probe, a tool result or a passing test run"

    observed_terms = concrete_terms(observed)
    if not observed_terms:
        return False, "observed must name the concrete field, parameter, value or error code (use backticks)"
    evidence_tokens = _tokens(" ".join(json.dumps(e.payload, ensure_ascii=False) for e in usable))
    missing = sorted(t for t in observed_terms if not _present(t, evidence_tokens))
    if missing:
        return False, f"not found in the cited evidence: {', '.join(missing)}"

    chunk_tokens = _tokens(chunk_text)
    claim_terms = concrete_terms(claim)
    if claim_terms and not any(_present(t, chunk_tokens) for t in claim_terms):
        return False, "the claim does not match what this chunk says; cite the chunk that states it"
    if all(_present(t, chunk_tokens) for t in observed_terms):
        return False, "observed only restates this chunk; nothing to correct"
    return True, "evidence confirmed"


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    app: str
    version: str
    chunk_id: str
    claim: str
    observed: str
    evidence: list[str]

    @property
    def text(self) -> str:
        return f"Docs say: {self.claim}. Observed: {self.observed}."


class CorrectionsStore:
    """Accepted corrections keyed by (app version, chunk_id). The latest accepted one wins."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Correction] = {}

    def add(self, correction: Correction) -> None:
        self._items[(correction.version, correction.chunk_id)] = correction

    def get(self, version: str, chunk_id: str) -> Correction | None:
        return self._items.get((version, chunk_id))

    def for_version(self, version: str) -> list[Correction]:
        return [c for (v, _), c in sorted(self._items.items()) if v == version]

    def reset(self) -> None:
        self._items.clear()

    def export(self) -> list[dict]:
        return [c.model_dump() for _, c in sorted(self._items.items())]

    def load(self, items: list[dict]) -> None:
        for item in items:
            self.add(Correction.model_validate(item))
