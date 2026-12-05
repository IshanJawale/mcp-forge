"""Docker Env Manager: one isolated environment per session (PLAN §14.1, §17.2; TEAM.md I14).

Launch App starts a live and a staging ShopSim container on a per-session control network (admin
:9000, reached only through the `*-admin` aliases) and joins them to a per-session internal sim
network (public :8000 only). It waits for both healthchecks, verifies both are clean starts, and
records APP_READY. Everything is labelled `agentos.session=<id>`; teardown removes it all and
reports any leftovers (leak check). Admin ports are published on 127.0.0.1 only, for the control
plane. The harness container comes with I14 part 2.

Owner: Ishan (TEAM.md). Status: app environment built; harness container in I14 part 2.
"""

from __future__ import annotations

import asyncio
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, get_args
from uuid import uuid4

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
from agentos.env.simenv import SimEnv, SimEnvError
from agentos.env.staging import StagingHooks
from agentos.sandbox.broker import LABEL, BrokerConfig, DockerRunner, SandboxBroker, docker_cli

_ID = re.compile(r"^[a-z0-9]{4,32}$")
_ROLES: tuple[Literal["live", "staging"], ...] = ("live", "staging")
_CONTAINER_ROLES = frozenset(get_args(ContainerRole))
_STDERR_LIMIT = 300


