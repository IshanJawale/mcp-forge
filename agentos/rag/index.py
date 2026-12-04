"""The DocsIndex contract (owner: Ishan; PLAN §12, TEAM.md).

The harness maps actions onto it:
  search_docs -> search · read_doc -> read · propose_doc_correction -> propose_correction

Verified corrections are shown with priority: a chunk that has an accepted correction carries
it in `Chunk.correction`, and the context manager renders it as "⚠ Verified correction: ...".
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel

ChunkKind = Literal["endpoint", "concept", "convention", "changelog"]


class Chunk(BaseModel):
    chunk_id: str  # "<page>#<slug>", e.g. "orders.md#list-orders"
    page: str
    heading: str  # heading path, e.g. "Orders > List orders"
    text: str
    kind: ChunkKind
    score: float = 0.0  # set by search
    correction: str | None = None  # accepted correction for this chunk, if any


class CorrectionVerdict(BaseModel):
    accepted: bool
    chunk_id: str
    reason: str  # why it was accepted or rejected (shown to the model)


class DocsError(Exception):
    def __init__(self, code: Literal["unknown_chunk"], message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@runtime_checkable
class DocsIndex(Protocol):
    def search(self, query: str, k: int = 4) -> list[Chunk]: ...

    def read(self, chunk_id: str) -> Chunk: ...  # raises DocsError("unknown_chunk")

    def propose_correction(self, chunk_id: str, claim: str, observed: str, evidence: list[str]) -> CorrectionVerdict:
        """Accepted only if the evidence (event ids of probes/tests) confirms `observed` (PLAN §12.2)."""
        ...

    def reset_corrections(self) -> None: ...  # between independent trials
