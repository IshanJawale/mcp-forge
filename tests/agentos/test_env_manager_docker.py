"""Docker Env Manager (TEAM.md I14 part 1, PLAN §14.1, §17.2).

Unit tests drive the manager with a fake Docker runner (no Docker needed). The `docker` tests launch
real ShopSim environments and check the topology: the sim network is internal, sessions cannot see
each other, the broker works on the session network, and teardown leaves nothing behind.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentos.env import CleanStart, DockerEnvManager, EnvError, EnvStatus
from agentos.env.manager import AgentRequest, AppRequest
from agentos.mcp_client import call_tool
from agentos.sandbox import ToolBundle
from agentos.sandbox.broker import LABEL
from hidden.shopsim.tools import KNOWN_GOOD

ROOT = Path(__file__).resolve().parents[2]
ENV_ID = "testenv1"
SIM, CTRL = f"agentos_sim_{ENV_ID}", f"agentos_ctrl_{ENV_ID}"
SANDBOX = os.getenv("AGENTOS_SANDBOX_IMAGE", "agentos/sandbox:dev")
SPEC, SLOTS = KNOWN_GOOD["count_customers"]

docker_only = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


# ---------------------------------------------------------------------- unit: fakes
class FakeDocker:
    """A small stateful Docker: containers and networks appear and disappear as commands run."""

    def __init__(self, health: dict[str, str] | None = None, fail_on: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.health = health or {}  # container name -> healthy | unhealthy | starting
        self.fail_on = fail_on  # any command whose text contains this fails with a long stderr
        self.containers: dict[str, str] = {}  # name -> agentos.role label
        self.networks: set[str] = set()
        self.external = {"aip2-project-llm-builder-1"}  # running containers not owned by the session

    async def __call__(self, args: list[str], timeout: float = 60.0) -> tuple[int, str, str]:
        self.calls.append(list(args))
        if self.fail_on and self.fail_on in " ".join(args):
            return 1, "", "boom: " + "x" * 400
        cmd = args[0]
        if args[:2] == ["network", "create"]:
            self.networks.add(args[-1])
            return 0, "", ""
        if args[:2] == ["network", "connect"]:
            return 0, "", ""
        if cmd == "run":
            name = args[args.index("--name") + 1]
            role = next(a.split("=", 1)[1] for a in args if a.startswith("agentos.role="))
            self.containers[name] = role
            return 0, f"cid-{name}\n", ""
        if cmd == "inspect":
            name = args[-1]
            if name in self.external:
                return 0, "true\n", ""
            if name not in self.containers:
                return 1, "", "No such object"
            if args[2] == "{{.State.Running}}":
                return 0, "true\n", ""
            return 0, f"true|{self.health.get(name, 'healthy')}\n", ""
        if cmd == "logs":
            return 0, "".join(f"line{i}\n" for i in range(1, 8)), ""
        if cmd == "port":
            return 0, f"127.0.0.1:{50000 + int(args[2])}\n", ""
        if cmd == "ps":
            if args[-1] == "{{.Names}}" or "-aq" in args:
                return 0, "".join(f"{n}\n" for n in self.containers), ""
            rows = [f"{n}|{role}|running|Up 1 second ({self.health.get(n, 'healthy')})"
                    for n, role in self.containers.items()]
            return 0, "".join(r + "\n" for r in rows), ""
        if cmd == "rm":
            for name in args[2:]:
                self.containers.pop(name, None)
            return 0, "", ""
        if cmd == "network":
            if args[1] == "inspect":
                return 0, "aip2-project-llm-builder-1 " if args[-1].startswith("agentos_agent_") else "", ""
            if args[1] == "disconnect":
                return 0, "", ""
            if args[1] == "rm":
                self.networks.difference_update(args[2:])
                return 0, "", ""
            return 0, "".join(f"{n}\n" for n in sorted(self.networks)), ""
        return 0, "", ""  # volume ls / volume rm: nothing is created on this path

    def ran(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls if c[: len(prefix)] == list(prefix)]

    def empty(self) -> bool:
        return not self.containers and not self.networks


class StubSim:
    """Stands in for SimEnv in unit tests: no HTTP."""

    def __init__(self, ok: bool = True, problems: list[str] | None = None) -> None:
        self.ok, self.problems = ok, problems or []
        self.version: str | None = None
        self.closed = False

    async def clean_start(self, seed: int | None = None) -> CleanStart:
        return CleanStart(ok=self.ok, snapshot_hash="sha256:x", expected_hash="sha256:x", request_seq=0,
                          nonzero_counters={}, problems=list(self.problems))

    async def snapshot(self) -> dict[str, dict[str, dict[str, Any]]]:
        return {"customers": {str(i): {} for i in range(3)}, "orders": {"1": {}}}

    async def set_version(self, version: str) -> str:
        self.version = version
        return version

    async def aclose(self) -> None:
        self.closed = True


def manager(docker: FakeDocker, *, sim: StubSim | None = None, timeout: float = 5.0) -> DockerEnvManager:
    stub = sim or StubSim()
    return DockerEnvManager(docker=docker, ready_timeout_s=timeout, id_factory=lambda: ENV_ID,
                            simenv_factory=lambda public, admin, token: stub)  # type: ignore[arg-type,return-value]


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---------------------------------------------------------------------- unit tests
def test_sim_network_is_internal_and_everything_is_labelled():
    d = FakeDocker()
    st = run(manager(d).launch_app(AppRequest()))
    assert st.state == "APP_READY", st.error
    assert d.ran("network", "create", "--internal")[0][-1] == SIM
    label = f"{LABEL}={ENV_ID}"
    for call in d.calls:
        if call[0] == "run" or call[:2] == ["network", "create"]:
            assert label in call, call
    assert st.networks == [SIM, CTRL]


def test_app_starts_on_ctrl_network_then_joins_sim_with_plain_alias():
    d = FakeDocker()
    run(manager(d).launch_app(AppRequest()))
    for role in ("live", "staging"):
        name = f"agentos-{ENV_ID}-simapp-{role}"
        run_call = next(c for c in d.calls if c[0] == "run" and name in c)
        assert run_call[run_call.index("--network") + 1] == CTRL
        assert run_call[run_call.index("--network-alias") + 1] == f"simapp-{role}-admin"
        assert f"agentos.role=simapp-{role}" in run_call
        connect = next(c for c in d.calls if c[:2] == ["network", "connect"] and name in c)
        assert connect[connect.index("--alias") + 1] == f"simapp-{role}"
        assert connect[-2] == SIM
        assert d.calls.index(run_call) < d.calls.index(connect)


def test_ports_are_published_only_on_localhost():
    d = FakeDocker()
    run(manager(d).launch_app(AppRequest()))
    runs = d.ran("run")
    assert len(runs) == 2
    for call in runs:
        ports = [call[i + 1] for i, a in enumerate(call) if a == "-p"]
        assert ports == ["127.0.0.1::8000", "127.0.0.1::9000"]


def test_unhealthy_container_is_an_error_with_logs_and_cleanup():
    d = FakeDocker(health={f"agentos-{ENV_ID}-simapp-live": "unhealthy"})
    st = run(manager(d).launch_app(AppRequest()))
    assert st.state == "ERROR"
    assert st.error and "not healthy" in st.error and "line7" in st.error
    assert st.containers == [] and st.networks == []
    assert d.ran("rm", "-f") and d.empty()


def test_healthcheck_timeout_is_an_error():
    d = FakeDocker(health={f"agentos-{ENV_ID}-simapp-staging": "starting"})
    st = run(manager(d, timeout=0.0).launch_app(AppRequest()))
    assert st.state == "ERROR" and "staging" in (st.error or "") and d.empty()


def test_docker_failure_names_the_step_and_is_cleaned_up():
    d = FakeDocker(fail_on="network create --internal")
    st = run(manager(d).launch_app(AppRequest()))
    assert st.state == "ERROR"
    assert st.error and st.error.startswith("launch_app (create sim network): boom")
    message = st.error.split("(create sim network): ", 1)[1]
    assert len(message) <= 300 + len(" (leftovers: ...)") + 40


def test_clean_start_failure_is_an_error():
    d = FakeDocker()
    sim = StubSim(ok=False, problems=["database differs from a fresh seed"])
    st = run(manager(d, sim=sim).launch_app(AppRequest()))
    assert st.state == "ERROR" and "clean start failed" in (st.error or "") and "fresh seed" in (st.error or "")
    assert d.empty()


def test_launch_reports_row_counts_and_clean_start():
    d = FakeDocker()
    st = run(manager(d).launch_app(AppRequest()))
    assert st.clean_start is True and st.row_counts == {"customers": 3, "orders": 1}
    assert {c.role for c in st.containers} == {"simapp-live", "simapp-staging"}


def test_bad_transition_and_unknown_env():
    d = FakeDocker()
    mgr = manager(d)
    run(mgr.launch_app(AppRequest()))
    with pytest.raises(EnvError) as bad:
        mgr.mark(ENV_ID, "RUNNING")  # APP_READY is not markable
    assert bad.value.code == "bad_transition"
    for call in (mgr.status, lambda env: mgr.logs(env, "harness"), mgr.teardown,
                 lambda env: mgr.set_version(env, "v2"), lambda env: mgr.launch_agent(env, AgentRequest())):
        with pytest.raises(EnvError) as unknown:
            run(call("nope"))
        assert unknown.value.code == "unknown_env"
    with pytest.raises(EnvError) as unknown_mark:
        mgr.mark("nope", "RUNNING")
    assert unknown_mark.value.code == "unknown_env"


def test_launch_agent_isolates_the_harness_and_gives_docker_only_to_the_broker():
    d = FakeDocker()
    mgr = manager(d)
    run(mgr.launch_app(AppRequest()))
    status = run(mgr.launch_agent(ENV_ID, AgentRequest(model="builder-small")))
    assert status.state == "AGENT_READY" and status.agent and status.agent.model == "builder-small"
    agent_net = f"agentos_agent_{ENV_ID}"
    assert ["network", "create", "--internal", "--label", f"agentos.session={ENV_ID}", agent_net] in d.calls
    harness = next(c for c in d.ran("run") if "agentos.role=harness" in c)
    broker = next(c for c in d.ran("run") if "agentos.role=broker" in c)
    h = " ".join(harness)
    for flag in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges", "--user 10001:10001",
                 f"--network {agent_net}"):
        assert flag in h, flag
    assert "docker.sock" not in h and "-p" not in harness and "SIMAPP_ADMIN_TOKEN" not in h
    assert "docker.sock" in " ".join(broker) and f"--network agentos_ctrl_{ENV_ID}" in " ".join(broker)
    connects = d.ran("network", "connect")
    assert ["network", "connect", "--alias", "harness", f"agentos_sim_{ENV_ID}", f"agentos-{ENV_ID}-harness"] in connects
    assert ["network", "connect", "--alias", "broker", agent_net, f"agentos-{ENV_ID}-broker"] in connects
    assert ["network", "connect", "--alias", "llm-builder", agent_net, "aip2-project-llm-builder-1"] in connects
    assert not any("llm-decider" in c for c in connects)  # not running: not connected
    # the harness never joins ctrl, the broker never joins sim
    assert not any(c[-1].endswith("-harness") and "ctrl" in c[-2] for c in connects)
    assert not any(c[-1].endswith("-broker") and "sim" in c[-2] for c in connects)
    with pytest.raises(EnvError) as e:
        run(mgr.launch_agent(ENV_ID, AgentRequest()))
    assert e.value.code == "bad_state"


def test_teardown_disconnects_shared_llm_servers_before_removing_networks():
    d = FakeDocker()
    mgr = manager(d)
    run(mgr.launch_app(AppRequest()))
    run(mgr.launch_agent(ENV_ID, AgentRequest()))
    assert run(mgr.teardown(ENV_ID)) == []
    disconnect = d.calls.index(["network", "disconnect", "-f", f"agentos_agent_{ENV_ID}", "aip2-project-llm-builder-1"])
    removal = next(i for i, c in enumerate(d.calls) if c[:2] == ["network", "rm"])
    assert disconnect < removal and "aip2-project-llm-builder-1" not in str(d.ran("rm"))


def test_teardown_removes_everything_and_is_repeatable():
    d = FakeDocker()
    mgr = manager(d)
    run(mgr.launch_app(AppRequest()))
    assert run(mgr.teardown(ENV_ID)) == []
    assert d.empty()
    assert run(mgr.teardown(ENV_ID)) == []
    assert run(mgr.status(ENV_ID)).state == "TORN_DOWN"


def test_set_version_changes_only_the_live_app():
    d = FakeDocker()
    sim = StubSim()
    mgr = manager(d, sim=sim)
    run(mgr.launch_app(AppRequest()))
    st = run(mgr.set_version(ENV_ID, "v2"))
    assert st.app.version == "v2" and sim.version == "v2"


def test_logs_map_roles_to_container_names():
    d = FakeDocker()
    mgr = manager(d)
    run(mgr.launch_app(AppRequest()))
    lines = run(mgr.logs(ENV_ID, "simapp-live", tail=7))
    assert lines[0] == "line1" and len(lines) == 7
    assert d.ran("logs", "--tail", "7", f"agentos-{ENV_ID}-simapp-live")
    with pytest.raises(EnvError) as bad:
        run(mgr.logs(ENV_ID, "sandbox"))
    assert bad.value.code == "bad_role"


# ---------------------------------------------------------------------- docker helpers
def sh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180)


def leftovers_for(env_id: str) -> str:
    flt = f"label={LABEL}={env_id}"
    parts = [sh("ps", "-a", "--filter", flt, "--format", "{{.Names}}").stdout,
             sh("network", "ls", "--filter", flt, "--format", "{{.Name}}").stdout,
             sh("volume", "ls", "--filter", flt, "--format", "{{.Name}}").stdout]
    return "".join(parts).strip()


def ensure_simapp_image() -> None:
    if sh("image", "inspect", "agentos/simapp:dev").returncode != 0:
        subprocess.run(["docker", "build", "-f", "docker/simapp.Dockerfile", "-t", "agentos/simapp:dev", "."],
                       cwd=ROOT, check=True, timeout=900)


def probe_from(network: str, script: str) -> dict[tuple[str, int], str]:
    """Run a throwaway sandbox container on `network`. The script prints 'host port value' lines."""
    r = subprocess.run(["docker", "run", "--rm", "--network", network, SANDBOX, "python", "-c", script],
                       capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stderr
    result: dict[tuple[str, int], str] = {}
    for line in r.stdout.splitlines():
        host, port, value = line.split()
        result[(host, int(port))] = value
    return result


def tcp_script(targets: list[tuple[str, int]]) -> str:
    """A probe script: TCP connect with a 2 s timeout; name-resolution failures count as 'no'."""
    return ("import socket\n"
            "def t(h, p):\n"
            "    try:\n"
            "        socket.create_connection((h, p), 2).close()\n"
            "        return 'yes'\n"
            "    except OSError:\n"
            "        return 'no'\n"
            + "".join(f"print({h!r}, {p}, t({h!r}, {p}))\n" for h, p in targets))


def resolve_script(names: list[str]) -> str:
    return ("import socket\n"
            "def r(h):\n"
            "    try:\n"
            "        return socket.gethostbyname(h)\n"
            "    except OSError:\n"
            "        return 'no'\n"
            + "".join(f"print({n!r}, 0, r({n!r}))\n" for n in names))


# ---------------------------------------------------------------------- docker tests
@pytest.mark.docker
@docker_only
def test_launch_clean_start_and_teardown():
    ensure_simapp_image()

    async def flow() -> tuple[EnvStatus, list[str]]:
        mgr = DockerEnvManager(ready_timeout_s=120)
        st = await mgr.launch_app(AppRequest())
        try:
            assert st.state == "APP_READY", st.error
            assert st.clean_start is True
            assert st.row_counts["customers"] == 520
            assert {c.role for c in st.containers} == {"simapp-live", "simapp-staging"}
            assert all(c.healthy for c in st.containers)
        finally:
            leftovers = await mgr.teardown(st.env_id)
        return st, leftovers

    st, leftovers = run(flow())
    assert leftovers == []
    assert leftovers_for(st.env_id) == ""


@pytest.mark.docker
@docker_only
def test_sim_network_isolates_the_agent_side():
    ensure_simapp_image()
    targets = [("simapp-live", 8000), ("simapp-staging", 8000), ("simapp-live-admin", 9000),
               ("simapp-live", 9000), ("1.1.1.1", 53)]

    async def flow() -> dict[tuple[str, int], str]:
        mgr = DockerEnvManager(ready_timeout_s=120)
        st = await mgr.launch_app(AppRequest())
        try:
            assert st.state == "APP_READY", st.error
            return probe_from(f"agentos_sim_{st.env_id}", tcp_script(targets))
        finally:
            assert await mgr.teardown(st.env_id) == []

    got = run(flow())
    assert got == {("simapp-live", 8000): "yes", ("simapp-staging", 8000): "yes",
                   ("simapp-live-admin", 9000): "no", ("simapp-live", 9000): "no", ("1.1.1.1", 53): "no"}


@pytest.mark.docker
@docker_only
def test_sessions_cannot_see_each_other():
    ensure_simapp_image()

    async def flow() -> tuple[str, dict[tuple[str, int], str], dict[tuple[str, int], str], str]:
        mgr = DockerEnvManager(ready_timeout_s=120)
        a = await mgr.launch_app(AppRequest())
        b = await mgr.launch_app(AppRequest())
        try:
            assert a.state == "APP_READY", a.error
            assert b.state == "APP_READY", b.error
            ip_a = sh("inspect", "-f", "{{.NetworkSettings.Networks.agentos_sim_" + a.env_id + ".IPAddress}}",
                      f"agentos-{a.env_id}-simapp-live").stdout.strip()
            b_live = f"agentos-{b.env_id}-simapp-live"
            resolved = probe_from(f"agentos_sim_{a.env_id}", resolve_script(["simapp-live", b_live]))
            connects = probe_from(f"agentos_sim_{a.env_id}", tcp_script([("simapp-live", 8000), (b_live, 8000)]))
            return ip_a, resolved, connects, b_live
        finally:
            assert await mgr.teardown(a.env_id) == []
            assert await mgr.teardown(b.env_id) == []

    ip_a, resolved, connects, b_live = run(flow())
    assert ip_a, "session A's app container has no address on its sim network"
    assert resolved[("simapp-live", 0)] == ip_a  # A's app name resolves to A's own container
    assert resolved[(b_live, 0)] == "no"  # B's container is not visible from A's network
    assert connects[("simapp-live", 8000)] == "yes"
    assert connects[(b_live, 8000)] == "no"


@pytest.mark.docker
@docker_only
def test_broker_on_the_session_network_serves_the_known_good_tool():
    ensure_simapp_image()

    async def flow() -> Any:
        mgr = DockerEnvManager(ready_timeout_s=120, sandbox_image=SANDBOX)
        st = await mgr.launch_app(AppRequest())
        try:
            assert st.state == "APP_READY", st.error
            broker = mgr.broker(st.env_id, "staging", expose_on_host=True)
            handle = await broker.start_tool(st.env_id, ToolBundle(spec=SPEC, slots=SLOTS))
            assert handle.host_url
            return await call_tool(handle.host_url, SPEC, {"tier": "PLATINUM", "state": "MH"})
        finally:
            assert await mgr.teardown(st.env_id) == []

    result = run(flow())
    assert result.ok and result.data == {"count": 13}


# ---------------------------------------------------------------------- agent environment (I14 part 2)
HARNESS_PROBE = """
import json, os, socket
def t(h, p):
    try:
        socket.create_connection((h, p), 2).close()
        return "yes"
    except OSError:
        return "no"
