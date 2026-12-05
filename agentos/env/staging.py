"""Staging hooks for test runs (PLAN §13.4, §14.2; TEAM.md I7). Control plane only.

The harness has no admin access. Between test cases the broker resets staging through these hooks,
and the idempotency test gets per-table *counts* of changed rows, never the rows themselves.
"""

from __future__ import annotations

from agentos.env.simenv import SimEnv, Snapshot


def table_changes(before: Snapshot, after: Snapshot) -> dict[str, int]:
    """Rows added, removed or modified per table (tables with no change are left out)."""
    out: dict[str, int] = {}
    for table in sorted(set(before) | set(after)):
        a, b = before.get(table, {}), after.get(table, {})
        changed = sum(1 for pk in set(a) | set(b) if a.get(pk) != b.get(pk))
        if changed:
            out[table] = changed
    return out


class StagingHooks:
    """`reset()` restores staging (keeping its seed and version) and records a baseline; `changes()` diffs it."""

    def __init__(self, env: SimEnv) -> None:
        self._env = env
        self._baseline: Snapshot | None = None

    async def reset(self) -> None:
        await self._env.reset()
        self._baseline = await self._env.snapshot()

    async def changes(self) -> dict[str, int] | None:
        if self._baseline is None:
            return None
        return table_changes(self._baseline, await self._env.snapshot())
