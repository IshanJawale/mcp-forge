"""Docker Env Manager: one isolated environment per session (PLAN §14.1, §17.2; TEAM.md I14).

Launch App starts a live and a staging ShopSim container on a per-session control network (admin
:9000, reached only through the `*-admin` aliases) and joins them to a per-session internal sim
network (public :8000 only). It waits for both healthchecks, verifies both are clean starts, and
records APP_READY. Everything is labelled `agentos.session=<id>`; teardown removes it all and
reports any leftovers (leak check). Admin ports are published on 127.0.0.1 only, for the control
plane.

Launch Agent adds an internal `agentos_agent_<id>` network with the shared LLM servers (aliases
`llm-builder`, `llm-decider`), a per-session **broker** container (control plane: the only one with
the Docker socket; on ctrl for staging resets and on agent for its narrow HTTP API) and the
**harness** container (read-only, no capabilities, no Docker, uid 10001) on agent + sim. The harness
can reach the app's public API, the broker API and the LLM servers, nothing else: both of its
networks are internal, so neither the internet nor the host (whose localhost holds the admin ports)
is reachable.

Owner: Ishan (TEAM.md). Status: built (app + agent environments).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, get_args
from uuid import UUID, uuid4

from pydantic import BaseModel, ValidationError

from agentos.apps import app_profile, load_objectives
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
from agentos.events import Event
from agentos.llm import gateway
from agentos.llm.dotenv import baseten_key
from agentos.sandbox.broker import LABEL, BrokerConfig, DockerRunner, SandboxBroker, docker_cli

_ID = re.compile(r"^[a-z0-9]{4,32}$")
_ROLES: tuple[Literal["live", "staging"], ...] = ("live", "staging")
_CONTAINER_ROLES = frozenset(get_args(ContainerRole))
_STDERR_LIMIT = 300
BROKER_PORT = 8090
DEFAULT_LLMS = {"llm-builder": "aip2-project-llm-builder-1", "llm-decider": "aip2-project-llm-decider-1"}


class RunResult(BaseModel):
    """One objective run inside the harness container."""

    env_id: str
    objective: str
    exit_code: int
    status: str | None = None  # the harness's outcome: submitted, budget_exhausted, ...
    answer: object = None
    events_path: str | None = None  # copied to the host results dir
    registry_path: str | None = None
    error: str | None = None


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
    llms: list[str] = field(default_factory=list)  # LLM aliases connected to the agent network


def _labels(env_id: str) -> list[str]:
    return ["--label", f"{LABEL}={env_id}"]


def _sim_net(env_id: str) -> str:
    return f"agentos_sim_{env_id}"


def _ctrl_net(env_id: str) -> str:
    return f"agentos_ctrl_{env_id}"


def _agent_net(env_id: str) -> str:
    return f"agentos_agent_{env_id}"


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
        harness_image: str = "agentos/harness:dev",
        broker_image: str = "agentos/broker:dev",
        llm_containers: dict[str, str] | None = None,  # network alias -> running container name
        docker_socket: str = "/var/run/docker.sock",
        results_dir: Path = Path("data/runs"),
        app_images: dict[str, str] | None = None,  # app -> server image; default agentos.apps (ShopSim: simapp_image)
        environ: Mapping[str, str] | None = None,  # where BASETEN_* settings are read (default: os.environ)
    ) -> None:
        self._docker = docker
        self._simapp_image = simapp_image
        self._app_images = {"shopsim": simapp_image, **(app_images or {})}
        self._sandbox_image = sandbox_image
        self._ready_timeout_s = ready_timeout_s
        self._id_factory = id_factory or (lambda: "e" + uuid4().hex[:10])
        self._simenv_factory = simenv_factory or (lambda public, admin, token: SimEnv(public, admin, token))
        self._envs: dict[str, _Env] = {}
        self._harness_image = harness_image
        self._broker_image = broker_image
        self._llms = DEFAULT_LLMS if llm_containers is None else llm_containers
        self._docker_socket = docker_socket
        self._results_dir = results_dir
        self._environ = os.environ if environ is None else environ
        self._gateway_file = str(Path(gateway.__file__).resolve())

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
            self._app_image(rec.app.app), "serve", "--host", "0.0.0.0", "--admin-host", f"simapp-{role}-admin",  # nosec B104  # binds inside the app container; host ports are 127.0.0.1 only
            "--role", role, "--seed", str(rec.app.seed), "--version", rec.app.version,
        ])
        await self._step(f"connect {role}", ["network", "connect", "--alias", f"simapp-{role}",
                                             _sim_net(rec.env_id), name])

    async def _close_simenvs(self, rec: _Env) -> None:
        for sim in list(rec.simenvs.values()):
            with contextlib.suppress(Exception):  # a client that can't close must never block container removal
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
            for net in networks:  # shared containers (the LLM servers) must leave before the network goes
                _, members, _ = await self._docker(
                    ["network", "inspect", "-f", "{{range .Containers}}{{.Name}} {{end}}", net], 30.0)
                for member in members.split():
                    await self._docker(["network", "disconnect", "-f", net, member], 30.0)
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
    def _app_image(self, app: str) -> str:
        return self._app_images.get(app) or app_profile(app).image

    async def launch_app(self, request: AppRequest) -> EnvStatus:
        app_profile(request.app)  # unknown apps fail before any container starts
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
                if request.scenario:  # both roles start from the same faulted plant
                    await rec.simenvs[role].set_scenario(request.scenario)
                    await rec.simenvs[role].reset()
            reports = {role: await rec.simenvs[role].clean_start() for role in _ROLES}
            problems = [f"{role}: {p}" for role, report in reports.items() for p in report.problems]
            if not all(report.ok for report in reports.values()):
                return await self._fail(rec, "launch_app: clean start failed: " + "; ".join(problems))
            rec.clean_start = True
            live_snapshot = await rec.simenvs["live"].snapshot()
            rec.row_counts = {table: len(rows) for table, rows in live_snapshot.items()  # tables: lists or {pk: row}
                              if isinstance(rows, list) or (isinstance(rows, dict) and rows
                                                            and all(isinstance(r, dict) for r in rows.values()))}
            rec.networks = [sim, ctrl]
            rec.state = "APP_READY"
            return self._status(rec, await self._containers(env_id))
        except _StepError as e:
            return await self._fail(rec, f"launch_app ({e.step}): {e.message}")
        except SimEnvError as e:
            return await self._fail(rec, f"launch_app (clean start): {e.code}: {e.message}")

    async def launch_agent(self, env_id: str, request: AgentRequest) -> EnvStatus:
        rec = self._get(env_id)
        if rec.state != "APP_READY":
            raise EnvError("bad_state", f"cannot launch the agent in state {rec.state}")
        if request.provider == "baseten" and baseten_key(self._environ) is None:  # before any container exists
            raise EnvError("no_cloud_key", "Baseten is not configured: set BASETEN_API_KEY in .env and restart the Control API")
        agent_net, labels = _agent_net(env_id), _labels(env_id)
        broker, harness = f"agentos-{env_id}-broker", f"agentos-{env_id}-harness"
        hardened = ["--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]  # nosec B108  # a tmpfs mount flag for a hardened container, not a host temp file
        try:
            await self._step("create agent network", ["network", "create", "--internal", *labels, agent_net], 60.0)
            rec.networks.append(agent_net)
            rec.llms = []
            if request.provider == "baseten":
                await self._start_gateway(rec, agent_net)
            else:
                for alias, container in self._llms.items():
                    code, out, _ = await self._docker(["inspect", "-f", "{{.State.Running}}", container], 10.0)
                    if code == 0 and out.strip() == "true":
                        await self._step(f"connect {alias}", ["network", "connect", "--alias", alias, agent_net, container])
                        rec.llms.append(alias)
            # Broker: control plane. It holds the Docker socket (root on the host), so it runs our code
            # only, takes tool bundles as data and starts them with the fixed sandbox profile (§14.2).
            await self._step("start broker", [
                "run", "-d", "--name", broker, *labels, "--label", "agentos.role=broker",
                "--network", _ctrl_net(env_id), *hardened, "--user", "0:0",
                "-v", f"{self._docker_socket}:/var/run/docker.sock",
                "-e", f"SIMAPP_ADMIN_TOKEN={rec.token}", "-e", "STAGING_ADMIN_URL=http://simapp-staging-admin:9000",
                "-e", f"APP_API_KEY={app_profile(rec.app.app).api_key}",  # the app's fake task credential
                self._broker_image, "python", "-m", "agentos.sandbox.service", "--session", env_id,
                "--network", _sim_net(env_id), "--port", str(BROKER_PORT), "--image", self._sandbox_image,
            ])
            await self._step("connect broker", ["network", "connect", "--alias", "broker", agent_net, broker])
            # Harness: the agent. No Docker, no capabilities, read-only, internal networks only.
            await self._step("start harness", [
                "run", "-d", "--name", harness, *labels, "--label", "agentos.role=harness",
                "--network", agent_net, "--network-alias", "harness", *hardened,
                "--tmpfs", "/work:uid=10001,gid=10001", "--user", "10001:10001",
                "--memory", "4g", "--cpus", "2", "--pids-limit", "256",
                "-e", f"AGENTOS_BROKER_URL=http://broker:{BROKER_PORT}", "-e", f"AGENTOS_SESSION={env_id}",
                self._harness_image,
            ])
            await self._step("connect harness", ["network", "connect", "--alias", "harness", _sim_net(env_id), harness])
            problem = await self._wait_listening(broker, BROKER_PORT)
            if problem is not None:
                return await self._fail(rec, f"launch_agent: {problem}")
        except _StepError as e:
            return await self._fail(rec, f"launch_agent ({e.step}): {e.message}")
        rec.agent = request.model_copy()
        rec.state = "AGENT_READY"
        return self._status(rec, await self._containers(env_id))

    async def _start_gateway(self, rec: _Env, agent_net: str) -> None:
        """Opt-in cloud LLM: a key-holding relay stands in for the llama.cpp servers on the agent network.

        It is the only container with internet access and the key; the harness still reaches just the aliases
        `llm-builder` / `llm-decider` on its internal network. The key is passed by name, so it is read from the
        Control API's environment by the docker CLI and never appears in a command line."""
        name = f"agentos-{rec.env_id}-gateway"
        settings = [x for var in ("BASETEN_MODEL", "BASETEN_MAX_CONCURRENCY", "BASETEN_MIN_INTERVAL_S", "BASETEN_MAX_TOKENS_FACTOR")
                    if self._environ.get(var) for x in ("-e", f"{var}={self._environ[var]}")]
        await self._step("start gateway", [
            "run", "-d", "--name", name, *_labels(rec.env_id), "--label", "agentos.role=relay",
            "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",  # nosec B108  # tmpfs mount flag, not a host temp file
            "--user", "10001:10001", "--memory", "256m", "--cpus", "1", "--pids-limit", "128",
            "-v", f"{self._gateway_file}:/gateway/gateway.py:ro", "-e", "BASETEN_API_KEY", *settings,
            self._harness_image, "python", "/gateway/gateway.py", "--port", "8080",
        ])
        await self._step("connect gateway", ["network", "connect", "--alias", "llm-builder", "--alias", "llm-decider",
                                             agent_net, name])
        problem = await self._wait_listening(name, 8080)
        if problem is not None:
            raise _StepError("gateway", problem)
        rec.llms = ["llm-builder", "llm-decider"]

    async def _wait_listening(self, container: str, port: int) -> str | None:
        probe = f"import socket; socket.create_connection(('127.0.0.1', {port}), 1)"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._ready_timeout_s
        while loop.time() < deadline:
            code, out, _ = await self._docker(["inspect", "-f", "{{.State.Running}}", container], 10.0)
            if code != 0 or out.strip() != "true":
                return f"{container} exited: {await self._log_tail(container)}"
            code, _, _ = await self._docker(["exec", container, "python", "-c", probe], 15.0)
            if code == 0:
                return None
            await asyncio.sleep(0.5)
        return f"{container} did not listen on :{port}: {await self._log_tail(container)}"

    async def run_objective(self, env_id: str, objective_id: str, *, model: str | None = None,
                            docs: Literal["hybrid", "fake"] = "hybrid", timeout_s: float = 1800.0,
                            session_id: UUID | None = None, on_event: Callable[[Event], None] | None = None,
                            decision_model: bool = False, research_subagents: bool = False,
                            mode: Literal["full", "naive"] = "full") -> RunResult:
        """Run one objective in the harness container (headless; the Control API wraps this for the demo).

        The harness talks to the live app's public API on the sim network and to the LLM servers on the
        agent network. Its event log is copied to `results_dir/<env_id>/<objective>.jsonl`.
        """
        rec = self._get(env_id)
        if rec.state != "AGENT_READY":
            raise EnvError("bad_state", f"cannot run an objective in state {rec.state}")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,80}", objective_id):
            raise EnvError("bad_objective", f"objective id {objective_id!r} is not a plain id")
        if objective_id not in load_objectives(rec.app.app):
            raise EnvError("bad_objective", f"{objective_id} is not a {app_profile(rec.app.app).title} objective")
        model = model or (rec.agent.model if rec.agent else "builder-small")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", model):
            raise EnvError("bad_model", f"model key {model!r} is not a plain key")
        if mode not in {"full", "naive"}:
            raise EnvError("bad_mode", "Choose the full or naive harness")
        self.mark(env_id, "RUNNING")
        harness = f"agentos-{env_id}-harness"
        if on_event is not None and session_id is None:
            session_id = uuid4()
        event_file = f"/work/runs/{session_id}.jsonl" if session_id else None
        flags = f" --harness {mode}"
        flags += f" --session-id {session_id}" if session_id else ""
        flags += " --decision-model decider" if decision_model else ""
        flags += " --research-subagents" if research_subagents else ""
        flags += " --playbook" if rec.agent and rec.agent.playbook else ""
        sizes = rec.agent.budgets if rec.agent else {}
        for key, flag in (("steps", "--steps"), ("tokens", "--generated-tokens"),
                          ("probes", "--probes"), ("time_s", "--time-s")):
            if key in sizes:
                flags += f" {flag} {sizes[key]}"
        command = [
            "exec", harness, "sh", "-c",
            "python -m agentos.env.container_models --dst /work/models.yaml && "
            f"python -m agentos run --objective {objective_id} --app-url http://simapp-live:8000 "
            f"--version {rec.app.version} --models /work/models.yaml --model {model} --docs {docs} "
            f"--log-dir /work/runs{flags}",
        ]
        if on_event is not None and event_file is not None:
            code, out, err = await self._stream_objective(command, harness, event_file, on_event, timeout_s)
        else:
            code, out, err = await self._docker(command, timeout_s)
        result = RunResult(env_id=env_id, objective=objective_id, exit_code=code)
        lines = [line for line in out.splitlines() if line.startswith("{")]
        if lines:
            try:
                summary = json.loads(lines[-1])
            except ValueError:
                summary = {}
            result.status, result.answer = summary.get("status"), summary.get("answer")
            events = summary.get("events")
            if isinstance(events, str) and re.fullmatch(r"/work/runs/[a-f0-9-]{36}\.jsonl", events):
                ecode, eout, _ = await self._docker(["exec", harness, "cat", events], 120.0)
                if ecode == 0:
                    dest = self._results_dir / env_id / (f"{session_id}.jsonl" if session_id else f"{objective_id}.jsonl")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(eout, encoding="utf-8")
                    result.events_path = str(dest)
                    registry = events.removesuffix(".jsonl") + ".sqlite"
                    if summary.get("registry") == registry:
                        db_dest = dest.with_suffix(".sqlite")
                        rcode, _, _ = await self._docker(["cp", f"{harness}:{registry}", str(db_dest)], 120.0)
                        if rcode == 0:
                            result.registry_path = str(db_dest)
        if result.status is None:
            result.error = (err or out).strip()[-_STDERR_LIMIT:]
            self.mark(env_id, "ERROR")
            rec.error = f"run_objective: {result.error}"
        else:
            self.mark(env_id, "SUBMITTED")
        return result

    async def _stream_objective(
        self, command: list[str], harness: str, event_file: str,
        on_event: Callable[[Event], None], timeout_s: float,
    ) -> tuple[int, str, str]:
        cursor = 0
        run = asyncio.create_task(self._docker(command, timeout_s))

        async def forward() -> None:
            nonlocal cursor
            code, output, _ = await self._docker(["exec", harness, "tail", "-n", f"+{cursor + 1}", event_file], 5.0)
            if code == 0:
                for line in output.splitlines():
                    try:
                        event = Event.model_validate_json(line)
                    except ValidationError:
                        break  # the writer may still be appending the last line
                    on_event(event)
                    cursor += 1

        try:
            while not run.done():
                await asyncio.wait({run}, timeout=0.5)
                await forward()
            return await run
        finally:
            if not run.done():
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)

    async def status(self, env_id: str) -> EnvStatus:
        rec = self._get(env_id)
        return self._status(rec, await self._containers(env_id))

    async def logs(self, env_id: str, container: ContainerRole, tail: int = 200) -> list[str]:
        self._get(env_id)
        if container in ("simapp-live", "simapp-staging"):
            name = f"agentos-{env_id}-{container}"
        elif container in ("harness", "broker"):
            name = f"agentos-{env_id}-{container}"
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
                              image=self._sandbox_image, expose_on_host=expose_on_host,
                              api_key=app_profile(self._get(env_id).app.app).api_key)
        if role == "live":
            return SandboxBroker(config, docker=self._docker)
        hooks = StagingHooks(self.simenv(env_id, "staging"))
        return SandboxBroker(config, docker=self._docker, reset_staging=hooks.reset, staging_changes=hooks.changes)