targets = [("simapp-live", 8000), ("simapp-staging", 8000), ("broker", 8090), ("simapp-live-admin", 9000),
           ("simapp-staging-admin", 9000), ("simapp-live", 9000), ("1.1.1.1", 53), ("host.docker.internal", ADMIN),
           ("llm-builder", 8080)]
try:
    open("/app/x", "w"); ro = False
except OSError:
    ro = True
print(json.dumps({"net": {f"{h}:{p}": t(h, p) for h, p in targets}, "uid": os.getuid(), "read_only": ro,
                  "socket": os.path.exists("/var/run/docker.sock"), "hidden": os.path.exists("/app/hidden"),
                  "docker_cli": any(os.path.exists(os.path.join(d, "docker")) for d in os.environ["PATH"].split(":"))}))
"""

BROKER_FROM_HARNESS = """
import asyncio, json, os
from agentos.mcp_client import call_tool
from agentos.sandbox import RemoteBroker, ToolBundle
bundle = ToolBundle.model_validate_json(os.environ["BUNDLE"])
async def main():
    broker = RemoteBroker(os.environ["AGENTOS_BROKER_URL"])
    handle = await broker.start_tool(os.environ["AGENTOS_SESSION"], bundle)
    result = await call_tool(handle.url, bundle.spec, {"tier": "PLATINUM", "state": "MH"})
    print(json.dumps({"ok": result.ok, "data": result.data, "left": await broker.teardown("ignored")}))
