"""The docs are the agent's only source of truth: documented fields, endpoints and codes must match the server."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.factorysim.conftest import make_plant

DOCS = Path(__file__).resolve().parents[2] / "factorysim" / "docs"
FIELD = re.compile(r"`([a-z_]+)(?:\[\])?`")


def tables(page: str) -> list[list[str]]:
    """Field names of each `| Field | Meaning |` table on a docs page, in order."""
    out: list[list[str]] = []
    lines = (DOCS / page).read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| Field |"):
            names: list[str] = []
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                names += FIELD.findall(row.split("|")[1])
            out.append(names)
    return out


@pytest.fixture
def p():
    plant = make_plant([{"action": "fault", "machine_id": "M2-REFLOW-A", "mode": "overheat", "at_tick": 0},
                        {"action": "tick", "steps": 12}])
    return plant


def test_there_are_12_to_16_pages_with_a_title_and_no_forbidden_words():
    pages = sorted(DOCS.glob("*.md"))
    assert 12 <= len(pages) <= 16
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert text.startswith("# "), page.name
        assert "hidden" not in text.lower() and "/admin" not in text and "admin api" not in text.lower(), page.name


@pytest.mark.parametrize(("page", "getter"), [
    ("machines.md", lambda p: p.get("/machines/M2-REFLOW-A").json()),
    ("conveyors.md", lambda p: p.get("/conveyors").json()["data"][0]),
    ("junctions-and-routing.md", lambda p: p.get("/junctions").json()["data"][0]),
    ("batches.md", lambda p: p.get("/batches").json()["data"][0]),
    ("lines-and-throttle.md", lambda p: p.get("/state").json()["lines"][0]),
    ("metrics.md", lambda p: p.get("/metrics").json()),
    ("overview.md", lambda p: p.get("/state").json()),
    ("telemetry.md", lambda p: p.get("/telemetry").json()),
])
def test_documented_fields_match_the_response(p, page, getter):
    documented = set(tables(page)[0])
    assert documented == set(getter(p)), page


def test_inventory_and_qc_fields_match(p):
    inventory, qc = tables("inventory-and-qc.md")
    assert set(inventory) == set(p.get("/inventory").json())
    assert set(qc) == set(p.get("/qc").json())


def test_telemetry_machine_alarm_and_error_codes_match(p):
    page = (DOCS / "telemetry.md").read_text(encoding="utf-8")
    entry = p.get("/telemetry").json()["machines"][0]
    for key in entry:
        assert f"`{key}`" in page or f'"{key}"' in page, key
    alarm = p.get("/telemetry").json()["alarms"][0]
    assert set(alarm) == {"id", "severity", "code", "source", "message", "tick"}
    assert alarm["code"] in page
    errors = (DOCS / "conventions.md").read_text(encoding="utf-8")
    for code in ("idempotency_key_required", "invalid_cursor", "invalid_api_key", "capacity_exceeded", "target_offline",
                 "idempotency_conflict", "machine_not_failed", "unsupported_junction_option", "unknown_batch"):
        assert f"`{code}`" in errors


def test_every_documented_endpoint_exists(p):
    text = " ".join((d.read_text(encoding="utf-8")) for d in DOCS.glob("*.md"))
    paths = set(re.findall(r"(GET|POST) /v1/factory(/[A-Za-z0-9/{}_-]*)", text))
    assert paths
    for method, path in paths:
        concrete = (path.replace("{machine_id}", "M2-REFLOW-A").replace("{id}", "M2-REFLOW-A")
                    .replace("{line_id}", "LINE-A").replace("{batch_id}", "B-101")
                    .replace("{junction_id}", "J2-XOVER-1"))
        if method == "GET":
            assert p.get(concrete).status_code == 200, concrete
        else:
            r = p.post(concrete, {})
            assert r.status_code not in (404, 405) or r.json()["error"]["code"].startswith("unknown_"), (method, path)
