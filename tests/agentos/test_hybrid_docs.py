"""HybridDocs, the real DocsIndex (TEAM.md I2, PLAN §12.1): BM25 + embedder + RRF, corrections, vector cache.

Unit tests use a deterministic hashing embedder, so they need no model download. The `embed` tests
check retrieval quality with the real bge-small embedder (AGENTOS_RUN_EMBED=1).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence

import numpy as np
import pytest

from agentos.rag import DocsError, DocsIndex, HybridDocs
from agentos.rag.hybrid import tokenize


class HashEmbedder:
    """Bag-of-words hashed into 256 dims: deterministic, CPU-trivial, semantically crude."""

    def __init__(self, model: str | None = None) -> None:
        self.calls = 0
        if model is not None:
            self.model = model

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        self.calls += 1
        out = np.zeros((len(texts), 256), dtype=np.float32)
        for row, text in enumerate(texts):
            for term in tokenize(text):
                out[row, int(hashlib.md5(term.encode()).hexdigest(), 16) % 256] += 1.0
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


@pytest.fixture(scope="module")
def docs() -> HybridDocs:
    return HybridDocs(embedder=HashEmbedder(), vector_cache=None)


def test_satisfies_the_docs_protocol(docs):
    assert isinstance(docs, DocsIndex)
    assert len(docs.chunks) > 100 and len({c.page for c in docs.chunks}) == 32


def test_tokenize_keeps_identifiers_and_their_parts():
    assert tokenize("The min_delay_days filter") == ["min_delay_days", "min", "delay", "days", "filter"]
    assert tokenize("how do I do it?") == []


def test_search_returns_k_scored_chunks_deterministically(docs):
    first = docs.search("refund a cash on delivery order", k=4)
    again = docs.search("refund a cash on delivery order", k=4)
    assert len(first) == 4 and [c.chunk_id for c in first] == [c.chunk_id for c in again]
    assert all(c.score > 0 for c in first)
    assert [c.score for c in first] == sorted((c.score for c in first), reverse=True)
    assert docs.search("   ") == [] and len(docs.search("orders", k=2)) == 2


@pytest.mark.parametrize("query,page", [
    ("token_expired", "authentication.md"),
    ("rate_limited 429 Retry-After", "rate-limits.md"),
    ("Idempotency-Key header", "idempotency.md"),
    ("next_cursor", "pagination.md"),
])
def test_exact_identifiers_find_their_page(docs, query, page):
    assert page in [c.page for c in docs.search(query, k=4)]


def test_read_roundtrip_and_unknown_chunk(docs):
    hit = docs.search("warehouses")[0]
    assert docs.read(hit.chunk_id).text == hit.text
    with pytest.raises(DocsError) as e:
        docs.read("nope.md#missing")
    assert e.value.code == "unknown_chunk"


def test_corrections_need_evidence_are_shown_boosted_and_reset():
    docs = HybridDocs(embedder=HashEmbedder(), vector_cache=None)
    query = "refund a cash on delivery order"
    ranked = docs.search(query, k=10)
    target = ranked[-1].chunk_id  # lowest of the ten: the boost must lift it

    assert not docs.propose_correction(target, "claim", "observed", evidence=[]).accepted
    assert not docs.propose_correction("nope.md#x", "claim", "observed", evidence=["e1"]).accepted
    verdict = docs.propose_correction(target, "field is delay_days", "API returns delivery_delay", evidence=["e1"])
    assert verdict.accepted

    boosted = docs.search(query, k=10)
    corrected = next(c for c in boosted if c.chunk_id == target)
    assert "delivery_delay" in corrected.correction and corrected.score > ranked[-1].score
    assert [c.chunk_id for c in boosted].index(target) < 9
    assert docs.read(target).correction == corrected.correction

    docs.reset_corrections()
    assert docs.read(target).correction is None
    assert [c.chunk_id for c in docs.search(query, k=10)] == [c.chunk_id for c in ranked]


def test_injected_evidence_check_is_used():
    seen = []
    docs = HybridDocs(embedder=HashEmbedder(), vector_cache=None,
                      evidence_check=lambda cid, observed, ev: seen.append((cid, ev)) or "probe" in ev[0])
    cid = docs.chunks[0].chunk_id
    assert not docs.propose_correction(cid, "c", "o", ["test_run_1"]).accepted
    assert docs.propose_correction(cid, "c", "o", ["probe_7"]).accepted
    assert seen == [(cid, ["test_run_1"]), (cid, ["probe_7"])]


def test_vectors_are_cached_per_model_and_corpus(tmp_path):
    first = HashEmbedder(model="fake/hash-256")
    HybridDocs(embedder=first, vector_cache=tmp_path)
    assert first.calls == 1 and len(list(tmp_path.glob("shopsim-fake_hash-256-*.npy"))) == 1

    second = HashEmbedder(model="fake/hash-256")
    warm = HybridDocs(embedder=second, vector_cache=tmp_path)
    assert second.calls == 0                      # chunk vectors came from the cache
    warm.search("refunds")
    assert second.calls == 1                      # only the query was embedded

    other = HashEmbedder(model="fake/other")
    HybridDocs(embedder=other, vector_cache=tmp_path)
    assert other.calls == 1 and len(list(tmp_path.glob("*.npy"))) == 2


def test_refuses_to_index_hidden(tmp_path):
    (tmp_path / "hidden").mkdir()
    (tmp_path / "hidden" / "a.md").write_text("# Secret\nanswer", encoding="utf-8")
    with pytest.raises(ValueError, match="hidden"):
        HybridDocs("hidden", root=tmp_path, embedder=HashEmbedder(), vector_cache=None)


# ---------------------------------------------------------------------- real embedder
embed = pytest.mark.skipif(os.getenv("AGENTOS_RUN_EMBED") != "1", reason="set AGENTOS_RUN_EMBED=1 (bge-small)")

AGENT_QUERIES = [  # paraphrased like a small model would ask; expected page must be in the top 4
    ("refund a cash on delivery order", "guides/refund-policy.md"),
    ("money back for COD customer", "guides/refund-policy.md"),
    ("access token expired what now", "authentication.md"),
    ("how many tickets can I update at once", "tickets.md"),
    ("retry after 503 without double refund", "idempotency.md"),
    ("orders delayed more than 5 days filter", "orders.md"),
    ("move stock between warehouses", "inventory.md"),
    ("next_cursor has_more", "pagination.md"),
    ("429 too many requests", "rate-limits.md"),
    ("what changed in v2 refunds", "migration-v2.md"),
    ("recalled product", "products.md"),
    ("platinum customers in maharashtra", "customers.md"),
]


@pytest.mark.embed
@embed
def test_real_embedder_finds_the_right_page_for_agent_queries():
    docs = HybridDocs()
    misses = [(q, [c.page for c in docs.search(q)]) for q, page in AGENT_QUERIES
              if page not in [c.page for c in docs.search(q)]]
    assert not misses, misses
