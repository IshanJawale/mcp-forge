"""FakeEnvManager: in-memory Env Manager with no Docker and no network.

Implements the `EnvManager` protocol from `agentos.env.manager` so the Control API (S11) and the
dashboard (S12) can be built and tested before the real Docker manager exists. Canned values only;
ids are deterministic (`fake0001`, `fake0002`, …), nothing reads the clock or randomness.

Owner: Ishan (TEAM.md). PLAN.md §17.2. Status: built.
"""

from __future__ import annotations

from typing import Literal

import httpx

from agentos.env.manager import (
    MARKABLE,
    AgentRequest,
    AppRequest,
    ContainerRole,
    ContainerStatus,
    EnvError,
    EnvState,
    EnvStatus,
)
from agentos.env.simenv import SimEnv

_FAILABLE_STEPS = ("launch_app", "launch_agent")


class FakeEnvManager:
    """In-memory `EnvManager`. `fail_on` makes one step fail with state ERROR instead of raising."""

    def __init__(self, *, fail_on: str | None = None) -> None:
        if fail_on is not None and fail_on not in _FAILABLE_STEPS:
            raise ValueError(f"fail_on must be one of {_FAILABLE_STEPS} or None, got {fail_on!r}")
        self._fail_on = fail_on
        self._counter = 0
        self._order: list[str] = []
        self._envs: dict[str, EnvStatus] = {}
        self._simenvs: dict[tuple[str, str], SimEnv] = {}

    # ---- helpers -------------------------------------------------------------------------------

    def _get(self, env_id: str) -> EnvStatus:
        if env_id not in self._envs:
            raise EnvError("unknown_env", f"no environment {env_id!r}")
        return self._envs[env_id]

    def _live(self, env_id: str) -> EnvStatus:
        """Return the env, refusing any call except status/list once it is torn down."""
        st = self._get(env_id)
        if st.state == "TORN_DOWN":
            raise EnvError("torn_down", f"{env_id} is torn down")
        return st

    def _fail(self, st: EnvStatus, step: str) -> EnvStatus:
        st.state = "ERROR"
        st.error = f"{step}: simulated failure"
        return st.model_copy(deep=True)

    # ---- EnvManager ----------------------------------------------------------------------------

    async def launch_app(self, request: AppRequest) -> EnvStatus:
        self._counter += 1
        env_id = f"fake{self._counter:04d}"
        app = request.model_copy(deep=True)
        st = EnvStatus(env_id=env_id, state="CREATED", app=app)
        self._envs[env_id] = st
        self._order.append(env_id)
        if self._fail_on == "launch_app":
            return self._fail(st, "launch_app")
        st.state = "APP_READY"
        st.clean_start = True
        st.networks = [f"agentos_sim_{env_id}", f"agentos_ctrl_{env_id}"]
        st.containers = [
            ContainerStatus(name=f"agentos-{env_id}-simapp-live", role="simapp-live", running=True, healthy=True),
            ContainerStatus(name=f"agentos-{env_id}-simapp-staging", role="simapp-staging", running=True, healthy=True),
        ]
        st.row_counts = {"customers": 520, "orders": 2400}
        return st.model_copy(deep=True)

    async def launch_agent(self, env_id: str, request: AgentRequest) -> EnvStatus:
        st = self._live(env_id)
        if st.state != "APP_READY":
            raise EnvError("bad_state", f"cannot launch agent in state {st.state}")
        if self._fail_on == "launch_agent":
            return self._fail(st, "launch_agent")
        st.agent = request.model_copy(deep=True)
        st.containers.append(
            ContainerStatus(name=f"agentos-{env_id}-harness", role="harness", running=True, healthy=None)
        )
        st.state = "AGENT_READY"
        return st.model_copy(deep=True)

    async def status(self, env_id: str) -> EnvStatus:
        return self._get(env_id).model_copy(deep=True)

    async def logs(self, env_id: str, container: ContainerRole, tail: int = 200) -> list[str]:
        st = self._live(env_id)
        if not any(c.role == container for c in st.containers):
            raise EnvError("no_container", f"{env_id} has no {container} container")
        if container in ("simapp-live", "simapp-staging"):
            label = "live" if container == "simapp-live" else "staging"
            lines = [
                f"ShopSim {st.app.version} ({label}, seed {st.app.seed}): API :8000, admin :9000",
                "GET /health 200",
            ]
        elif container == "harness":
            agent = st.agent
            model = agent.model if agent is not None else "none"
            config = agent.config if agent is not None else "none"
            lines = ["harness ready", f"model {model} config {config}"]
        else:
            lines = [f"{container} ready"]
        return lines[-tail:] if tail > 0 else []

    async def set_version(self, env_id: str, version: Literal["v1", "v2"]) -> EnvStatus:
        st = self._live(env_id)
        if version not in ("v1", "v2"):
            raise EnvError("bad_version", f"unknown app version {version!r}")
        st.app.version = version
        return st.model_copy(deep=True)

    def simenv(self, env_id: str, role: Literal["live", "staging"]) -> SimEnv:
        """A control-plane SimEnv over an in-process FactorySim (FactorySim environments only)."""
        st = self._live(env_id)
        if st.app.app != "factorysim":
            raise EnvError("not_ready", f"no {role} SimEnv (the fake manager simulates FactorySim only)")
        if (env_id, role) not in self._simenvs:
            from factorysim.admin import create_admin_app
            from factorysim.config import FactoryConfig
            from factorysim.server import create_app
            from factorysim.state import FactoryState

            state = FactoryState(FactoryConfig(seed=st.app.seed, role=role, scenario=st.app.scenario))
            self._simenvs[(env_id, role)] = SimEnv(
                "http://app", "http://admin", "fake-token",
                public_transport=httpx.ASGITransport(create_app(state)),
                admin_transport=httpx.ASGITransport(create_admin_app(state, "fake-token")))
        return self._simenvs[(env_id, role)]

    def mark(self, env_id: str, state: EnvState) -> EnvStatus:
        st = self._live(env_id)
        if state not in MARKABLE.get(st.state, ()):
            raise EnvError("bad_transition", f"{st.state} → {state} is not allowed")
        st.state = state
        return st.model_copy(deep=True)

    async def teardown(self, env_id: str) -> list[str]:
        st = self._get(env_id)
        if st.state == "TORN_DOWN":
            return []
        st.state = "TORN_DOWN"
        st.containers = []
        st.networks = []
        return []

    async def list(self) -> list[EnvStatus]:
        return [self._envs[i].model_copy(deep=True) for i in self._order]
