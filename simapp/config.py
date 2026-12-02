"""Runtime configuration for a SimApp instance.

Everything that changes the app's behaviour lives here so a run is fully described by
(config, seed). The admin API can change it at runtime (reset, version switch).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

# The simulated "now": 1 April 2026, 10:00 IST. Data is generated relative to this
# instant and the simulated clock advances one second per API request from here.
SIM_START_UTC = datetime(2026, 4, 1, 4, 30, 0, tzinfo=UTC)


class TrapConfig(BaseModel):
    """Runtime traps. Documentation traps (drift) are static and listed in hidden/."""

    auth_expiry: bool = True  # access tokens die after `token_ttl_requests` requests
    rate_limit: bool = True  # write requests are rate limited (429 + Retry-After)
    flaky_commit: bool = True  # every Nth refund/transfer returns 503 *after* committing


class SimAppConfig(BaseModel):
    app_id: Literal["shopsim"] = "shopsim"
    seed: int = 42
    version: Literal["v1", "v2"] = "v1"
    role: Literal["live", "staging"] = "live"

    api_key: str = "sk_test_shopsim_5f2c9a71"
    client_id: str = "shopsim-sandbox"

    page_size_default: int = 20
    page_size_max: int = 50

    token_ttl_requests: int = 50
    rate_limit_writes: int = 5
    rate_limit_window_s: float = 2.0
    flaky_commit_every: int = 7

    traps: TrapConfig = Field(default_factory=TrapConfig)
