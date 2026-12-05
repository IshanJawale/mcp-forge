"""Server-side state of one FactorySim instance: engine, scenario, idempotency store, counters.

Time is deterministic (CLAUDE.md): the engine only advances when a successful public write
happens (`ticks_per_write` ticks), when the admin API ticks it, or when the demo-only realtime
ticker runs (off by default). GET requests never move the clock.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from typing import Any

from factorysim.config import FactoryConfig, normalise_scenario
from factorysim.engine import FactorySimEngine, FactorySimError

COUNTERS = ("reads", "writes", "writes_replayed", "auth_failures", "error_responses")
_UI_ONLY = ("x", "y")  # canvas coordinates of the digital twin: not part of the application's data


@dataclass
class StoredResponse:
    fingerprint: str
    status: int
    body: dict[str, Any]


@dataclass
class Clock:
    running: bool = False
    speed: float = 1.0
    task: asyncio.Task[None] | None = field(default=None, repr=False)


def strip_ui(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k not in _UI_ONLY}


def replay_scenario(engine: FactorySimEngine, scenario: list[dict[str, Any]]) -> None:
    """Apply scenario steps in order on a freshly warmed-up engine."""
    for step in scenario:
        if step["action"] == "tick":
            remaining = step["steps"]
            while remaining > 0:
                chunk = min(200, remaining)
                engine.step(chunk)
                remaining -= chunk
        else:
            gap = step["at_tick"] - engine.tick_count
            while gap > 0:
                engine.step(min(200, gap))
                gap = step["at_tick"] - engine.tick_count
            engine.inject_failure(step["machine_id"], mode=step["mode"])


def snapshot_dict(engine: FactorySimEngine, scenario: list[dict[str, Any]], repair_calls: dict[str, int],
                  writes: int) -> dict[str, Any]:
    """Full deterministic state (what `/admin/snapshot` returns and the hidden verifier reads)."""
    snap = engine.snapshot().model_dump(mode="json")
    snap.pop("running")
    snap.pop("speed_multiplier")
    # The engine's own snapshot hides finished batches after a few ticks; the app keeps the full history.
    snap["batches"] = [b.model_dump(mode="json") for b in engine.batches.values()]
    snap["machines"] = [strip_ui(m) for m in snap["machines"]]
    snap["junctions"] = [strip_ui(j) for j in snap["junctions"]]
    snap["scenario"] = [dict(s) for s in scenario]
    snap["audit"] = {"writes": writes, "repair_calls": dict(sorted(repair_calls.items()))}
    return snap


def fresh_snapshot(seed: int, scenario: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Exactly what `/admin/snapshot` returns right after a reset with this seed and scenario."""
    steps = normalise_scenario(scenario)
    engine = FactorySimEngine(seed=seed)
    replay_scenario(engine, steps)
    return snapshot_dict(engine, steps, {}, 0)


class FactoryState:
    """Everything the public and admin apps share. All access goes through `lock`."""

    def __init__(self, config: FactoryConfig) -> None:
        self.lock = threading.RLock()
        self.clock = Clock()
        self.config = config
        self.engine = FactorySimEngine(seed=config.seed)
        self.idempotency: dict[str, StoredResponse] = {}
        self.request_seq = 0
        self.stats: dict[str, int] = dict.fromkeys(COUNTERS, 0)
        self.repair_calls: dict[str, int] = {}
        self.writes = 0
        self.reset(config)

    # ------------------------------------------------------------------ lifecycle
    def reset(self, config: FactoryConfig | None = None) -> None:
        """Fresh seeded engine (+ warm-up), scenario replayed, idempotency store and counters cleared."""
        with self.lock:
            if config is not None:
                self.config = config
            self.stop_clock()
            self.engine = FactorySimEngine(seed=self.config.seed)
            replay_scenario(self.engine, self.config.scenario)
            self.idempotency.clear()
            self.request_seq = 0
            self.stats = dict.fromkeys(COUNTERS, 0)
            self.repair_calls = {}
            self.writes = 0

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return snapshot_dict(self.engine, self.config.scenario, self.repair_calls, self.writes)

    def row_counts(self) -> dict[str, int]:
        snap = self.snapshot()
        return {k: len(v) for k, v in snap.items() if isinstance(v, list)}

    # ------------------------------------------------------------------ clock
    def advance(self, ticks: int) -> None:
        remaining = ticks
        while remaining > 0:
            self.engine.step(min(200, remaining))
            remaining -= 200

    def start_clock(self) -> None:
        """Demo only: tick in wall-clock time. Must run inside the event loop of the admin server."""
        if self.clock.task is None or self.clock.task.done():
            self.clock.task = asyncio.get_running_loop().create_task(self._run_clock())

    def stop_clock(self) -> None:
        self.clock.running = False
        if self.clock.task is not None:
            self.clock.task.cancel()
            self.clock.task = None

    async def _run_clock(self) -> None:
        while self.clock.running:
            await asyncio.sleep(1.0 / max(0.25, self.clock.speed))
            with self.lock:
                self.engine.step(1)

    # ------------------------------------------------------------------ admin helpers
    def set_scenario(self, scenario: list[Any]) -> list[dict[str, Any]]:
        with self.lock:
            steps = normalise_scenario(scenario)
            self.config = self.config.model_copy(update={"scenario": steps})
            return steps

    def inject_fault(self, machine_id: str, mode: str, record: bool) -> dict[str, Any]:
        with self.lock:
            try:
                machine = self.engine.inject_failure(machine_id, mode=mode)  # type: ignore[arg-type]
            except FactorySimError as exc:
                raise KeyError(exc.message) from exc
            if record:
                step = {"action": "fault", "machine_id": machine_id, "mode": mode, "at_tick": self.engine.tick_count}
                self.config = self.config.model_copy(update={"scenario": [*self.config.scenario, step]})
            return strip_ui(machine.model_dump(mode="json"))
