"""Pydantic v2 state and telemetry schemas for FactorySim."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MachineStatus = Literal["RUNNING", "IDLE", "FAILED", "OVERLOADED", "MAINTENANCE"]
FailureMode = Literal["overheat", "jam", "power_fault"]
ProductSKU = Literal["PCB-CTRL", "SENSOR-MOD", "PWR-BOARD"]
BatchStatus = Literal["moving", "queued", "processing", "blocked", "rerouted", "inspecting", "completed", "scrapped"]
LineId = Literal["LINE-A", "LINE-B"]


class Machine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    role: str
    line_id: LineId
    stage: int = Field(ge=1, le=4)
    status: MachineStatus = "RUNNING"
    failure_mode: FailureMode | None = None
    failure_reason: str | None = None
    compatible_skus: list[ProductSKU]
    max_wip: int = Field(ge=1)
    max_queue: int = Field(ge=1)
    cycle_ticks: int = Field(ge=1)
    nominal_temp_c: float
    temperature_c: float
    temp_limit_c: float
    vibration_mm_s: float
    nominal_power_kw: float
    power_kw: float
    active_batches: list[str] = Field(default_factory=list)
    queue: list[str] = Field(default_factory=list)
    processed_batches: int = 0
    overloaded_ticks: int = 0
    x: float
    y: float


class LineState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: LineId
    name: str
    feed_rate: float = Field(default=1.0, ge=0.1, le=2.0)
    active: bool = True
    bottleneck: bool = False
    throughput_upm: float = 0.0
    wip_count: int = 0


class Junction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    kind: Literal["split", "crossover", "merge"]
    line_a_share: float = Field(default=0.5, ge=0.0, le=1.0)
    divert_a_to_b: bool = False
    divert_b_to_a: bool = False
    return_a_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    return_b_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    x: float
    y: float


class ConveyorBelt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    from_node: str
    to_node: str
    line_id: str
    speed: float = Field(default=0.34, gt=0.0, le=1.0)
    capacity: int = Field(default=5, ge=1)
    jammed: bool = False
    active_route: bool = True
    batch_ids: list[str] = Field(default_factory=list)


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    sku: ProductSKU
    units: int = Field(ge=1)
    origin_line: LineId
    target_line: LineId
    route: list[str]
    route_index: int = 0
    location_type: Literal["conveyor", "queue", "machine", "qc", "finished", "scrapped"]
    location_id: str
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    remaining_process_ticks: int = 0
    status: BatchStatus = "moving"
    rerouted: bool = False
    quality_score: float = Field(default=99.0, ge=0.0, le=100.0)
    created_tick: int = 0
    completed_tick: int | None = None
    wait_ticks: int = 0


class InventoryState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_units: dict[ProductSKU, int]
    wip_units: int
    wip_batches: int
    finished_units: dict[ProductSKU, int]
    scrapped_units: int


class QCState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = "QC-1"
    status: Literal["ACTIVE", "DEGRADED"] = "ACTIVE"
    bypass_allowed: bool = False
    min_quality_score: float = 90.0
    max_wip: int = 4
    max_queue: int = 8
    active_batches: list[str] = Field(default_factory=list)
    queue: list[str] = Field(default_factory=list)
    passed_batches: int = 0
    failed_batches: int = 0
    pass_rate_pct: float = 100.0


class Alarm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    severity: Literal["INFO", "WARNING", "CRITICAL"]
    code: str
    source: str
    message: str
    tick: int


class FactoryMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factory_status: Literal["NORMAL", "DEGRADED", "CRITICAL", "RECOVERED"]
    throughput_upm: float
    baseline_throughput_upm: float
    active_machines: int
    failed_machines: int
    total_machines: int
    queued_batches: int
    blocked_batches: int
    completed_batches: int
    completed_units: int
    total_power_kw: float
    energy_budget_kw: float = 34.0
    cumulative_energy_kwh: float
    qc_pass_rate_pct: float
    capacity_violations: int = 0


class FactorySnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: int
    tick: int
    running: bool
    speed_multiplier: float
    lines: list[LineState]
    machines: list[Machine]
    junctions: list[Junction]
    conveyors: list[ConveyorBelt]
    batches: list[Batch]
    inventory: InventoryState
    qc: QCState
    metrics: FactoryMetrics
    alarms: list[Alarm]
