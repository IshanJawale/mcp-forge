"""FakeDocs: a keyword DocsIndex over the real app docs, for building the harness early.

It uses the real heading chunker, so chunk_ids, pages and kinds match the final index. Only the
ranking is naive (term overlap). The real index (BM25 + embedder + RRF) replaces it.

Corrections: the real index checks the evidence against the event log. The fake accepts any
correction that cites at least one evidence id, and lets tests inject a stricter `evidence_check`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from agentos.rag.chunking import load_docs
from agentos.rag.index import Chunk, CorrectionVerdict, DocsError

DOCS_ROOT = Path(__file__).resolve().parents[2] / "simapp" / "docs"
_WORD = re.compile(r"[a-z0-9_]+")
_STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are", "how", "do", "i", "what", "with",
         "by", "be", "it", "this", "that", "my", "can", "from", "as", "at"}


def _terms(text: str) -> list[str]:
    return [t for t in _WORD.findall(text.lower()) if t not in _STOP]


class FakeDocs:
    def __init__(self, app: str = "shopsim", root: Path | None = None,
                 evidence_check: Callable[[str, str, list[str]], bool] | None = None) -> None:
        self.chunks = load_docs((root or DOCS_ROOT) / app)
        self._by_id = {c.chunk_id: c for c in self.chunks}
        self._corrections: dict[str, str] = {}
        self._evidence_check = evidence_check or (lambda chunk_id, observed, evidence: bool(evidence))

    def _with_correction(self, c: Chunk, score: float = 0.0) -> Chunk:
        return c.model_copy(update={"score": score, "correction": self._corrections.get(c.chunk_id)})

    def search(self, query: str, k: int = 4) -> list[Chunk]:
        q = set(_terms(query))
        if not q:
            return []
        scored = []
        for c in self.chunks:
            head, body = set(_terms(c.heading + " " + c.page)), _terms(c.text)
            score = 2.0 * len(q & head) + sum(min(body.count(t), 3) for t in q) / 3
            if c.chunk_id in self._corrections:
                score += 1.0  # verified corrections are retrieved with priority (PLAN §12.2)
            if score > 0:
                scored.append((score, c.chunk_id, c))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [self._with_correction(c, s) for s, _, c in scored[:k]]

    def read(self, chunk_id: str) -> Chunk:
        if chunk_id not in self._by_id:
            pages = sorted({c.page for c in self.chunks})
            raise DocsError("unknown_chunk", f"No chunk '{chunk_id}'. Use search_docs to find chunk ids. "
                                             f"Pages: {', '.join(pages[:8])}...")
        return self._with_correction(self._by_id[chunk_id])

    def propose_correction(self, chunk_id: str, claim: str, observed: str, evidence: list[str]) -> CorrectionVerdict:
        if chunk_id not in self._by_id:
            return CorrectionVerdict(accepted=False, chunk_id=chunk_id, reason="unknown chunk_id")
        if not self._evidence_check(chunk_id, observed, evidence):
            return CorrectionVerdict(accepted=False, chunk_id=chunk_id,
                                     reason="evidence does not confirm the observed behaviour")
        self._corrections[chunk_id] = f"Docs say: {claim}. Observed: {observed}."
        return CorrectionVerdict(accepted=True, chunk_id=chunk_id, reason="evidence confirmed")

    def reset_corrections(self) -> None:
        self._corrections.clear()