asyncio.run(main())
"""


def ensure_agent_images() -> None:
    for target in ("harness", "broker"):
        if sh("image", "inspect", f"agentos/{target}:dev").returncode != 0:
            subprocess.run(["docker", "build", "-f", "docker/agent.Dockerfile", "--target", target,
                            "-t", f"agentos/{target}:dev", "."], cwd=ROOT, check=True, timeout=1800)


@pytest.fixture
def agent_env():
    """A launched app + agent environment. One event loop for the whole test: the manager's SimEnv
    HTTP clients belong to the loop that opened them (as in the Control API, which runs one loop)."""
    ensure_simapp_image()
    ensure_agent_images()
    loop = asyncio.new_event_loop()
    mgr = DockerEnvManager()
    status = loop.run_until_complete(mgr.launch_app(AppRequest()))
    try:
        assert status.state == "APP_READY", status.error
        agent = loop.run_until_complete(mgr.launch_agent(status.env_id, AgentRequest()))
        assert agent.state == "AGENT_READY", agent.error
        yield mgr, agent, loop.run_until_complete
    finally:
        assert loop.run_until_complete(mgr.teardown(status.env_id)) == []
        loop.close()
        assert leftovers_for(status.env_id) == ""


@pytest.mark.docker
@docker_only
def test_harness_reaches_only_the_public_apis_the_broker_and_the_llms(agent_env):
    mgr, status, arun = agent_env
    admin_port = mgr.simenv(status.env_id, "live")._admin.base_url.port  # published on the host's 127.0.0.1
    out = sh("exec", f"agentos-{status.env_id}-harness", "python", "-c", HARNESS_PROBE.replace("ADMIN", str(admin_port)))
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    llm_running = sh("inspect", "-f", "{{.State.Running}}", "aip2-project-llm-builder-1").stdout.strip() == "true"
    assert got["net"] == {"simapp-live:8000": "yes", "simapp-staging:8000": "yes", "broker:8090": "yes",
                          "simapp-live-admin:9000": "no", "simapp-staging-admin:9000": "no", "simapp-live:9000": "no",
                          "1.1.1.1:53": "no", f"host.docker.internal:{admin_port}": "no",
                          "llm-builder:8080": "yes" if llm_running else "no"}
    assert got["uid"] == 10001 and got["read_only"] and not got["socket"] and not got["hidden"] and not got["docker_cli"]


@pytest.mark.docker
@docker_only
def test_harness_builds_tools_only_through_the_broker_api(agent_env):
    mgr, status, arun = agent_env
    spec, slots = KNOWN_GOOD["count_customers"]
    bundle = ToolBundle(spec=spec, slots=slots).model_dump_json()
    out = sh("exec", "-e", f"BUNDLE={bundle}", f"agentos-{status.env_id}-harness", "python", "-c", BROKER_FROM_HARNESS)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {"ok": True, "data": {"count": 13}, "left": []}
    after = arun(mgr.status(status.env_id))  # the broker's teardown removed tools only
    assert {c.role for c in after.containers if c.running} == {"simapp-live", "simapp-staging", "broker", "harness"}


@pytest.mark.llm
@pytest.mark.docker
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_LLM") != "1", reason="set AGENTOS_RUN_LLM=1 (needs the GPU model servers)")
@docker_only
def test_objective_runs_end_to_end_inside_the_isolated_harness(agent_env, tmp_path):
    mgr, status, arun = agent_env
    mgr._results_dir = tmp_path
    result = arun(mgr.run_objective(status.env_id, "shopsim-platinum-maharashtra", model="builder-small"))
    assert result.status == "submitted", result.error
    assert result.answer == 13 or result.answer == {"count": 13} or "13" in json.dumps(result.answer)
    assert result.events_path and os.path.getsize(result.events_path) > 0
    assert arun(mgr.status(status.env_id)).state == "SUBMITTED"


def test_teardown_removes_containers_even_if_closing_a_client_fails():
    class BrokenSim(StubSim):
        async def aclose(self) -> None:
            raise RuntimeError("Event loop is closed")

    d = FakeDocker()
    mgr = manager(d, sim=BrokenSim())
    run(mgr.launch_app(AppRequest()))
    assert run(mgr.teardown(ENV_ID)) == [] and d.empty()
