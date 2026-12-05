"""Sandbox Broker + MCP client (TEAM.md I6, PLAN §14.2).

Unit tests drive the broker with a fake Docker runner and pin the fixed hardening profile. The
`docker` tests start a known-good generated tool for real: on the internal sim network, against
staging, reached through MCP; then check isolation and that teardown leaves nothing behind.
"""

from __future__ import annotations

import asyncio
import os
import subprocess

import pytest

from agentos.mcp_client import ToolListing, call_tool, check_listing, list_tools
from agentos.sandbox import BrokerConfig, BrokerError, SandboxBroker, ToolBundle
from hidden.shopsim.tools import KNOWN_GOOD

SPEC, SLOTS = KNOWN_GOOD["count_customers"]
SESSION = "unit0001"


class FakeDocker:
    def __init__(self, running: str = "true", listening: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.running, self.listening = running, listening

    async def __call__(self, args: list[str], timeout: float = 60.0) -> tuple[int, str, str]:
        self.calls.append(args)
        if args[0] == "inspect":
            return 0, self.running + "\n", ""
        if args[0] == "exec":
            return (0 if self.listening else 1), "", ""
        if args[0] == "logs":
            return 0, "Traceback: boom", ""
        if args[0] == "port":
            return 0, "127.0.0.1:50123\n", ""
        return 0, "", ""

    def run_call(self) -> list[str]:
        return next(c for c in self.calls if c[0] == "run" and "/tool/server.py" in c)


def broker(docker: FakeDocker, **config) -> SandboxBroker:
    return SandboxBroker(BrokerConfig(start_timeout_s=0.5, **config), docker=docker)


def test_start_tool_uses_the_fixed_hardened_profile():
    docker = FakeDocker()
    handle = asyncio.run(broker(docker).start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS)))
    run = docker.run_call()
    joined = " ".join(run)
    for flag in ("--read-only", "--tmpfs /tmp:size=32m", "--memory 256m", "--cpus 0.5", "--pids-limit 64",
                 "--cap-drop ALL", "--security-opt no-new-privileges", "--user 10001:10001", "--network agentos_sim",
                 "APP_BASE_URL=http://simapp-staging:8000", f"--label agentos.session={SESSION}",
                 f"{handle.volume}:/tool:ro"):
        assert flag in joined, flag
    assert "-p" not in run and "--privileged" not in run and "/var/run/docker.sock" not in joined
    assert handle.url == f"http://{handle.container}:8080/mcp" and handle.host_url is None
    # the code reached the volume as a copied file, through a loader that never runs on a network
    assert any(c[0] == "cp" and c[2].endswith(":/tool/server.py") for c in docker.calls)
    assert any(c[0] == "create" and "--network" in c and c[c.index("--network") + 1] == "none" for c in docker.calls)


def test_the_broker_renders_and_checks_the_bundle_itself():
    docker = FakeDocker()
    bad = ToolBundle(spec=SPEC, slots={**SLOTS, "helpers": "def broken(:\n    pass"})
    with pytest.raises(BrokerError) as e:
        asyncio.run(broker(docker).start_tool(SESSION, bad))
    assert e.value.code == "static_check_failed" and e.value.findings[0].slot == "helpers"
    assert docker.calls == []  # nothing was started


def test_checker_hook_can_block_a_start():
    from agentos.schemas.tools import StaticFinding

    def no_sleep(tool, slot, code):
        return [StaticFinding(rule="banned_call", slot=slot, message="no sleep")] if "time.sleep" in code else []

    with pytest.raises(BrokerError) as e:
        asyncio.run(SandboxBroker(BrokerConfig(), docker=FakeDocker(), checker=no_sleep)
                    .start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS)))
    assert [f.rule for f in e.value.findings] == ["banned_call"]


@pytest.mark.parametrize("session,version,code", [("BAD SESSION", "0.1.0", "bad_session"),
                                                   ("ok000001", "v1", "bad_version")])
def test_bad_session_or_version(session, version, code):
    bundle = ToolBundle(spec=SPEC.model_copy(update={"version": version}), slots=SLOTS)
    with pytest.raises(BrokerError) as e:
        asyncio.run(broker(FakeDocker()).start_tool(session, bundle))
    assert e.value.code == code


def test_a_tool_that_crashes_at_start_up_is_reported_and_removed():
    docker = FakeDocker(running="false")
    with pytest.raises(BrokerError) as e:
        asyncio.run(broker(docker).start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS)))
    assert e.value.code == "start_failed" and "boom" in e.value.message
    assert any(c[:2] == ["volume", "rm"] for c in docker.calls)


def test_a_tool_that_never_listens_times_out():
    with pytest.raises(BrokerError) as e:
        asyncio.run(broker(FakeDocker(listening=False)).start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS)))
    assert e.value.code == "start_timeout"


