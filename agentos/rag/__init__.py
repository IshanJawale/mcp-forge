"""DocsIndex (heading chunks, BM25 + small embedder, RRF) and the corrections memory. FakeDocs for tests.

Owner: Ishan (TEAM.md). PLAN.md §12. Status: contract, chunker, fake and HybridDocs (real index) and the evidence-checked corrections memory (I3) done.
"""

from agentos.rag.chunking import chunk_markdown, load_docs
from agentos.rag.corrections import Correction, CorrectionsStore, EvidenceLog, check_correction
from agentos.rag.fake import FakeDocs
from agentos.rag.hybrid import FastEmbedder, HybridDocs
from agentos.rag.index import Chunk, CorrectionVerdict, DocsError, DocsIndex

__all__ = ["Correction", "CorrectionsStore", "EvidenceLog", "check_correction", "Chunk", "CorrectionVerdict", "DocsError", "DocsIndex", "FakeDocs", "FastEmbedder", "HybridDocs", "chunk_markdown", "load_docs"]
