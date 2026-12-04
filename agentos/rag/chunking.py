"""Heading-based markdown chunker for the app docs (PLAN §12.1).

One chunk per heading section. Sections longer than MAX_TOKENS are split on paragraph
boundaries. Headings inside code fences are ignored. chunk_id = "<page>#<slug>", stable
across runs, and it is what `read_doc` takes.
"""

from __future__ import annotations

import re
from pathlib import Path

from agentos.rag.index import Chunk, ChunkKind

MAX_TOKENS = 400
_HEADING = re.compile(r"^(#{1,4})\s+(.*?)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_CONVENTION_PAGES = {"conventions", "pagination", "errors", "rate-limits", "idempotency", "versioning",
                     "authentication", "getting-started"}
_ENDPOINT = re.compile(r"`(GET|POST|PATCH|PUT|DELETE) /")


def approx_tokens(text: str) -> int:
    return int(len(text.split()) * 1.3) + 1


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def _kind(page: str, heading: str, text: str) -> ChunkKind:
    stem = Path(page).stem
    if stem in ("changelog", "migration-v2"):
        return "changelog"
    if stem in _CONVENTION_PAGES:
        return "convention"
    if _ENDPOINT.search(text) or re.match(r"(GET|POST|PATCH|PUT|DELETE) ", heading):
        return "endpoint"
    return "concept"


def _split_long(body: str) -> list[str]:
    if approx_tokens(body) <= MAX_TOKENS:
        return [body]
    parts, cur = [], ""
    for para in re.split(r"\n\s*\n", body):
        if cur and approx_tokens(cur + "\n\n" + para) > MAX_TOKENS:
            parts.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        parts.append(cur)
    return parts


def chunk_markdown(page: str, markdown: str) -> list[Chunk]:
    """Split one page into chunks. `page` is the path relative to the docs root, e.g. 'guides/refund-policy.md'."""
    sections: list[tuple[list[str], list[str]]] = []  # (heading path, lines)
    path: list[str] = []
    lines: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m:
            if lines and any(x.strip() for x in lines):
                sections.append((list(path), lines))
            level = len(m.group(1))
            path = path[: level - 1] + [m.group(2)]
            lines = []
        else:
            lines.append(line)
    if lines and any(x.strip() for x in lines):
        sections.append((list(path), lines))

    chunks: list[Chunk] = []
    seen: dict[str, int] = {}
    for heading_path, body_lines in sections:
        heading = " > ".join(heading_path) or Path(page).stem
        body = "\n".join(body_lines).strip()
        base = slugify(heading_path[-1] if heading_path else Path(page).stem)
        for i, part in enumerate(_split_long(body)):
            slug = base if i == 0 else f"{base}-part{i + 1}"
            n = seen.get(slug, 0)
            seen[slug] = n + 1
            if n:
                slug = f"{slug}-{n + 1}"
            chunks.append(Chunk(chunk_id=f"{page}#{slug}", page=page, heading=heading, text=part,
                                kind=_kind(page, heading, part)))
    return chunks


def load_docs(root: Path) -> list[Chunk]:
    """Chunk every markdown page under `root`. Refuses hidden/ (CLAUDE.md: never index hidden assets)."""
    root = root.resolve()
    if "hidden" in root.parts:
        raise ValueError(f"refusing to index hidden assets: {root}")
    chunks: list[Chunk] = []
    for path in sorted(root.rglob("*.md")):
        page = path.relative_to(root).as_posix()
        chunks.extend(chunk_markdown(page, path.read_text(encoding="utf-8")))
    return chunks