def test_dev_relay_publishes_only_on_localhost():
    docker = FakeDocker()
    handle = asyncio.run(broker(docker, expose_on_host=True).start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS)))
    relay = next(c for c in docker.calls if c[0] == "run" and "agentos.role=relay" in c)
    assert relay[relay.index("-p") + 1] == "127.0.0.1::8080"
    assert handle.host_url == "http://127.0.0.1:50123/mcp" and handle.relay == f"{handle.container}-relay"


def test_staging_reset_goes_through_the_broker():
    calls = []

    async def reset():
        calls.append("reset")

    asyncio.run(SandboxBroker(docker=FakeDocker(), reset_staging=reset).reset_staging(SESSION))
    assert calls == ["reset"]
    with pytest.raises(BrokerError):
        asyncio.run(SandboxBroker(docker=FakeDocker()).reset_staging(SESSION))


def test_check_listing():
    good = [ToolListing(name="count_customers", params=["state", "tier"])]
    assert check_listing(SPEC, good) == []
    assert "not listed" in check_listing(SPEC, [])[0]
    assert "differ" in check_listing(SPEC, [ToolListing(name="count_customers", params=["tier"])])[0]


def test_unreachable_tool_is_a_result_not_an_exception():
    result = asyncio.run(call_tool("http://127.0.0.1:9/mcp", SPEC, {}, timeout=2))
    assert not result.ok and result.error.code in {"unreachable", "timeout"}


# ---------------------------------------------------------------------- Docker integration
docker_only = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")
IMAGE = os.getenv("AGENTOS_SANDBOX_IMAGE", "agentos/sandbox:dev")


def sh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120)


@pytest.fixture
def live_tool():
    """The known-good tool started by the real broker (with the dev relay), torn down afterwards."""
    session = "dockertest" + os.urandom(3).hex()
    broker = SandboxBroker(BrokerConfig(image=IMAGE, expose_on_host=True))
    handle = asyncio.run(broker.start_tool(session, ToolBundle(spec=SPEC, slots=SLOTS)))
    yield broker, handle
    assert asyncio.run(broker.teardown(session)) == []  # leak check (PLAN §14.1)


@pytest.mark.docker
@docker_only
def test_generated_tool_answers_through_mcp_against_staging(live_tool):
    _, handle = live_tool

    async def flow():
        tools = await list_tools(handle.host_url)
        return (tools, await call_tool(handle.host_url, SPEC, {"tier": "PLATINUM", "state": "MH"}),
                await call_tool(handle.host_url, SPEC, {"tier": "platinum"}),
                await call_tool(handle.host_url, SPEC, {"tier": 5}))

    tools, good, envelope, invalid = asyncio.run(flow())
    assert check_listing(SPEC, tools) == []
    assert good.ok and good.data == {"count": 13} and good.target == "staging"
    assert not envelope.ok and envelope.error.code == "invalid_input"
    assert not invalid.ok and invalid.error.code == "invalid_call"


@pytest.mark.docker
@docker_only
def test_in_network_url_works_for_a_harness_on_the_sim_network(live_tool):
    """The per-session topology: the harness sits on the sim network and uses handle.url (no relay)."""
    _, handle = live_tool
    probe = ("import asyncio; from mcp import Client\n"
             "async def m():\n"
             f"    async with Client('{handle.url}') as c:\n"
             "        r = await c.call_tool('count_customers', {'tier': 'PLATINUM', 'state': 'MH'})\n"
             "        print(r.content[0].text.replace(chr(10), ''))\n"
             "asyncio.run(m())")
    out = sh("run", "--rm", "--network", "agentos_sim", "--read-only", "--cap-drop", "ALL", IMAGE, "python", "-c", probe)
    assert out.returncode == 0, out.stderr
    assert '"count": 13' in out.stdout


@pytest.mark.docker
@docker_only
def test_tool_sandbox_is_isolated(live_tool):
    _, handle = live_tool
    script = ("import os, socket\n"
              "def can(host, port):\n"
              "    try:\n"
              "        socket.create_connection((host, port), 2).close(); return 'yes'\n"
              "    except OSError:\n"
              "        return 'no'\n"
              "try:\n"
              "    open('/tool/x', 'w'); ro = 'no'\n"
              "except OSError:\n"
              "    ro = 'yes'\n"
              "print(os.getuid(), ro, can('simapp-staging', 8000), can('simapp-staging', 9000),"
              " can('simapp-staging-admin', 9000), can('1.1.1.1', 53))")
    out = sh("exec", handle.container, "python", "-c", script)
    assert out.returncode == 0, out.stderr
    # uid 10001, read-only tool dir, staging public API yes, admin API no, internet no
    assert out.stdout.split() == ["10001", "yes", "yes", "no", "no", "no"]


def test_teardown_and_leak_check_touch_only_tool_containers():
    """The app, harness and broker share the session label: the broker must never remove them."""
    docker = FakeDocker()
    asyncio.run(broker(docker).teardown(SESSION))
    listings = [c for c in docker.calls if c[0] == "ps" or c[:2] == ["volume", "ls"]]
    assert listings and all("label=agentos.tool" in c for c in listings)
