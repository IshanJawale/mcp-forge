"""Generic, deterministic verification utilities (no LLM involved).

Objective-specific rules live in `hidden/<app>/objectives.py` and use these helpers to
compare a before/after DB snapshot (see `simapp.db.snapshot`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

Snapshot = dict[str, dict[str, dict[str, Any]]]


@dataclass
class TableDiff:
    inserted: dict[str, dict] = field(default_factory=dict)
    deleted: dict[str, dict] = field(default_factory=dict)
    updated: dict[str, tuple[dict, dict, set[str]]] = field(default_factory=dict)  # pk -> (before, after, cols)

    @property
    def empty(self) -> bool:
        return not (self.inserted or self.deleted or self.updated)


def diff(before: Snapshot, after: Snapshot) -> dict[str, TableDiff]:
    out: dict[str, TableDiff] = {}
    for table in sorted(set(before) | set(after)):
        b, a = before.get(table, {}), after.get(table, {})
        td = TableDiff()
        for pk in a.keys() - b.keys():
            td.inserted[pk] = a[pk]
        for pk in b.keys() - a.keys():
            td.deleted[pk] = b[pk]
        for pk in a.keys() & b.keys():
            if a[pk] != b[pk]:
                cols = {c for c in a[pk] if a[pk].get(c) != b[pk].get(c)}
                td.updated[pk] = (b[pk], a[pk], cols)
        if not td.empty:
            out[table] = td
    return out


@dataclass
class Allowed:
    """Which changes an objective may legitimately cause."""

    insert: bool = False
    delete: bool = False
    update_cols: set[str] = field(default_factory=set)
    update_pks: set[str] | None = None  # None = any row

    def violations(self, table: str, td: TableDiff) -> list[str]:
        out = []
        if td.inserted and not self.insert:
            out += [f"{table}: unexpected insert {pk}" for pk in sorted(td.inserted)]
        if td.deleted and not self.delete:
            out += [f"{table}: unexpected delete {pk}" for pk in sorted(td.deleted)]
        for pk, (_, _, cols) in sorted(td.updated.items()):
            bad_cols = cols - self.update_cols
            if bad_cols or (self.update_pks is not None and pk not in self.update_pks):
                out.append(f"{table}: unexpected update {pk} ({', '.join(sorted(cols))})")
        return out


def unexpected_changes(d: dict[str, TableDiff], allowed: dict[str, Allowed]) -> list[str]:
    out: list[str] = []
    for table, td in d.items():
        out += allowed.get(table, Allowed()).violations(table, td)
    return out


class Check(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class VerifierResult(BaseModel):
    objective_id: str
    success: bool
    score: float
    checks: list[Check]
    unexpected_changes: list[str] = []

    def summary(self) -> str:
        mark = "PASS" if self.success else "FAIL"
        lines = [f"[{mark}] {self.objective_id} score={self.score:.2f}"]
        lines += [f"  {'✓' if c.passed else '✗'} {c.name}: {c.detail}" for c in self.checks]
        lines += [f"  ! {u}" for u in self.unexpected_changes[:20]]
        return "\n".join(lines)


def ratio_score(correct: int, wrong: int, expected: int) -> float:
    if expected == 0:
        return 1.0 if wrong == 0 else 0.0
    return max(0.0, min(1.0, (correct - wrong) / expected))
