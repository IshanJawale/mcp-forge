"""FactorySim server configuration (mirrors simapp.config: seed, version, role)."""

from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from factorysim.models import FailureMode

APP_ID = "factorysim"
# A fake task credential, like ShopSim's: it only gates the simulated plant API.
API_KEY = os.environ.get("FACTORYSIM_API_KEY", "sk_test_factorysim_7d41c2e9")
DEFAULT_ADMIN_TOKEN = "admin-dev-token"  # noqa: S105  (dev default as in ShopSim; override with SIMAPP_ADMIN_TOKEN)

Role = Literal["live", "staging"]
Version = Literal["v1", "v2"]


class FaultStep(BaseModel):
    """Scenario step: trip a machine once the plant has reached `at_tick` (ticks after warm-up)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["fault"] = "fault"
    machine_id: str
    mode: FailureMode = "overheat"
    at_tick: int = Field(default=0, ge=0, le=10_000)


class TickStep(BaseModel):
    """Scenario step: let the plant run for `steps` ticks (so a fault visibly develops)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["tick"] = "tick"
    steps: int = Field(ge=1, le=1_000)


def normalise_scenario(raw: list[Any] | None) -> list[dict[str, Any]]:
    """Validate scenario steps and return them as canonical dicts."""
    out: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict) or item.get("action") not in ("fault", "tick"):
            raise ValueError(f"scenario step must be an object with action 'fault' or 'tick': {item!r}")
        model = FaultStep if item["action"] == "fault" else TickStep
        out.append(model.model_validate(item).model_dump())
    return out


class FactoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_id: str = APP_ID
    seed: int = 42
    version: Version = "v1"
    role: Role = "live"
    ticks_per_write: int = Field(default=1, ge=0, le=20)
    scenario: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("scenario")
    @classmethod
    def _check_scenario(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return normalise_scenario(value)
