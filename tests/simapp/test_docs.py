"""Guards for the ShopSim documentation (the agent's RAG corpus)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[2] / "simapp" / "docs" / "shopsim"
PAGES = sorted(DOCS.rglob("*.md"))
LINK = re.compile(r"\]\(([^)#\s]+\.md)(#[^)]*)?\)")


def test_corpus_is_substantial():
    assert len(PAGES) >= 30


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(DOCS)))
def test_internal_links_resolve(page: Path):
    for target, _ in LINK.findall(page.read_text(encoding="utf-8")):
        assert (page.parent / target).resolve().exists(), f"{page.name} links to missing {target}"


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(DOCS)))
def test_no_operator_or_hidden_details_leak(page: Path):
    text = page.read_text(encoding="utf-8").lower()
    for secret in ("x-admin-token", "/admin/", ":9000", "hidden/", "verifier", "flaky", "trap"):
        assert secret not in text, f"{page.name} mentions {secret!r}"


def _read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def test_intentional_drift_is_still_present():
    """See hidden/shopsim/doc_drift.yaml. Do not 'fix' these: they are part of the benchmark."""
    orders = _read("orders.md")
    assert "`delay_days`" in orders and "`min_delay_days`" in orders
    assert "delivery_delay_days" not in orders
    assert "status=delivered" in _read("getting-started.md")
    assert "up to 50" in _read("tickets.md")
    assert "SOURCE" not in _read("changelog.md") + _read("migration-v2.md")


def test_drift_is_recoverable_from_changelog():
    log = _read("changelog.md")
    assert "min_delivery_delay_days" in log and "**25**" in log
