"""Sandbox Broker: starts generated MCP tools in hardened containers (PLAN §14.2, TEAM.md I6).

Control-plane code. The harness never gets Docker access; it asks the broker, and the broker:

1. takes the tool as **data** (`ToolBundle`: ToolSpec + slots), never a path or a file;
2. renders `server.py` itself from the template and re-runs the static checks, so only
   template-shaped, checked code can start;
3. copies it into a session-labelled volume and starts the container with the **fixed profile**
   (read-only root, tmpfs /tmp, no capabilities, no-new-privileges, uid 10001, memory/CPU/pids
   limits) on the internal sim network, where it can reach only the app's public API;
4. returns the tool's MCP URL. The profile is the broker's; nothing in the request can change it.

Development helper: with `expose_on_host`, a relay container (broker code, not generated code)
publishes the tool's MCP port on 127.0.0.1, so a harness running on the host can reach a tool that
stays on the internal network. In the per-session setup (I14) the harness sits on the sim network
and uses `ToolHandle.url` directly.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agentos.builder.static_checks import check_slot
from agentos.builder.template import Checker, check
from agentos.schemas.tools import SlotName, StaticFinding, ToolSpec

LABEL = "agentos.session"
_SESSION = re.compile(r"^[a-z0-9]{4,32}$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")

RELAY = """
import asyncio, os
HOST, PORT = os.environ["TARGET_HOST"], int(os.environ["TARGET_PORT"])
async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data); await w.drain()
    finally:
        w.close()
async def handle(cr, cw):
    try:
        tr, tw = await asyncio.open_connection(HOST, PORT)
    except OSError:
        cw.close(); return
    await asyncio.gather(pipe(cr, tw), pipe(tr, cw))
async def main():
    async with await asyncio.start_server(handle, "0.0.0.0", PORT) as server:
        await server.serve_forever()
