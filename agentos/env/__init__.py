"""SimEnv: reset, snapshot, set_version, probe_get (GET only), clean-start check, verify. Wraps the SimApp admin API; never exposed to the agent.

Owner: Ishan (TEAM.md). PLAN.md §6, §14.1. Status: SimEnv done; Env Manager contract + fake + Docker app environment done (§17.2); harness container planned.
"""

from agentos.env.docker_manager import DockerEnvManager
from agentos.env.fake_manager import FakeEnvManager
from agentos.env.manager import (
    AgentRequest,
    AppRequest,
    ContainerStatus,
    EnvError,
    EnvManager,
    EnvState,
    EnvStatus,
)
from agentos.env.simenv import (
    AppStats,
    CleanStart,
    ProbeResult,
    ResetResult,
    SimEnv,
    SimEnvError,
    Snapshot,
    Verifier,
    expected_snapshot_hash,
    snapshot_hash,
)
from agentos.env.staging import StagingHooks, table_changes

__all__ = ["AgentRequest", "AppRequest", "AppStats", "CleanStart", "ContainerStatus", "DockerEnvManager", "EnvError",
           "EnvManager", "EnvState", "EnvStatus", "FakeEnvManager", "ProbeResult", "ResetResult", "SimEnv", "SimEnvError", "Snapshot", "StagingHooks",
           "Verifier", "expected_snapshot_hash", "snapshot_hash", "table_changes"]
