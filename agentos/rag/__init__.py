"""DocsIndex (heading chunks, BM25 + small embedder, RRF) and the corrections memory. FakeDocs for tests.

Owner: Ishan (TEAM.md). PLAN.md §12. Status: contract, chunker and fake done; real index planned.
"""

from agentos.rag.chunking import chunk_markdown, load_docs
from agentos.rag.fake import FakeDocs
from agentos.rag.index import Chunk, CorrectionVerdict, DocsError, DocsIndex

__all__ = ["Chunk", "CorrectionVerdict", "DocsError", "DocsIndex", "FakeDocs", "chunk_markdown", "load_docs"]