asyncio.run(main())
"""


class BrokerConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Literal["staging", "live"] = "staging"  # which app the tools reach; part of every name
    image: str = "agentos/sandbox:dev"  # pin by digest for experiments (PLAN §14.3)
    network: str = "agentos_sim"
    app_base_url: str = "http://simapp-staging:8000"  # tests run only against staging (CLAUDE.md)
    api_key: str = "sk_test_shopsim_5f2c9a71"  # ShopSim's fake task credential
    mcp_port: int = 8080
    memory: str = "256m"
    cpus: str = "0.5"
    pids_limit: int = 64
    tmp_size: str = "32m"
    start_timeout_s: float = 30.0
    expose_on_host: bool = False  # dev only: relay the MCP port to 127.0.0.1
    relay_network: str = "bridge"


class ToolBundle(BaseModel):
    """What the harness sends: data only. The broker renders and checks it again."""

    model_config = ConfigDict(extra="forbid")

    spec: ToolSpec
    slots: dict[SlotName, str] = Field(default_factory=dict)


class ToolHandle(BaseModel):
    session: str
    tool: str
    version: str
    container: str
    volume: str
    url: str  # MCP endpoint on the sim network
    host_url: str | None = None  # dev relay endpoint on 127.0.0.1
    relay: str | None = None


class BrokerError(RuntimeError):
    def __init__(self, code: str, message: str, findings: list[StaticFinding] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.findings = findings or []


class DockerRunner(Protocol):
    async def __call__(self, args: list[str], timeout: float = 60.0) -> tuple[int, str, str]: ...


async def docker_cli(args: list[str], timeout: float = 60.0) -> tuple[int, str, str]:
    """Run one `docker` CLI command (control plane only)."""
    proc = await asyncio.create_subprocess_exec("docker", *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"timed out after {timeout}s"
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def sandbox_profile(config: BrokerConfig) -> list[str]:
    """The fixed hardening flags (PLAN §14.2). Same for every tool; not configurable per request."""
    return ["--read-only", "--tmpfs", f"/tmp:size={config.tmp_size}", "--memory", config.memory,  # nosec B108  # a tmpfs mount flag for the sandbox, not a host temp file
            "--cpus", config.cpus, "--pids-limit", str(config.pids_limit), "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--user", "10001:10001"]


class SandboxBroker:
    def __init__(self, config: BrokerConfig | None = None, *, docker: DockerRunner = docker_cli,
                 checker: Checker = check_slot, reset_staging: Callable[[], Awaitable[object]] | None = None,
                 staging_changes: Callable[[], Awaitable[dict[str, int] | None]] | None = None) -> None:
        self.config = config or BrokerConfig()
        self._docker = docker
        self._checker = checker
        self._reset_staging = reset_staging
        self._staging_changes = staging_changes

    # ------------------------------------------------------------------ helpers
    async def _run(self, *args: str, timeout: float = 60.0, ok: bool = True) -> str:
        code, out, err = await self._docker(list(args), timeout)
        if ok and code != 0:
            raise BrokerError("docker_failed", f"docker {args[0]} failed: {(err or out).strip()[:300]}")
        return out

    def _names(self, session: str, tool: str, version: str) -> tuple[str, str]:
        key = f"{session[:12]}-{self.config.role}-{tool.replace('_', '-')}-{version.replace('.', '-')}"
        return f"agentos-tool-{key}", f"agentos-vol-{key}"

    def _labels(self, session: str, tool: str, version: str) -> list[str]:
        return ["--label", f"{LABEL}={session}", "--label", f"agentos.tool={tool}", "--label", f"agentos.version={version}"]

    # ------------------------------------------------------------------ API
    async def start_tool(self, session: str, bundle: ToolBundle) -> ToolHandle:
        if not _SESSION.match(session):
            raise BrokerError("bad_session", "session must be 4-32 lowercase letters/digits")
        spec = bundle.spec
        if not _VERSION.match(spec.version):
            raise BrokerError("bad_version", f"version '{spec.version}' must be MAJOR.MINOR.PATCH")
        rendered, findings = await asyncio.to_thread(check, spec, bundle.slots, self._checker)
        if findings:
            raise BrokerError("static_check_failed", f"{len(findings)} finding(s); fix them before testing", findings)

        container, volume = self._names(session, spec.tool_name, spec.version)
        labels = self._labels(session, spec.tool_name, spec.version)
        await self.stop_tool_by_name(container, volume)  # a restart of the same version replaces it

        await self._run("volume", "create", *labels, volume)
        with tempfile.TemporaryDirectory() as tmp:  # data only: written to the volume, never executed here
            source = Path(tmp) / "server.py"
            source.write_text(rendered.source, encoding="utf-8")
            loader = f"{container}-load"
            await self._run("create", "--name", loader, *labels, "--network", "none", "-v", f"{volume}:/tool",
                            self.config.image, "true")
            try:
                await self._run("cp", str(source), f"{loader}:/tool/server.py")
            finally:
                await self._run("rm", "-f", loader, ok=False)

        await self._run("run", "-d", "--name", container, *labels, "--network", self.config.network,
                        *sandbox_profile(self.config),
                        "-e", f"APP_BASE_URL={self.config.app_base_url}", "-e", f"APP_API_KEY={self.config.api_key}",
                        "-e", f"MCP_PORT={self.config.mcp_port}", "-v", f"{volume}:/tool:ro",
                        self.config.image, "python", "/tool/server.py")
        handle = ToolHandle(session=session, tool=spec.tool_name, version=spec.version, container=container,
                            volume=volume, url=f"http://{container}:{self.config.mcp_port}/mcp")
        await self._wait_ready(handle)
        if self.config.expose_on_host:
            handle = await self._start_relay(handle, labels)
        return handle

    async def _wait_ready(self, handle: ToolHandle, container: str | None = None, host: str = "127.0.0.1") -> None:
        """Wait until, from inside `container` (default: the tool), `host` accepts connections on the MCP port."""
        target = container or handle.container
        probe = f"import socket; socket.create_connection(({host!r}, {self.config.mcp_port}), 1)"
        deadline = asyncio.get_running_loop().time() + self.config.start_timeout_s
        while asyncio.get_running_loop().time() < deadline:
            running = (await self._run("inspect", "-f", "{{.State.Running}}", target, ok=False)).strip()
            if running != "true":
                logs = await self._run("logs", "--tail", "20", target, ok=False)
                await self.stop_tool(handle)
                raise BrokerError("start_failed", f"{target} exited during start-up: {logs.strip()[-500:]}")
            code, _, _ = await self._docker(["exec", target, "python", "-c", probe], 10.0)
            if code == 0:
                return
            await asyncio.sleep(0.25)
        await self.stop_tool(handle)
        raise BrokerError("start_timeout", f"{target} did not listen on :{self.config.mcp_port} in time")

    async def _start_relay(self, handle: ToolHandle, labels: list[str]) -> ToolHandle:
        relay = f"{handle.container}-relay"
        await self._run("run", "-d", "--name", relay, *labels, "--label", "agentos.role=relay",
                        "--network", self.config.relay_network, "-p", f"127.0.0.1::{self.config.mcp_port}",
                        *sandbox_profile(self.config), "-e", f"TARGET_HOST={handle.container}",
                        "-e", f"TARGET_PORT={self.config.mcp_port}", self.config.image, "python", "-c", RELAY)
        await self._run("network", "connect", self.config.network, relay)
        # The relay must listen before the URL is handed out: on Linux, Docker's port proxy accepts a connection
        # to a not-yet-listening container and then drops it (an MCP ReadError); Docker Desktop hides this race.
        await self._wait_ready(handle, relay)                     # the relay listens
        await self._wait_ready(handle, relay, host=handle.container)  # and reaches the tool on the sim network
        port = (await self._run("port", relay, str(self.config.mcp_port))).strip().splitlines()[0].rsplit(":", 1)[1]
        return handle.model_copy(update={"relay": relay, "host_url": f"http://127.0.0.1:{port}/mcp"})

    async def stop_tool(self, handle: ToolHandle) -> None:
        await self.stop_tool_by_name(handle.container, handle.volume)

    async def stop_tool_by_name(self, container: str, volume: str) -> None:
        await self._run("rm", "-f", f"{container}-relay", container, f"{container}-load", ok=False)
        await self._run("volume", "rm", "-f", volume, ok=False)

    async def reset_staging(self, session: str) -> None:
        """Staging resets between test runs go through the broker: the harness has no admin access."""
        if self._reset_staging is None:
            raise BrokerError("no_staging", "this broker has no staging reset configured")
        await self._reset_staging()

    async def staging_changes(self, session: str) -> dict[str, int] | None:
        """Per-table counts of rows changed on staging since the last reset (counts only, no data)."""
        return await self._staging_changes() if self._staging_changes is not None else None

    async def leaked(self, session: str) -> list[str]:
        """Containers and volumes still labelled with the session (PLAN §14.1 leak check)."""
        flt = ["--filter", f"label={LABEL}={session}", "--filter", "label=agentos.tool"]  # tools only
        containers = (await self._run("ps", "-a", *flt, "--format", "{{.Names}}", ok=False)).split()
        volumes = (await self._run("volume", "ls", "-q", *flt, ok=False)).split()
        return sorted(containers) + sorted(volumes)

    async def teardown(self, session: str) -> list[str]:
        """Remove this session's tool containers and volumes; returns what is still left (should be empty)."""
        # Only this broker's tool containers and volumes (they carry `agentos.tool`): the app, the harness
        # and the broker itself share the session label and belong to the Env Manager.
        flt = ["--filter", f"label={LABEL}={session}", "--filter", "label=agentos.tool"]
        containers = (await self._run("ps", "-aq", *flt, ok=False)).split()
        if containers:
            await self._run("rm", "-f", *containers, ok=False)
        volumes = (await self._run("volume", "ls", "-q", *flt, ok=False)).split()
        if volumes:
            await self._run("volume", "rm", "-f", *volumes, ok=False)
        return await self.leaked(session)
