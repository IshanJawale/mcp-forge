"""Run limits and builder settings read from `config/harness.yaml` (PLAN §14.2). Owner: Ishan.

The file is part of the run configuration (CLAUDE.md, Reproducibility): the harness image copies
`config/`, so host and container runs read the same values. A missing file or key falls back to the
defaults below.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

HARNESS_CONFIG = Path(__file__).resolve().parents[1] / "config" / "harness.yaml"


class SandboxLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    call_timeout_s: float = Field(default=60.0, gt=0)
    suite_timeout_s: float = Field(default=300.0, gt=0)


class BuilderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code_repeat_penalty: float | None = Field(default=1.1, ge=1.0, le=1.5)


def _section(path: Path, name: str) -> dict:
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return raw.get(name) or {}


@cache
def builder_config(path: Path = HARNESS_CONFIG) -> BuilderConfig:
    return BuilderConfig.model_validate(_section(path, "builder"))


@cache
def sandbox_limits(path: Path = HARNESS_CONFIG) -> SandboxLimits:
    return SandboxLimits.model_validate(_section(path, "sandbox"))
