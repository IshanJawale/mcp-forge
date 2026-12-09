"""Experiment grid contract (PLAN §18, TEAM.md I13): configs, grids, trials, results, executors.

A grid expands to trials (config × objective × trial index). Each trial runs in a fresh environment
through an `Executor`; results are one JSON file per trial, so a batch can stop and resume overnight.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config" / "experiments"
Size = Literal["small", "medium", "large"]


class HarnessConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    model: str  # key of config/models.yaml
    size: Size
    harness: Literal["naive", "full"]
    subagents: bool
    controller: Literal["none", "rules", "llm"]


class GridSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    configs: list[str] = Field(min_length=1)
    objectives: list[str] = Field(min_length=1)
    trials: int = Field(default=3, ge=1)
    seed: int = 42
    app_version: Literal["v1", "v2"] = "v1"
    budgets: dict[str, int] = Field(default_factory=dict)
    parallel_small: int = Field(default=2, ge=1)  # 0.8B trials run concurrently; large ones always one at a time


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    grid: str
    config: str
    objective: str
    index: int  # 0-based trial number
    seed: int  # app seed for this trial (fixed: the grid seed; trial-to-trial variation comes from the agent)
    app_version: Literal["v1", "v2"]
    budgets: dict[str, int] = Field(default_factory=dict)

    @property
    def trial_id(self) -> str:
        return f"{self.config}__{self.objective}__t{self.index}"

    @property
    def run_seed(self) -> int:
        """Deterministic per-trial seed for anything stochastic in the agent side (stable across reruns)."""
        return int(hashlib.sha256(f"{self.grid}/{self.trial_id}".encode()).hexdigest()[:8], 16)


TrialStatus = Literal["PASS", "FAIL", "ERROR"]  # verifier success / verifier failure / infrastructure error


class TrialResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trial: Trial
    status: TrialStatus
    run_status: str | None = None  # the harness's outcome: submitted, budget_exhausted, ...
    answer: object = None
    verifier: dict | None = None  # VerifierResult.model_dump()
    partial_score: float | None = None
    duration_s: float = 0.0
    events_path: str | None = None
    error: str | None = None  # ERROR: the failing step and a short reason


class Executor(Protocol):
    async def execute(self, trial: Trial, config: HarnessConfig) -> TrialResult: ...


def load_configs(path: Path = CONFIG_DIR / "configs.yaml") -> dict[str, HarnessConfig]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["configs"]
    return {name: HarnessConfig(name=name, **values) for name, values in raw.items()}


def load_grid(name: str, directory: Path = CONFIG_DIR) -> GridSpec:
    return GridSpec.model_validate(yaml.safe_load((directory / f"{name}.yaml").read_text(encoding="utf-8")))


def expand(grid: GridSpec) -> list[Trial]:
    """All trials of a grid in a stable order: config, objective, trial index."""
    return [Trial(grid=grid.name, config=c, objective=o, index=i, seed=grid.seed, app_version=grid.app_version,
                  budgets=dict(grid.budgets))
            for c in grid.configs for o in grid.objectives for i in range(grid.trials)]
