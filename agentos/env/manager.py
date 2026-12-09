"""Env Manager contract: one isolated environment per session (PLAN §14.1, §17.2; TEAM.md I14).

The Env Manager is the only component that talks to Docker (apps, harnesses, tool sandboxes). The
Control API (S11) and the experiment runner (I13) drive it through this protocol; `FakeEnvManager`
implements it without Docker so the API and the launch screen can be built first.

Lifecycle of an environment (PLAN §17.2):
    CREATED → APP_READY → AGENT_READY → RUNNING → SUBMITTED → VERIFIED → TORN_DOWN, or ERROR
The Env Manager moves it through CREATED → APP_READY → AGENT_READY and TORN_DOWN / ERROR; the
session states in between (RUNNING … VERIFIED) are set by the Control API through `mark`.

Per environment `<id>` (Docker implementation):
    networks   agentos_sim_<id> (internal: the agent's only view of the app, public :8000 only)
               agentos_ctrl_<id> (control plane: admin :9000 via the *-admin aliases)
               agentos_agent_<id> (internal: harness ↔ broker API and the shared LLM servers)
    containers agentos-<id>-simapp-live, agentos-<id>-simapp-staging, agentos-<id>-broker (control
               plane, holds the Docker socket), agentos-<id>-harness (no Docker), tool sandboxes
Everything carries the label `agentos.session=<id>`; teardown removes all of it (leak check).
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

EnvState = Literal["CREATED", "APP_READY", "AGENT_READY", "RUNNING", "SUBMITTED", "VERIFIED", "TORN_DOWN", "ERROR"]
ContainerRole = Literal["simapp-live", "simapp-staging", "harness", "broker", "sandbox", "relay"]
APP_VERSIONS = ("v1", "v2")


class AppRequest(BaseModel):
    """Launch App (POST /environments)."""

    app: str = "shopsim"
    seed: int = 42
    version: Literal["v1", "v2"] = "v1"
    # FactorySim: faults/ticks replayed at launch and on every reset (the objective's public `scenario`)
    scenario: list[dict[str, Any]] = Field(default_factory=list)


class AgentRequest(BaseModel):
    """Launch Agent (POST /environments/{id}/agent)."""

    model: str = "builder-small"  # a key of config/models.yaml
    config: str = "FSD-S"  # N-S … FSD-L (PLAN §18.1)
    # Where completions come from. "local": the llama.cpp servers (default, the project rule). "baseten": opt-in
    # cloud models through the key-holding gateway container (agentos/llm/gateway.py); the harness never sees the key.
    provider: Literal["local", "baseten"] = "local"
    # DEMO ONLY: the harness follows the app's scripted demo directions (agentos/harness/playbook.py).
    # None = the Control API's default (experiments.control --playbook); experiment runs leave it off.
    playbook: bool | None = None
    budgets: dict[str, int] = Field(default_factory=dict)  # e.g. {"steps": 60, "tokens": 200000}


class ContainerStatus(BaseModel):
    name: str
    role: ContainerRole
    running: bool
    healthy: bool | None = None  # None: the container has no healthcheck


class EnvStatus(BaseModel):
    env_id: str
    state: EnvState
    app: AppRequest
    agent: AgentRequest | None = None
    containers: list[ContainerStatus] = []
    networks: list[str] = []
    clean_start: bool | None = None  # SimEnv.clean_start() on live and staging, before the agent launches
    row_counts: dict[str, int] = {}
    error: str | None = None  # set in ERROR: the failing step and a short reason


class EnvError(Exception):
    """A rule or Docker failure, short and safe to show in the launch panel."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@runtime_checkable
class EnvManager(Protocol):
    async def launch_app(self, request: AppRequest) -> EnvStatus: ...  # → APP_READY (or ERROR)

    async def launch_agent(self, env_id: str, request: AgentRequest) -> EnvStatus: ...  # → AGENT_READY

    async def status(self, env_id: str) -> EnvStatus: ...

    async def logs(self, env_id: str, container: ContainerRole, tail: int = 200) -> list[str]: ...

    async def set_version(self, env_id: str, version: Literal["v1", "v2"]) -> EnvStatus: ...  # live app only

    def mark(self, env_id: str, state: EnvState) -> EnvStatus: ...  # Control API: RUNNING … VERIFIED

    async def teardown(self, env_id: str) -> list[str]: ...  # → TORN_DOWN; returns leftovers (must be empty)

    async def list(self) -> list[EnvStatus]: ...


# Allowed `mark` transitions (the Env Manager's own steps are not markable).
MARKABLE: dict[EnvState, tuple[EnvState, ...]] = {
    "AGENT_READY": ("RUNNING",),
    "RUNNING": ("SUBMITTED", "ERROR"),
    "SUBMITTED": ("VERIFIED", "ERROR"),
}
