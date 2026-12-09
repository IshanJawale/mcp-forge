"""SQLite registry of tested tool versions and their provenance (PLAN §13.7).

Owner: Soham (TEAM.md S14).
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from difflib import unified_diff
from pathlib import Path
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from agentos.schemas.tools import (
    SLOT_NAMES,
    Lifecycle,
    RegisteredTool,
    SlotName,
    TestCase,
    TestReport,
    ToolSpec,
)

_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


class RegistryError(ValueError):
    """A missing, conflicting, or ineligible tool version."""


class ToolRevision(BaseModel):
    """A tested version to save once. Draft state belongs to the Workbench."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    spec: ToolSpec
    slots: dict[SlotName, str]
    cases: list[TestCase]
    report: TestReport
    model: str = Field(min_length=1)
    config: dict[str, JsonValue]
    event_ids: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if not _VERSION.fullmatch(self.spec.version):
            raise ValueError("Tool versions must use MAJOR.MINOR.PATCH")
        if (self.report.tool, self.report.version) != (self.spec.tool_name, self.spec.version):
            raise ValueError("The test report must match the tool and version in the spec")
        return self


class Registry:
    """Store tested revisions and mark passing ones as registered."""

    def __init__(self, path: Path, *, readonly: bool = False) -> None:
        self.path = path
        self._readonly = readonly
        if readonly:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS tool_revisions (
                    tool TEXT NOT NULL,
                    version TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    registered INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (tool, version)
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        if self._readonly:
            return sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        return sqlite3.connect(self.path)

    def save(self, revision: ToolRevision) -> None:
        """Insert a tested revision. Replaying the same save is safe."""
        identity = (revision.spec.tool_name, revision.spec.version)
        payload = json.dumps(revision.model_dump(mode="json"), sort_keys=True)
        with closing(self._connect()) as db, db:
            result = db.execute("INSERT OR IGNORE INTO tool_revisions (tool, version, payload) VALUES (?, ?, ?)",
                                (*identity, payload))
            if result.rowcount == 0:
                original = db.execute("SELECT payload FROM tool_revisions WHERE tool = ? AND version = ?",
                                      identity).fetchone()[0]
                if original != payload:
                    raise RegistryError(f"{identity[0]}@{identity[1]} is already saved with different contents")

    def _get_row(self, tool: str, version: str) -> tuple[ToolRevision, bool] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT payload, registered FROM tool_revisions WHERE tool = ? AND version = ?",
                             (tool, version)).fetchone()
        return (ToolRevision.model_validate_json(row[0]), bool(row[1])) if row else None

    def get(self, tool: str, version: str) -> ToolRevision | None:
        row = self._get_row(tool, version)
        return row[0] if row else None

    def lifecycle(self, tool: str, version: str) -> Lifecycle | None:
        row = self._get_row(tool, version)
        if row is None:
            return None
        return "REGISTERED" if row[1] else "TESTED"

    def register(self, tool: str, version: str) -> RegisteredTool:
        row = self._get_row(tool, version)
        if row is None:
            raise RegistryError(f"{tool}@{version} has no saved test report")
        revision, _ = row
        if not revision.report.passed:
            raise RegistryError(f"{tool}@{version} did not pass testing")
        with closing(self._connect()) as db, db:
            db.execute("UPDATE tool_revisions SET registered = 1 WHERE tool = ? AND version = ?", (tool, version))
        return RegisteredTool(tool=tool, version=version, server_name=revision.spec.server_name)

    def tools(self) -> list[str]:
        with closing(self._connect()) as db:
            return [row[0] for row in db.execute("SELECT DISTINCT tool FROM tool_revisions ORDER BY tool")]

    def versions(self, tool: str) -> list[str]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT version FROM tool_revisions WHERE tool = ?", (tool,)).fetchall()
        return sorted((row[0] for row in rows), key=lambda version: tuple(map(int, version.split("."))))

    def diff(self, tool: str, before: str, after: str) -> dict[SlotName, str]:
        old, new = self.get(tool, before), self.get(tool, after)
        if old is None or new is None:
            raise RegistryError(f"Cannot compare missing version(s) of {tool}: {before}, {after}")

        changes = {}
        for slot in SLOT_NAMES:
            patch = unified_diff(
                old.slots.get(slot, "").splitlines(), new.slots.get(slot, "").splitlines(),
                fromfile=f"{tool}@{before}/{slot}", tofile=f"{tool}@{after}/{slot}", lineterm="",
            )
            if lines := list(patch):
                changes[slot] = "\n".join(lines) + "\n"
        return changes
