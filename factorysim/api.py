"""Request bodies of the FactorySim public API (served by factorysim.server)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from factorysim.models import FailureMode, LineId


class FailMachineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: FailureMode = "overheat"
    temp_c: float | None = None


class JunctionRouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_a_share: float | None = Field(default=None, ge=0.0, le=1.0)
    divert_a_to_b: bool | None = None
    divert_b_to_a: bool | None = None
    return_a_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    return_b_ratio: float | None = Field(default=None, ge=0.0, le=1.0)


class BatchRerouteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_machine_id: str
    return_to_line: LineId | None = None


class LineThrottleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feed_rate: float = Field(ge=0.1, le=2.0)