class _StepError(Exception):
    """A docker command failed during launch: the step name and a short stderr excerpt."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"{step}: {message}")
        self.step = step
        self.message = message


@dataclass
class _Env:
    env_id: str
    app: AppRequest
    token: str  # admin token: memory only, never written to disk
    state: EnvState = "CREATED"
    agent: AgentRequest | None = None
    networks: list[str] = field(default_factory=list)
    simenvs: dict[str, SimEnv] = field(default_factory=dict)
    clean_start: bool | None = None
    row_counts: dict[str, int] = field(default_factory=dict)
    error: str | None = None


def _labels(env_id: str) -> list[str]:
    return ["--label", f"{LABEL}={env_id}"]


def _sim_net(env_id: str) -> str:
    return f"agentos_sim_{env_id}"


def _ctrl_net(env_id: str) -> str:
    return f"agentos_ctrl_{env_id}"


def _app_name(env_id: str, role: str) -> str:
    return f"agentos-{env_id}-simapp-{role}"


def _lines(*chunks: str) -> list[str]:
    return [line for chunk in chunks for line in chunk.splitlines() if line.strip()]


class DockerEnvManager:
    """Implements `EnvManager` with the Docker CLI. Per-env state lives in memory."""

    def __init__(
        self,
        *,
        docker: DockerRunner = docker_cli,
        simapp_image: str = "agentos/simapp:dev",
        sandbox_image: str = "agentos/sandbox:dev",
        ready_timeout_s: float = 60.0,
        id_factory: Callable[[], str] | None = None,
        simenv_factory: Callable[[str, str, str], SimEnv] | None = None,
    ) -> None:
        self._docker = docker
        self._simapp_image = simapp_image
        self._sandbox_image = sandbox_image
        self._ready_timeout_s = ready_timeout_s
        self._id_factory = id_factory or (lambda: "e" + uuid4().hex[:10])
        self._simenv_factory = simenv_factory or (lambda public, admin, token: SimEnv(public, admin, token))
        self._envs: dict[str, _Env] = {}

    # ------------------------------------------------------------------ helpers
    async def _step(self, step: str, args: list[str], timeout: float = 120.0) -> str:
        code, out, err = await self._docker(args, timeout)
        if code != 0:
            raise _StepError(step, (err or out).strip()[:_STDERR_LIMIT])
        return out

    def _get(self, env_id: str) -> _Env:
        rec = self._envs.get(env_id)
        if rec is None:
            raise EnvError("unknown_env", f"no environment {env_id!r}")
        return rec

    async def _containers(self, env_id: str) -> list[ContainerStatus]:
        fmt = '{{.Names}}|{{.Label "agentos.role"}}|{{.State}}|{{.Status}}'
        code, out, _ = await self._docker(["ps", "-a", "--filter", f"label={LABEL}={env_id}", "--format", fmt], 30.0)
        if code != 0:
            return []
        rows: list[ContainerStatus] = []
        for line in out.splitlines():
            parts = line.split("|", 3)
            if len(parts) != 4 or parts[1] not in _CONTAINER_ROLES:
                continue
            name, role, state, status = parts
            healthy = True if "(healthy)" in status else False if "(unhealthy)" in status else None
            rows.append(ContainerStatus(name=name, role=role, running=state == "running", healthy=healthy))  # type: ignore[arg-type]
        return rows

    def _status(self, rec: _Env, containers: list[ContainerStatus]) -> EnvStatus:
        return EnvStatus(env_id=rec.env_id, state=rec.state, app=rec.app, agent=rec.agent, containers=containers,
                         networks=list(rec.networks), clean_start=rec.clean_start, row_counts=dict(rec.row_counts),
                         error=rec.error)

    async def _log_tail(self, name: str, tail: int = 5) -> str:
        _, out, err = await self._docker(["logs", "--tail", str(tail), name], 30.0)
        return " | ".join(_lines(out, err)[-tail:])

    async def _wait_healthy(self, rec: _Env) -> str | None:
        """Poll both app containers until healthy. Returns a problem description, or None when both are healthy."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._ready_timeout_s
        pending = {role: _app_name(rec.env_id, role) for role in _ROLES}
        while pending:
            for role, name in list(pending.items()):
                code, out, _ = await self._docker(
                    ["inspect", "-f", "{{.State.Running}}|{{.State.Health.Status}}", name], 10.0)
                running, _, health = out.strip().partition("|")
                if code == 0 and health == "healthy":
                    del pending[role]
                elif code != 0 or health == "unhealthy" or running != "true":
                    return f"{name} not healthy: {await self._log_tail(name)}"
            if not pending:
                return None
            if loop.time() >= deadline:
                name = next(iter(pending.values()))
                return f"{name} not healthy: {await self._log_tail(name)}"
            await asyncio.sleep(0.5)
        return None

    async def _host_port(self, env_id: str, role: str, port: int) -> str:
        step = f"port {role} {port}"
        out = await self._step(step, ["port", _app_name(env_id, role), str(port)], 30.0)
        first = out.strip().splitlines()[0] if out.strip() else ""
        published = first.rsplit(":", 1)[-1]
        if not published.isdigit():
            raise _StepError(step, f"no published port in {first!r}")
        return published

    async def _start_app(self, rec: _Env, role: Literal["live", "staging"]) -> None:
        name = _app_name(rec.env_id, role)
        await self._step(f"start {role}", [
            "run", "-d", "--name", name, *_labels(rec.env_id), "--label", f"agentos.role=simapp-{role}",
            "--network", _ctrl_net(rec.env_id), "--network-alias", f"simapp-{role}-admin",
            "-p", "127.0.0.1::8000", "-p", "127.0.0.1::9000",
            "-e", f"SIMAPP_ADMIN_TOKEN={rec.token}",
            self._simapp_image, "serve", "--host", "0.0.0.0", "--admin-host", f"simapp-{role}-admin",
            "--role", role, "--seed", str(rec.app.seed), "--version", rec.app.version,
        ])
        await self._step(f"connect {role}", ["network", "connect", "--alias", f"simapp-{role}",
                                             _sim_net(rec.env_id), name])

    async def _close_simenvs(self, rec: _Env) -> None:
        for sim in list(rec.simenvs.values()):
            await sim.aclose()
        rec.simenvs.clear()

    async def _remove_all(self, env_id: str) -> list[str]:
        """Remove every container, network and volume labelled with the env; return what is still left."""
        flt = ["--filter", f"label={LABEL}={env_id}"]
        _, out, _ = await self._docker(["ps", "-aq", *flt], 60.0)
        if containers := out.split():
            await self._docker(["rm", "-f", *containers], 120.0)
        _, out, _ = await self._docker(["network", "ls", "-q", *flt], 60.0)
        if networks := out.split():
            await self._docker(["network", "rm", *networks], 60.0)
        _, out, _ = await self._docker(["volume", "ls", "-q", *flt], 60.0)
        if volumes := out.split():
            await self._docker(["volume", "rm", "-f", *volumes], 60.0)
        leftovers: list[str] = []
        _, out, _ = await self._docker(["ps", "-a", *flt, "--format", "{{.Names}}"], 60.0)
        leftovers += out.split()
        _, out, _ = await self._docker(["network", "ls", *flt, "--format", "{{.Name}}"], 60.0)
        leftovers += out.split()
        _, out, _ = await self._docker(["volume", "ls", *flt, "--format", "{{.Name}}"], 60.0)
        leftovers += out.split()
        return leftovers

    async def _fail(self, rec: _Env, error: str) -> EnvStatus:
        await self._close_simenvs(rec)
        leftovers = await self._remove_all(rec.env_id)
        rec.networks = []
        rec.state = "ERROR"
        rec.error = error + (f" (leftovers: {', '.join(leftovers)})" if leftovers else "")
        return self._status(rec, await self._containers(rec.env_id))

    # ------------------------------------------------------------------ EnvManager
    async def launch_app(self, request: AppRequest) -> EnvStatus:
        env_id = self._id_factory()
        if not _ID.match(env_id):
            raise ValueError(f"environment id {env_id!r} must match {_ID.pattern}")
        rec = _Env(env_id=env_id, app=request.model_copy(), token=secrets.token_hex(16))
        self._envs[env_id] = rec
        sim, ctrl = _sim_net(env_id), _ctrl_net(env_id)
        try:
            await self._step("create sim network", ["network", "create", "--internal", *_labels(env_id), sim], 60.0)
            await self._step("create ctrl network", ["network", "create", *_labels(env_id), ctrl], 60.0)
            for role in _ROLES:  # control network first: the admin server binds its alias at start-up
                await self._start_app(rec, role)
            problem = await self._wait_healthy(rec)
            if problem is not None:
                return await self._fail(rec, f"launch_app: {problem}")
            for role in _ROLES:
                public = await self._host_port(env_id, role, 8000)
                admin = await self._host_port(env_id, role, 9000)
                rec.simenvs[role] = self._simenv_factory(f"http://127.0.0.1:{public}",
                                                         f"http://127.0.0.1:{admin}", rec.token)
            reports = {role: await rec.simenvs[role].clean_start() for role in _ROLES}
            problems = [f"{role}: {p}" for role, report in reports.items() for p in report.problems]
            if not all(report.ok for report in reports.values()):
                return await self._fail(rec, "launch_app: clean start failed: " + "; ".join(problems))
            rec.clean_start = True
            live_snapshot = await rec.simenvs["live"].snapshot()
            rec.row_counts = {table: len(rows) for table, rows in live_snapshot.items()}
            rec.networks = [sim, ctrl]
            rec.state = "APP_READY"
            return self._status(rec, await self._containers(env_id))
        except _StepError as e:
            return await self._fail(rec, f"launch_app ({e.step}): {e.message}")
        except SimEnvError as e:
            return await self._fail(rec, f"launch_app (clean start): {e.code}: {e.message}")

    async def launch_agent(self, env_id: str, request: AgentRequest) -> EnvStatus:
        self._get(env_id)
        raise EnvError("not_available", "the harness container comes with I14 part 2")

    async def status(self, env_id: str) -> EnvStatus:
        rec = self._get(env_id)
        return self._status(rec, await self._containers(env_id))

    async def logs(self, env_id: str, container: ContainerRole, tail: int = 200) -> list[str]:
        self._get(env_id)
        if container in ("simapp-live", "simapp-staging"):
            name = f"agentos-{env_id}-{container}"
        elif container == "harness":
            name = f"agentos-{env_id}-harness"
        else:
            raise EnvError("bad_role", f"no {container} container in this environment")
        code, out, err = await self._docker(["logs", "--tail", str(tail), name], 60.0)
        if code != 0:
            raise EnvError("no_container", (err or out).strip()[:_STDERR_LIMIT])
        return _lines(out, err)

    async def set_version(self, env_id: str, version: Literal["v1", "v2"]) -> EnvStatus:
        rec = self._get(env_id)
        live = rec.simenvs.get("live")
        if live is None:
            raise EnvError("not_ready", "the app is not launched")
        try:
            await live.set_version(version)
        except SimEnvError as e:
            raise EnvError(e.code, e.message) from e
        rec.app = rec.app.model_copy(update={"version": version})
        return await self.status(env_id)

    def mark(self, env_id: str, state: EnvState) -> EnvStatus:
        """Control API transitions (RUNNING … VERIFIED). Synchronous, so the result has no container list."""
        rec = self._get(env_id)
        if state not in MARKABLE.get(rec.state, ()):
            raise EnvError("bad_transition", f"{rec.state} -> {state} is not allowed")
        rec.state = state
        return self._status(rec, [])

    async def teardown(self, env_id: str) -> list[str]:
        rec = self._get(env_id)
        await self._close_simenvs(rec)
        leftovers = await self._remove_all(env_id)
        rec.networks = []
        rec.state = "TORN_DOWN"
        return leftovers

    async def list(self) -> list[EnvStatus]:
        return [await self.status(env_id) for env_id in list(self._envs)]

    # ------------------------------------------------------------------ extras (not in the protocol)
    def simenv(self, env_id: str, role: Literal["live", "staging"]) -> SimEnv:
        """The control-plane SimEnv of one app, for the verifier and tests. Never given to the agent."""
        rec = self._get(env_id)
        sim = rec.simenvs.get(role)
        if sim is None:
            raise EnvError("not_ready", f"no {role} SimEnv (the app is not launched)")
        return sim

    def broker(self, env_id: str, role: Literal["live", "staging"] = "staging", *,
               expose_on_host: bool = False) -> SandboxBroker:
        """A Sandbox Broker on this session's sim network. Staging resets go through StagingHooks."""
        self._get(env_id)
        config = BrokerConfig(role=role, network=_sim_net(env_id), app_base_url=f"http://simapp-{role}:8000",
                              image=self._sandbox_image, expose_on_host=expose_on_host)
        if role == "live":
            return SandboxBroker(config, docker=self._docker)
        hooks = StagingHooks(self.simenv(env_id, "staging"))
        return SandboxBroker(config, docker=self._docker, reset_staging=hooks.reset, staging_changes=hooks.changes)
