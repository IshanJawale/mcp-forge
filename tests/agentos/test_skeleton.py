"""Package skeleton guards (TEAM.md week 1)."""

from __future__ import annotations

import ast
import importlib
import pkgutil
from pathlib import Path

import pytest

import agentos

ROOT = Path(__file__).resolve().parents[2]
SUBPACKAGES = sorted(m.name for m in pkgutil.iter_modules(agentos.__path__, "agentos."))


def test_planned_subpackages_exist():
    expected = {"api", "builder", "controller", "env", "events", "harness", "llm", "mcp_client", "naive", "rag",
                "registry", "sandbox", "schemas", "subagents"}
    assert {name.split(".")[1] for name in SUBPACKAGES} >= expected


@pytest.mark.parametrize("name", [*SUBPACKAGES, "appforge"])
def test_imports_and_names_an_owner(name: str):
    module = importlib.import_module(name)
    assert "Owner:" in (module.__doc__ or ""), f"{name} docstring must name its owner (TEAM.md)"


def test_agentos_never_imports_hidden():
    """CLAUDE.md hard rule: the harness must never see hidden/ (verifiers, reference solutions)."""
    offenders = []
    for path in (ROOT / "agentos").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            offenders += [f"{path.relative_to(ROOT)}: {n}" for n in names if n.split(".")[0] == "hidden"]
    assert not offenders, offenders
