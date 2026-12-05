"""HybridDocs: the real DocsIndex (PLAN §12.1, TEAM.md I2) with the corrections memory (§12.2, I3).

BM25 (lexical: exact field names, error codes, endpoints) + a small local embedder (semantic:
"money back for COD" → refund policy), merged by reciprocal rank fusion, top-k = 4. The corpus is
~160 chunks, so everything lives in memory: no vector database.

The embedder is `BAAI/bge-small-en-v1.5` through fastembed (ONNX, CPU, no PyTorch), so it runs the
same on Ishan's laptop, Soham's Mac and inside the harness container. Tests can inject a fake.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np
from rank_bm25 import BM25Okapi

from agentos.apps import app_profile
from agentos.events import Event
from agentos.rag.chunking import load_docs
from agentos.rag.corrections import Correction, CorrectionsStore, check_correction
from agentos.rag.index import Chunk, CorrectionVerdict, DocsError

DOCS_ROOT = Path(__file__).resolve().parents[2] / "simapp" / "docs"
CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache" / "embeddings"  # gitignored
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RRF_K = 60  # standard reciprocal-rank-fusion constant
CANDIDATES = 20  # each retriever contributes its top-N to the fusion
CORRECTION_BOOST = 1.0 / (RRF_K + 1)  # one extra first-place vote (PLAN §12.2: corrections retrieved with priority)

_WORD = re.compile(r"[a-z0-9_]+")
_STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are", "how", "do", "i", "what",
         "with", "by", "be", "it", "this", "that", "my", "can", "from", "as", "at", "which", "all", "any"}


def tokenize(text: str) -> list[str]:
    """Lowercase words; snake_case identifiers also yield their parts (min_delay_days → +min, delay, days)."""
    out: list[str] = []
    for word in _WORD.findall(text.lower()):
        if word in _STOP:
            continue
        out.append(word)
        if "_" in word:
            out.extend(p for p in word.split("_") if p and p not in _STOP)
    return out


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> np.ndarray: ...  # (n, d), L2-normalised rows


class FastEmbedder:
    """bge-small via fastembed. Downloads ~130 MB once into HF_HOME (or `cache_dir`), then works offline."""

    def __init__(self, model: str = EMBED_MODEL, cache_dir: str | None = None) -> None:
        self.model = model
        self._cache_dir = cache_dir
        self._model = None  # loaded on first embed: a warm vector cache never loads ONNX at all

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if self._model is None:
            from fastembed import TextEmbedding  # lazy: tests with a fake embedder never import ONNX

            self._model = TextEmbedding(self.model, cache_dir=self._cache_dir, threads=1)  # 1 thread: same sums
        vecs = np.asarray(list(self._model.embed(list(texts))), dtype=np.float32)
        return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)


def _doc_text(c: Chunk) -> str:
    return f"{c.heading}\n{c.page}\n{c.text}"


class HybridDocs:
    def __init__(self, app: str = "shopsim", root: Path | None = None, *, embedder: Embedder | None = None,
                 evidence: Callable[[str], Event | None] | None = None, version: str = "v1",
                 store: CorrectionsStore | None = None, vector_cache: Path | None = CACHE_DIR) -> None:
        """`evidence` resolves an evidence ref to this session's event (usually `EvidenceLog.get`);
        without it every correction is rejected. `store` may be shared across objectives for the
        opt-in reuse experiment; by default each index has its own (PLAN §12.2)."""
        self.app = app
        self.chunks = load_docs(root / app if root is not None else app_profile(app).docs_dir)
        self._by_id = {c.chunk_id: c for c in self.chunks}
        self._bm25 = BM25Okapi([tokenize(_doc_text(c)) for c in self.chunks])
        self._embedder = embedder or FastEmbedder()
        self._vectors = self._chunk_vectors(vector_cache)
        self.version = version
        self.corrections = store if store is not None else CorrectionsStore()
        self.evidence = evidence  # swap per session when one index serves several (experiments/record.py)

    def _chunk_vectors(self, cache: Path | None) -> np.ndarray:
        """Embed every chunk, reusing vectors cached under (model, hash of all chunk texts)."""
        texts = [_doc_text(c) for c in self.chunks]
        model = getattr(self._embedder, "model", None)
        if cache is None or model is None:  # fakes have no model name: never cached
            return self._embedder.embed(texts)
        digest = hashlib.sha256("\n".join([model, *texts]).encode()).hexdigest()[:16]
        path = cache / f"{self.app}-{model.replace('/', '_')}-{digest}.npy"
        if path.exists():
            return np.load(path)
        vectors = self._embedder.embed(texts)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(path, vectors)
        return vectors

    # ------------------------------------------------------------------ retrieval
    def _lexical_ranks(self, query: str) -> list[int]:
        terms = tokenize(query)
        if not terms:
            return []
        scores = self._bm25.get_scores(terms)
        order = sorted(range(len(scores)), key=lambda i: (-scores[i], self.chunks[i].chunk_id))
        return [i for i in order[:CANDIDATES] if scores[i] > 0]

    def _semantic_ranks(self, query: str) -> list[int]:
        q = self._embedder.embed([query])[0]
        sims = self._vectors @ q
        order = sorted(range(len(sims)), key=lambda i: (-round(float(sims[i]), 6), self.chunks[i].chunk_id))
        return order[:CANDIDATES]

    def search(self, query: str, k: int = 4) -> list[Chunk]:
        if not query.strip():
            return []
        fused: dict[int, float] = {}
        for ranks in (self._lexical_ranks(query), self._semantic_ranks(query)):
            for rank, i in enumerate(ranks, start=1):
                fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank)
        for i in fused:
            if self.corrections.get(self.version, self.chunks[i].chunk_id) is not None:
                fused[i] += CORRECTION_BOOST
        best = sorted(fused, key=lambda i: (-fused[i], self.chunks[i].chunk_id))[:k]
        return [self._with_correction(self.chunks[i], round(fused[i], 6)) for i in best]

    def read(self, chunk_id: str) -> Chunk:
        if chunk_id not in self._by_id:
            raise DocsError("unknown_chunk", f"No chunk '{chunk_id}'. Use search_docs to find chunk ids.")
        return self._with_correction(self._by_id[chunk_id])

    # ------------------------------------------------------------------ corrections memory (PLAN §12.2, I3)
    def set_version(self, version: str) -> None:
        """Follow an app version switch: only corrections recorded for this version are shown."""
        self.version = version

    def _with_correction(self, c: Chunk, score: float = 0.0) -> Chunk:
        correction = self.corrections.get(self.version, c.chunk_id)
        return c.model_copy(update={"score": score, "correction": correction.text if correction else None})

    def propose_correction(self, chunk_id: str, claim: str, observed: str, evidence: list[str]) -> CorrectionVerdict:
        """The harness emits `doc.correction_accepted` for accepted verdicts (events stay in the harness)."""
        if chunk_id not in self._by_id:
            return CorrectionVerdict(accepted=False, chunk_id=chunk_id, reason="unknown chunk_id; use search_docs")
        if self.evidence is None:
            return CorrectionVerdict(accepted=False, chunk_id=chunk_id, reason="no evidence source configured")
        accepted, reason = check_correction(self._by_id[chunk_id].text, claim, observed, evidence, self.evidence)
        if accepted:
            self.corrections.add(Correction(app=self.app, version=self.version, chunk_id=chunk_id, claim=claim,
                                            observed=observed, evidence=list(evidence)))
        return CorrectionVerdict(accepted=accepted, chunk_id=chunk_id, reason=reason)

    def reset_corrections(self) -> None:
        self.corrections.reset()
