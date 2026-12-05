"""Run limits read from `config/harness.yaml` (PLAN §14.2). Owner: Ishan.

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


@cache
def sandbox_limits(path: Path = HARNESS_CONFIG) -> SandboxLimits:
    if not path.exists():
        return SandboxLimits()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return SandboxLimits.model_validate(raw.get("sandbox") or {})
