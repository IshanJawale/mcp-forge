"""Deterministic stateful simulation engine for FactorySim (Kestrel Electronics)."""

from __future__ import annotations

import copy
import random
from collections import deque
from typing import Literal

from factorysim.models import (
    Alarm,
    Batch,
    ConveyorBelt,
    FactoryMetrics,
    FactorySnapshot,
    FailureMode,
    InventoryState,
    Junction,
    LineId,
    LineState,
    Machine,
    ProductSKU,
    QCState,
)

SKUS: tuple[ProductSKU, ...] = ("PCB-CTRL", "SENSOR-MOD", "PWR-BOARD")
BATCH_UNITS = 6
TICKS_PER_MINUTE = 4.0  # 1 tick = 15 simulated seconds
THROUGHPUT_WINDOW = 10
WARMUP_TICKS = 48
ENERGY_BUDGET_KW = 34.0


class FactorySimError(ValueError):
    """Domain rule or constraint violation raised by operational API actions."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _initial_machines() -> dict[str, Machine]:
    specs = [
        Machine(
            id="M1-SMT-A", name="SMT Pick & Place A", role="Surface-mount placement",
            line_id="LINE-A", stage=1, compatible_skus=list(SKUS),
            max_wip=2, max_queue=4, cycle_ticks=3,
            nominal_temp_c=56.0, temperature_c=56.0, temp_limit_c=84.0,
            vibration_mm_s=1.4, nominal_power_kw=4.2, power_kw=4.2, x=220, y=130,
        ),
        Machine(
            id="M2-REFLOW-A", name="Reflow Oven A", role="Thermal solder reflow",
            line_id="LINE-A", stage=2, compatible_skus=list(SKUS),
            max_wip=2, max_queue=3, cycle_ticks=3,
            nominal_temp_c=71.0, temperature_c=71.0, temp_limit_c=95.0,
            vibration_mm_s=1.1, nominal_power_kw=6.4, power_kw=6.4, x=450, y=130,
        ),
        Machine(
            id="M3-AOI-A", name="AOI & Flash A", role="Optical check & firmware flash",
            line_id="LINE-A", stage=3, compatible_skus=list(SKUS),
            max_wip=2, max_queue=5, cycle_ticks=3,
            nominal_temp_c=46.0, temperature_c=46.0, temp_limit_c=75.0,
            vibration_mm_s=0.9, nominal_power_kw=3.1, power_kw=3.1, x=680, y=130,
        ),
        Machine(
            id="M4-SMT-B", name="Flexible Mounter B", role="Secondary SMT & module placement",
            line_id="LINE-B", stage=1, compatible_skus=list(SKUS),
            max_wip=2, max_queue=5, cycle_ticks=3,
            nominal_temp_c=54.0, temperature_c=54.0, temp_limit_c=84.0,
            vibration_mm_s=1.3, nominal_power_kw=4.0, power_kw=4.0, x=220, y=340,
        ),
        Machine(
            id="M5-PRESS-B", name="Thermal Bond & Press B", role="Multi-stage thermal bond / reflow alt",
            line_id="LINE-B", stage=2, compatible_skus=list(SKUS),
            max_wip=3, max_queue=6, cycle_ticks=3,
            nominal_temp_c=63.0, temperature_c=63.0, temp_limit_c=88.0,
            vibration_mm_s=1.6, nominal_power_kw=5.6, power_kw=5.6, x=450, y=340,
        ),
        Machine(
            id="M6-TEST-B", name="Calibration & Burn-In B", role="Power & calibration verification",
            line_id="LINE-B", stage=3, compatible_skus=list(SKUS),
            max_wip=2, max_queue=3, cycle_ticks=3,
            nominal_temp_c=48.0, temperature_c=48.0, temp_limit_c=78.0,
            vibration_mm_s=1.0, nominal_power_kw=3.3, power_kw=3.3, x=680, y=340,
        ),
    ]
    return {m.id: m for m in specs}


def _initial_junctions() -> dict[str, Junction]:
    items = [
        Junction(id="J1-INBOUND", name="Inbound Splitter", kind="split", line_a_share=0.5, x=95, y=235),
        Junction(id="J2-XOVER-1", name="Stage 1→2 Crossover", kind="crossover", x=335, y=235),
        Junction(id="J3-XOVER-2", name="Stage 2→3 Crossover", kind="crossover", x=565, y=235),
        Junction(id="J4-QC-MERGE", name="QC Merge Gate", kind="merge", x=795, y=235),
    ]
    return {j.id: j for j in items}


def _initial_conveyors() -> dict[str, ConveyorBelt]:
    items = [
        ConveyorBelt(id="C-A1", from_node="J1-INBOUND", to_node="M1-SMT-A", line_id="LINE-A", speed=0.38, capacity=5),
        ConveyorBelt(id="C-A2", from_node="M1-SMT-A", to_node="M2-REFLOW-A", line_id="LINE-A", speed=0.34, capacity=5),
        ConveyorBelt(id="C-A3", from_node="M2-REFLOW-A", to_node="M3-AOI-A", line_id="LINE-A", speed=0.34, capacity=5),
        ConveyorBelt(id="C-A4", from_node="M3-AOI-A", to_node="J4-QC-MERGE", line_id="LINE-A", speed=0.38, capacity=5),
        ConveyorBelt(id="C-B1", from_node="J1-INBOUND", to_node="M4-SMT-B", line_id="LINE-B", speed=0.38, capacity=5),
        ConveyorBelt(id="C-B2", from_node="M4-SMT-B", to_node="M5-PRESS-B", line_id="LINE-B", speed=0.34, capacity=5),
        ConveyorBelt(id="C-B3", from_node="M5-PRESS-B", to_node="M6-TEST-B", line_id="LINE-B", speed=0.34, capacity=5),
        ConveyorBelt(id="C-B4", from_node="M6-TEST-B", to_node="J4-QC-MERGE", line_id="LINE-B", speed=0.38, capacity=5),
        ConveyorBelt(id="C-X12", from_node="J2-XOVER-1", to_node="M5-PRESS-B", line_id="XOVER", speed=0.36, capacity=6, active_route=False),
        ConveyorBelt(id="C-X23", from_node="J3-XOVER-2", to_node="M3-AOI-A", line_id="XOVER", speed=0.36, capacity=6, active_route=False),
        ConveyorBelt(id="C-QC-IN", from_node="J4-QC-MERGE", to_node="QC-1", line_id="QC", speed=0.45, capacity=6),
        ConveyorBelt(id="C-QC-OUT", from_node="QC-1", to_node="FINISHED-GOODS", line_id="QC", speed=0.5, capacity=8),
    ]
    return {c.id: c for c in items}


def _machine_out_belt(machine_id: str) -> str:
    return {
        "M1-SMT-A": "C-A2",
        "M2-REFLOW-A": "C-A3",
        "M3-AOI-A": "C-A4",
        "M4-SMT-B": "C-B2",
        "M5-PRESS-B": "C-B3",
        "M6-TEST-B": "C-B4",
    }[machine_id]


def _machine_in_belt(machine_id: str) -> str:
    return {
        "M1-SMT-A": "C-A1",
        "M2-REFLOW-A": "C-A2",
        "M3-AOI-A": "C-A3",
        "M4-SMT-B": "C-B1",
        "M5-PRESS-B": "C-B2",
        "M6-TEST-B": "C-B3",
    }[machine_id]


class FactorySimEngine:
    """Deterministic discrete-tick factory digital twin with routing & capacity physics."""

    def __init__(self, seed: int = 42) -> None:
        self.seed = seed
        self.reset(seed=seed)

    def reset(self, seed: int | None = None) -> FactorySnapshot:
        if seed is not None:
            self.seed = seed
        self.rng = random.Random(self.seed)
        self.tick_count = 0
        self.running = True
        self.speed_multiplier = 1.0
        self.batch_seq = 100
        self.alarm_seq = 0
        self.lines: dict[LineId, LineState] = {
            "LINE-A": LineState(id="LINE-A", name="Line A · Precision SMT", feed_rate=1.0),
            "LINE-B": LineState(id="LINE-B", name="Line B · Flexible Module", feed_rate=1.0),
        }
        self.machines = _initial_machines()
        self.junctions = _initial_junctions()
        self.conveyors = _initial_conveyors()
        self.batches: dict[str, Batch] = {}
        self.qc = QCState()
        self.raw_units: dict[ProductSKU, int] = {"PCB-CTRL": 600, "SENSOR-MOD": 600, "PWR-BOARD": 600}
        self.finished_units: dict[ProductSKU, int] = {"PCB-CTRL": 0, "SENSOR-MOD": 0, "PWR-BOARD": 0}
        self.scrapped_units = 0
        self.cumulative_energy_kwh = 0.0
        self.capacity_violations = 0
        self.recent_overload_ticks = 0
        self.alarms: deque[Alarm] = deque(maxlen=40)
        self._spawn_acc: dict[LineId, float] = {"LINE-A": 0.4, "LINE-B": 0.4}
        self._completed_per_tick: deque[int] = deque(maxlen=THROUGHPUT_WINDOW)
        self.baseline_throughput_upm = 0.0
        self._alarms_seen_recent: set[str] = set()

        for _ in range(WARMUP_TICKS):
            self._advance_one_tick()
        self.baseline_throughput_upm = max(12.0, self._compute_throughput_upm())
        self.tick_count = 0
        self.capacity_violations = 0
        self.recent_overload_ticks = 0
        self.alarms.clear()
        return self.snapshot()

    def clone(self) -> FactorySimEngine:
        """Create an isolated staging shadow copy at the exact current state."""
        return copy.deepcopy(self)

    def _emit_alarm(self, severity: Literal["INFO", "WARNING", "CRITICAL"], code: str, source: str, message: str) -> None:
        key = f"{code}:{source}:{severity}"
        if self.alarms and any(a.code == code and a.source == source and self.tick_count - a.tick < 6 for a in self.alarms):
            return
        self.alarm_seq += 1
        self.alarms.appendleft(
            Alarm(
                id=f"ALM-{self.alarm_seq:04d}",
                severity=severity,
                code=code,
                source=source,
                message=message,
                tick=self.tick_count,
            )
        )
        self._alarms_seen_recent.add(key)

    def _route_for_line(self, line_id: LineId) -> list[str]:
        j2 = self.junctions["J2-XOVER-1"]
        j3 = self.junctions["J3-XOVER-2"]
        if line_id == "LINE-A":
            stage2 = "M5-PRESS-B" if j2.divert_a_to_b else "M2-REFLOW-A"
            if stage2 == "M5-PRESS-B":
                stage3 = "M3-AOI-A" if (j3.divert_b_to_a and j3.return_a_ratio >= 0.5) else "M6-TEST-B"
            else:
                stage3 = "M6-TEST-B" if (j3.divert_a_to_b and (self.machines["M3-AOI-A"].status == "FAILED" or j3.return_b_ratio < 0.5)) else "M3-AOI-A"
            return ["M1-SMT-A", stage2, stage3, "QC-1"]
        stage2 = "M2-REFLOW-A" if j2.divert_b_to_a else "M5-PRESS-B"
        if stage2 == "M2-REFLOW-A":
            stage3 = "M6-TEST-B" if (j3.divert_a_to_b and j3.return_b_ratio >= 0.5) else "M3-AOI-A"
        else:
            stage3 = "M3-AOI-A" if (j3.divert_b_to_a and (self.machines["M6-TEST-B"].status == "FAILED" or j3.return_a_ratio < 0.5)) else "M6-TEST-B"
        return ["M4-SMT-B", stage2, stage3, "QC-1"]

    def _spawn_inbound(self) -> None:
        j1 = self.junctions["J1-INBOUND"]
        shares: dict[LineId, float] = {
            "LINE-A": j1.line_a_share * 2.0,
            "LINE-B": (1.0 - j1.line_a_share) * 2.0,
        }
        for line_id in ("LINE-A", "LINE-B"):
            line = self.lines[line_id]
            belt_id = "C-A1" if line_id == "LINE-A" else "C-B1"
            belt = self.conveyors[belt_id]
            if not line.active or len(belt.batch_ids) >= belt.capacity:
                continue
            self._spawn_acc[line_id] += 0.40 * line.feed_rate * shares[line_id]
            if self._spawn_acc[line_id] >= 1.0:
                self._spawn_acc[line_id] -= 1.0
                sku = self.rng.choice(SKUS)
                if self.raw_units[sku] < BATCH_UNITS:
                    self.raw_units[sku] += 300  # auto-replenish warehouse feeder
                self.raw_units[sku] -= BATCH_UNITS
                self.batch_seq += 1
                batch_id = f"B-{self.batch_seq}"
                route = self._route_for_line(line_id)
                batch = Batch(
                    id=batch_id,
                    sku=sku,
                    units=BATCH_UNITS,
                    origin_line=line_id,
                    target_line=line_id,
                    route=route,
                    route_index=0,
                    location_type="conveyor",
                    location_id=belt_id,
                    progress=0.05,
                    status="moving",
                    created_tick=self.tick_count,
                )
                self.batches[batch_id] = batch
                belt.batch_ids.append(batch_id)

    def _next_machine_for_batch(self, batch: Batch) -> str:
        return batch.route[batch.route_index]

    def _can_enter_machine(self, machine_id: str, belt_id: str | None = None) -> bool:
        m = self.machines[machine_id]
        if m.status in ("FAILED", "MAINTENANCE"):
            return False
        if belt_id in ("C-A1", "C-B1"):
            return len(m.queue) < m.max_queue
        if belt_id in ("C-X12", "C-X23"):
            return len(m.queue) < max(1, m.max_queue - 1)
        return len(m.queue) < (m.max_queue + 2)

    def _advance_conveyors(self) -> None:
        j2 = self.junctions["J2-XOVER-1"]
        j3 = self.junctions["J3-XOVER-2"]
        self.conveyors["C-X12"].active_route = j2.divert_a_to_b or j2.divert_b_to_a
        self.conveyors["C-X23"].active_route = j3.divert_a_to_b or j3.divert_b_to_a

        for belt in self.conveyors.values():
            belt.jammed = False
            new_ids: list[str] = []
            # Process batches in belt order (front-most first if sorted descending by progress)
            ordered = sorted(belt.batch_ids, key=lambda bid: self.batches[bid].progress, reverse=True)
            front_blocked_pos = 1.0
            for bid in ordered:
                b = self.batches[bid]
                if b.location_id != belt.id or b.location_type != "conveyor":
                    continue

                # Dynamic crossover diversion at J2-XOVER-1 (progress >= 0.35 on C-A2 or C-B2)
                if belt.id == "C-A2" and j2.divert_a_to_b and b.progress >= 0.35 and len(self.conveyors["C-X12"].batch_ids) < self.conveyors["C-X12"].capacity:
                    stage3 = "M3-AOI-A" if (j3.divert_b_to_a and (b.origin_line == "LINE-A" or j3.return_a_ratio >= 0.5)) else "M6-TEST-B"
                    b.route = [b.route[0], "M5-PRESS-B", stage3, "QC-1"]
                    b.route_index = 1
                    b.target_line = "LINE-B"
                    b.rerouted = True
                    b.status = "rerouted"
                    b.location_id = "C-X12"
                    b.progress = 0.08
                    self.conveyors["C-X12"].to_node = "M5-PRESS-B"
                    self.conveyors["C-X12"].batch_ids.append(bid)
                    continue

                if belt.id == "C-B2" and j2.divert_b_to_a and b.progress >= 0.35 and len(self.conveyors["C-X12"].batch_ids) < self.conveyors["C-X12"].capacity:
                    stage3 = "M6-TEST-B" if (j3.divert_a_to_b and (b.origin_line == "LINE-B" or j3.return_b_ratio >= 0.5)) else "M3-AOI-A"
                    b.route = [b.route[0], "M2-REFLOW-A", stage3, "QC-1"]
                    b.route_index = 1
                    b.target_line = "LINE-A"
                    b.rerouted = True
                    b.status = "rerouted"
                    b.location_id = "C-X12"
                    b.progress = 0.08
                    self.conveyors["C-X12"].to_node = "M2-REFLOW-A"
                    self.conveyors["C-X12"].batch_ids.append(bid)
                    continue

                # Dynamic crossover diversion at J3-XOVER-2 (progress >= 0.35 on C-B3 or C-A3)
                if belt.id == "C-B3" and j3.divert_b_to_a and b.progress >= 0.35:
                    should_cross = (b.route[b.route_index] == "M3-AOI-A") or (b.origin_line == "LINE-A" and j3.return_a_ratio >= 0.5)
                    if should_cross and len(self.conveyors["C-X23"].batch_ids) < self.conveyors["C-X23"].capacity:
                        b.route = [b.route[0], b.route[1], "M3-AOI-A", "QC-1"]
                        b.route_index = 2
                        b.target_line = "LINE-A"
                        b.rerouted = True
                        b.status = "rerouted"
                        b.location_id = "C-X23"
                        b.progress = 0.08
                        self.conveyors["C-X23"].to_node = "M3-AOI-A"
                        self.conveyors["C-X23"].batch_ids.append(bid)
                        continue

                if belt.id == "C-A3" and j3.divert_a_to_b and b.progress >= 0.35:
                    should_cross = (b.route[b.route_index] == "M6-TEST-B") or (b.origin_line == "LINE-B" and j3.return_b_ratio >= 0.5)
                    if should_cross and len(self.conveyors["C-X23"].batch_ids) < self.conveyors["C-X23"].capacity:
                        b.route = [b.route[0], b.route[1], "M6-TEST-B", "QC-1"]
                        b.route_index = 2
                        b.target_line = "LINE-B"
                        b.rerouted = True
                        b.status = "rerouted"
                        b.location_id = "C-X23"
                        b.progress = 0.08
                        self.conveyors["C-X23"].to_node = "M6-TEST-B"
                        self.conveyors["C-X23"].batch_ids.append(bid)
                        continue

                candidate = min(1.0, b.progress + belt.speed)
                max_pos = front_blocked_pos - 0.16
                target_node = belt.to_node
                if belt.id == "C-X12":
                    target_node = self._next_machine_for_batch(b)
                elif belt.id == "C-X23":
                    target_node = self._next_machine_for_batch(b)

                if candidate >= 0.98:
                    # Arrived at end of belt
                    if target_node == "FINISHED-GOODS":
                        b.location_type = "finished"
                        b.location_id = "FINISHED-GOODS"
                        b.progress = 1.0
                        b.status = "completed"
                        b.completed_tick = self.tick_count
                        self.finished_units[b.sku] += b.units
                        self._tick_completed += b.units
                        continue
                    if target_node == "J4-QC-MERGE":
                        qc_in = self.conveyors["C-QC-IN"]
                        if len(qc_in.batch_ids) < qc_in.capacity:
                            b.location_type = "conveyor"
                            b.location_id = "C-QC-IN"
                            b.progress = 0.05
                            b.status = "rerouted" if b.rerouted else "moving"
                            qc_in.batch_ids.append(bid)
                            continue
                    elif target_node == "QC-1":
                        if len(self.qc.queue) < self.qc.max_queue:
                            b.location_type = "qc"
                            b.location_id = "QC-1"
                            b.progress = 0.0
                            b.status = "queued"
                            self.qc.queue.append(bid)
                            continue
                    elif target_node in self.machines:
                        m = self.machines[target_node]
                        if self._can_enter_machine(target_node, belt.id):
                            b.location_type = "queue"
                            b.location_id = target_node
                            b.progress = 0.0
                            b.status = "queued"
                            m.queue.append(bid)
                            if len(m.queue) > m.max_queue:
                                self.capacity_violations += 1
                                self.recent_overload_ticks = 4
                                self._emit_alarm(
                                    "WARNING", "CAPACITY_EXCEEDED", m.id,
                                    f"{m.id} input queue ({len(m.queue)}) exceeded safe capacity ({m.max_queue}).",
                                )
                            continue

                    # Blocked at belt exit
                    b.progress = min(0.88, max_pos)
                    b.status = "blocked"
                    b.wait_ticks += 1
                    belt.jammed = True
                    front_blocked_pos = b.progress
                    new_ids.append(bid)
                else:
                    if candidate > max_pos and front_blocked_pos < 0.95:
                        b.progress = max(b.progress, max_pos)
                        b.status = "blocked"
                        b.wait_ticks += 1
                        belt.jammed = True
                        front_blocked_pos = b.progress
                    else:
                        b.progress = candidate
                        b.status = "rerouted" if b.rerouted else "moving"
                    new_ids.append(bid)

            belt.batch_ids = list(reversed(new_ids))

    def _advance_machines(self) -> None:
        for m in self.machines.values():
            if m.status in ("FAILED", "MAINTENANCE"):
                m.power_kw = 0.4
                if m.failure_mode == "overheat":
                    m.temperature_c = max(m.temp_limit_c + 6.0, round(m.temperature_c - 0.1, 1))
                continue

            # Pull from queue up to max_wip
            while len(m.active_batches) < m.max_wip and m.queue:
                bid = m.queue.pop(0)
                b = self.batches[bid]
                if b.sku not in m.compatible_skus:
                    b.location_type = "scrapped"
                    b.status = "scrapped"
                    self.scrapped_units += b.units
                    self._emit_alarm("CRITICAL", "SKU_INCOMPATIBLE", m.id, f"{bid} ({b.sku}) incompatible with {m.id}.")
                    continue
                b.location_type = "machine"
                b.location_id = m.id
                b.status = "processing"
                b.remaining_process_ticks = m.cycle_ticks
                b.progress = 0.0
                m.active_batches.append(bid)

            overloaded = len(m.queue) > m.max_queue
            if overloaded:
                m.status = "OVERLOADED"
                m.overloaded_ticks += 1
                m.temperature_c = min(m.temp_limit_c + 8.0, round(m.temperature_c + 2.4, 1))
                m.vibration_mm_s = round(m.vibration_mm_s + 0.15, 2)
                m.power_kw = round(m.nominal_power_kw * 1.45, 2)
                self.recent_overload_ticks = 4
            elif m.active_batches:
                m.status = "RUNNING"
                load_ratio = len(m.active_batches) / m.max_wip
                target_temp = m.nominal_temp_c + 8.0 * load_ratio
                m.temperature_c = round(m.temperature_c + (target_temp - m.temperature_c) * 0.35, 1)
                m.vibration_mm_s = round(1.0 + 0.6 * load_ratio, 2)
                m.power_kw = round(m.nominal_power_kw * (0.55 + 0.45 * load_ratio), 2)
            else:
                m.status = "IDLE"
                m.temperature_c = round(m.temperature_c + (m.nominal_temp_c - 12.0 - m.temperature_c) * 0.25, 1)
                m.power_kw = round(m.nominal_power_kw * 0.28, 2)

            if m.temperature_c > m.temp_limit_c and m.status != "FAILED":
                self._emit_alarm(
                    "WARNING", "THERMAL_HIGH", m.id,
                    f"{m.id} temperature {m.temperature_c:.1f}°C exceeded thermal limit {m.temp_limit_c:.1f}°C.",
                )

            still_active: list[str] = []
            out_belt_id = _machine_out_belt(m.id)
            out_belt = self.conveyors[out_belt_id]
            for bid in m.active_batches:
                b = self.batches[bid]
                if overloaded:
                    b.quality_score = max(55.0, round(b.quality_score - 6.0, 1))
                if b.remaining_process_ticks > 0:
                    b.remaining_process_ticks -= 1
                b.progress = round(1.0 - (b.remaining_process_ticks / max(1, m.cycle_ticks)), 2)

                if b.remaining_process_ticks <= 0:
                    # Try placing onto outgoing belt
                    if len(out_belt.batch_ids) < out_belt.capacity:
                        b.route_index = min(len(b.route) - 1, b.route_index + 1)
                        b.location_type = "conveyor"
                        b.location_id = out_belt_id
                        b.progress = 0.05
                        b.status = "rerouted" if b.rerouted else "moving"
                        out_belt.batch_ids.append(bid)
                        m.processed_batches += 1
                    else:
                        b.status = "blocked"
                        b.wait_ticks += 1
                        out_belt.jammed = True
                        still_active.append(bid)
                else:
                    still_active.append(bid)
            m.active_batches = still_active

    def _advance_qc(self) -> None:
        while len(self.qc.active_batches) < self.qc.max_wip and self.qc.queue:
            bid = self.qc.queue.pop(0)
            b = self.batches[bid]
            b.location_type = "qc"
            b.location_id = "QC-1"
            b.status = "inspecting"
            b.remaining_process_ticks = 2
            self.qc.active_batches.append(bid)

        out_belt = self.conveyors["C-QC-OUT"]
        still_inspecting: list[str] = []
        for bid in self.qc.active_batches:
            b = self.batches[bid]
            b.remaining_process_ticks -= 1
            if b.remaining_process_ticks <= 0:
                if b.quality_score >= self.qc.min_quality_score:
                    self.qc.passed_batches += 1
                    b.location_type = "conveyor"
                    b.location_id = "C-QC-OUT"
                    b.progress = 0.1
                    b.status = "rerouted" if b.rerouted else "moving"
                    out_belt.batch_ids.append(bid)
                else:
                    self.qc.failed_batches += 1
                    self.scrapped_units += b.units
                    b.location_type = "scrapped"
                    b.status = "scrapped"
                    self._emit_alarm(
                        "WARNING", "QC_REJECT", "QC-1",
                        f"Batch {bid} failed quality inspection (score {b.quality_score:.1f} < {self.qc.min_quality_score:.0f}).",
                    )
            else:
                still_inspecting.append(bid)
        self.qc.active_batches = still_inspecting
        total_qc = self.qc.passed_batches + self.qc.failed_batches
        self.qc.pass_rate_pct = round(100.0 * self.qc.passed_batches / total_qc, 1) if total_qc else 100.0
        self.qc.status = "DEGRADED" if self.qc.pass_rate_pct < 92.0 else "ACTIVE"

    def _advance_one_tick(self) -> None:
        self.tick_count += 1
        self._tick_completed = 0
        if self.recent_overload_ticks > 0:
            self.recent_overload_ticks -= 1
        self._advance_qc()
        self._advance_machines()
        self._advance_conveyors()
        self._spawn_inbound()
        self._completed_per_tick.append(self._tick_completed)
        total_kw = self._total_power_kw()
        self.cumulative_energy_kwh = round(self.cumulative_energy_kwh + total_kw * (15.0 / 3600.0), 3)
        if total_kw > ENERGY_BUDGET_KW:
            self._emit_alarm(
                "CRITICAL", "POWER_BUDGET_EXCEEDED", "PLANT-GRID",
                f"Total plant draw {total_kw:.1f} kW exceeded {ENERGY_BUDGET_KW:.1f} kW budget.",
            )

    def step(self, steps: int = 1) -> FactorySnapshot:
        if steps < 1 or steps > 200:
            raise FactorySimError("invalid_steps", "steps must be between 1 and 200", 422)
        for _ in range(steps):
            self._advance_one_tick()
        return self.snapshot()

    def inject_failure(
        self, machine_id: str, mode: FailureMode = "overheat", temp_c: float | None = None,
    ) -> Machine:
        m = self.machines.get(machine_id)
        if m is None:
            raise FactorySimError("unknown_machine", f"Unknown machine {machine_id}", 404)
        m.status = "FAILED"
        m.failure_mode = mode
        if mode == "overheat":
            m.temperature_c = temp_c if temp_c is not None else round(m.temp_limit_c + 9.4, 1)
            m.failure_reason = f"Spindle/thermal zone overheated ({m.temperature_c:.1f}°C > {m.temp_limit_c:.1f}°C limit)"
            code = "MACHINE_OVERHEAT"
        elif mode == "jam":
            m.failure_reason = "Mechanical actuator jam detected on stage transfer"
            code = "MACHINE_JAM"
        else:
            m.failure_reason = "Drive bus undervoltage / power fault"
            code = "POWER_FAULT"
        m.power_kw = 0.4
        self._emit_alarm("CRITICAL", code, m.id, f"{m.id} tripped offline: {m.failure_reason}")
        return m

    def repair_machine(self, machine_id: str) -> Machine:
        m = self.machines.get(machine_id)
        if m is None:
            raise FactorySimError("unknown_machine", f"Unknown machine {machine_id}", 404)
        m.status = "RUNNING" if m.active_batches else "IDLE"
        m.failure_mode = None
        m.failure_reason = None
        m.temperature_c = m.nominal_temp_c
        m.vibration_mm_s = 1.2
        m.power_kw = m.nominal_power_kw
        self._emit_alarm("INFO", "MACHINE_REPAIRED", m.id, f"{m.id} restored to operational state.")
        return m

    def set_junction_route(
        self,
        junction_id: str,
        *,
        line_a_share: float | None = None,
        divert_a_to_b: bool | None = None,
        divert_b_to_a: bool | None = None,
        return_a_ratio: float | None = None,
        return_b_ratio: float | None = None,
    ) -> Junction:
        j = self.junctions.get(junction_id)
        if j is None:
            raise FactorySimError("unknown_junction", f"Unknown junction {junction_id}", 404)
        if line_a_share is not None:
            if not 0.0 <= line_a_share <= 1.0:
                raise FactorySimError("invalid_ratio", "line_a_share must be between 0.0 and 1.0", 422)
            j.line_a_share = round(line_a_share, 2)
        if divert_a_to_b is not None:
            j.divert_a_to_b = divert_a_to_b
        if divert_b_to_a is not None:
            j.divert_b_to_a = divert_b_to_a
        if return_a_ratio is not None:
            j.return_a_ratio = round(max(0.0, min(1.0, return_a_ratio)), 2)
        if return_b_ratio is not None:
            j.return_b_ratio = round(max(0.0, min(1.0, return_b_ratio)), 2)
        return j

    def throttle_line(self, line_id: LineId, feed_rate: float) -> LineState:
        line = self.lines.get(line_id)
        if line is None:
            raise FactorySimError("unknown_line", f"Unknown line {line_id}", 404)
        if not 0.1 <= feed_rate <= 2.0:
            raise FactorySimError("invalid_feed_rate", "feed_rate must be between 0.1 and 2.0", 422)
        line.feed_rate = round(feed_rate, 2)
        return line

    def reroute_batch(self, batch_id: str, target_machine_id: str, return_to_line: LineId | None = None) -> Batch:
        batch = self.batches.get(batch_id)
        if batch is None:
            raise FactorySimError("unknown_batch", f"Unknown batch {batch_id}", 404)
        if batch.location_type in ("finished", "scrapped"):
            raise FactorySimError("batch_terminal", f"Batch {batch_id} is already {batch.location_type}", 409)
        target = self.machines.get(target_machine_id)
        if target is None:
            raise FactorySimError("unknown_machine", f"Unknown target machine {target_machine_id}", 404)
        if target.status in ("FAILED", "MAINTENANCE"):
            raise FactorySimError("target_offline", f"Target machine {target_machine_id} is {target.status}", 409)
        if batch.sku not in target.compatible_skus:
            raise FactorySimError("incompatible_sku", f"{batch.sku} is not compatible with {target_machine_id}", 422)
        if len(target.queue) >= target.max_queue:
            raise FactorySimError(
                "capacity_exceeded",
                f"{target_machine_id} queue is at capacity ({len(target.queue)}/{target.max_queue}); throttle upstream feed first.",
                409,
            )

        # Remove from current conveyor or machine queue
        if batch.location_type == "conveyor":
            old_belt = self.conveyors[batch.location_id]
            if batch_id in old_belt.batch_ids:
                old_belt.batch_ids.remove(batch_id)
        elif batch.location_type == "queue":
            old_machine = self.machines[batch.location_id]
            if batch_id in old_machine.queue:
                old_machine.queue.remove(batch_id)
        else:
            raise FactorySimError("batch_in_process", f"Batch {batch_id} is currently {batch.location_type}", 409)

        stage = target.stage
        if stage == 2:
            stage3 = "M3-AOI-A" if (return_to_line == "LINE-A" or (return_to_line is None and batch.origin_line == "LINE-A" and self.machines["M3-AOI-A"].status != "FAILED")) else "M6-TEST-B"
            batch.route = [batch.route[0], target_machine_id, stage3, "QC-1"]
            batch.route_index = 1
            xover_id = "C-X12"
        elif stage == 3:
            batch.route = [batch.route[0], batch.route[1], target_machine_id, "QC-1"]
            batch.route_index = 2
            xover_id = "C-X23"
        else:
            xover_id = "C-A1" if target.line_id == "LINE-A" else "C-B1"
            batch.route = [target_machine_id, "M5-PRESS-B" if target.line_id == "LINE-B" else "M2-REFLOW-A", "M6-TEST-B" if target.line_id == "LINE-B" else "M3-AOI-A", "QC-1"]
            batch.route_index = 0

        belt = self.conveyors[xover_id]
        belt.active_route = True
        belt.to_node = target_machine_id
        batch.location_type = "conveyor"
        batch.location_id = xover_id
        batch.progress = 0.12
        batch.target_line = target.line_id
        batch.rerouted = True
        batch.status = "rerouted"
        belt.batch_ids.append(batch_id)
        return batch

    def _compute_throughput_upm(self) -> float:
        if not self._completed_per_tick:
            return 0.0
        avg_per_tick = sum(self._completed_per_tick) / len(self._completed_per_tick)
        return round(avg_per_tick * TICKS_PER_MINUTE, 2)

    def _total_power_kw(self) -> float:
        machines_kw = sum(m.power_kw for m in self.machines.values())
        belts_kw = sum(0.35 if b.batch_ids else 0.12 for b in self.conveyors.values())
        qc_kw = 2.1 if self.qc.active_batches else 0.8
        return round(machines_kw + belts_kw + qc_kw, 2)

    def snapshot(self) -> FactorySnapshot:
        throughput_upm = self._compute_throughput_upm()
        total_power_kw = self._total_power_kw()
        active_machines = sum(1 for m in self.machines.values() if m.status in ("RUNNING", "IDLE", "OVERLOADED"))
        failed_machines = sum(1 for m in self.machines.values() if m.status == "FAILED")
        queued_batches = sum(len(m.queue) for m in self.machines.values()) + len(self.qc.queue)
        blocked_batches = sum(1 for b in self.batches.values() if b.status == "blocked")
        completed_batches = sum(1 for b in self.batches.values() if b.status == "completed")
        completed_units = sum(self.finished_units.values())

        for line_id, line in self.lines.items():
            line_machines = [m for m in self.machines.values() if m.line_id == line_id]
            line.wip_count = sum(len(m.active_batches) + len(m.queue) for m in line_machines)
            line.bottleneck = any(m.status == "FAILED" or len(m.queue) >= m.max_queue for m in line_machines)
            line_share = self.junctions["J1-INBOUND"].line_a_share if line_id == "LINE-A" else (1.0 - self.junctions["J1-INBOUND"].line_a_share)
            line.throughput_upm = round(throughput_upm * line_share, 2)

        if total_power_kw > ENERGY_BUDGET_KW or self.recent_overload_ticks > 0 or failed_machines >= 2:
            factory_status: Literal["NORMAL", "DEGRADED", "CRITICAL", "RECOVERED"] = "CRITICAL"
        elif failed_machines > 0:
            j2 = self.junctions["J2-XOVER-1"]
            j3 = self.junctions["J3-XOVER-2"]
            crossover_active = j2.divert_a_to_b or j2.divert_b_to_a or j3.divert_a_to_b or j3.divert_b_to_a
            if (
                crossover_active
                and blocked_batches <= 1
                and throughput_upm >= max(8.0, 0.70 * self.baseline_throughput_upm)
                and self.qc.pass_rate_pct >= 95.0
            ):
                factory_status = "RECOVERED"
            else:
                factory_status = "DEGRADED"
        else:
            factory_status = "NORMAL"

        active_batches = [
            b.model_copy() for b in self.batches.values()
            if b.location_type != "finished" or (b.completed_tick is not None and self.tick_count - b.completed_tick <= 6)
        ]

        return FactorySnapshot(
            seed=self.seed,
            tick=self.tick_count,
            running=self.running,
            speed_multiplier=self.speed_multiplier,
            lines=list(self.lines.values()),
            machines=[m.model_copy() for m in self.machines.values()],
            junctions=[j.model_copy() for j in self.junctions.values()],
            conveyors=[c.model_copy() for c in self.conveyors.values()],
            batches=active_batches,
            inventory=InventoryState(
                raw_units=dict(self.raw_units),
                wip_units=sum(b.units for b in self.batches.values() if b.location_type not in ("finished", "scrapped")),
                wip_batches=sum(1 for b in self.batches.values() if b.location_type not in ("finished", "scrapped")),
                finished_units=dict(self.finished_units),
                scrapped_units=self.scrapped_units,
            ),
            qc=self.qc.model_copy(),
            metrics=FactoryMetrics(
                factory_status=factory_status,
                throughput_upm=throughput_upm,
                baseline_throughput_upm=self.baseline_throughput_upm,
                active_machines=active_machines,
                failed_machines=failed_machines,
                total_machines=len(self.machines),
                queued_batches=queued_batches,
                blocked_batches=blocked_batches,
                completed_batches=completed_batches,
                completed_units=completed_units,
                total_power_kw=total_power_kw,
                energy_budget_kw=ENERGY_BUDGET_KW,
                cumulative_energy_kwh=self.cumulative_energy_kwh,
                qc_pass_rate_pct=self.qc.pass_rate_pct,
                capacity_violations=self.capacity_violations,
            ),
            alarms=list(self.alarms),
        )
