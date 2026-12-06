"""Broker HTTP API (TEAM.md I14): RemoteBroker against create_app, with real SandboxBrokers and a fake Docker.

No Docker is needed. The client talks to the app through httpx.ASGITransport, so every request goes
through the real routes, validation and error envelope.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from agentos.builder.sandboxed import SandboxWorkbench
from agentos.mcp_client import ToolListing
from agentos.sandbox import BrokerConfig, BrokerError, RemoteBroker, SandboxBroker, ToolBundle, create_app
from agentos.schemas.tools import StaticFinding, TestCase, ToolCallResult
from hidden.shopsim.tools import CASES, KNOWN_GOOD

SPEC, SLOTS = KNOWN_GOOD["count_customers"]
TOOL = "count_customers"
SESSION = "svc00001"
GOOD_CASES = [TestCase.model_validate(c) for c in CASES[TOOL]]


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, args: list[str], timeout: float = 60.0) -> tuple[int, str, str]:
        self.calls.append(args)
        if args[0] == "inspect":
            return 0, "true\n", ""
        return 0, "", ""


def build(*, live: bool = True, changes: dict[str, int] | None = None):
    """A session app with a staging broker (fake reset and changes hooks) and optionally a live broker.

    Returns (app, reset events, staging FakeDocker).
    """
    events: list[str] = []
    docker = FakeDocker()

    async def reset() -> None:
        events.append("reset")

    async def staging_changes() -> dict[str, int] | None:
        return changes

    staging = SandboxBroker(BrokerConfig(start_timeout_s=0.5), docker=docker, reset_staging=reset,
                            staging_changes=staging_changes)
    live_broker = (SandboxBroker(BrokerConfig(role="live", app_base_url="http://simapp-live:8000",
                                              start_timeout_s=0.5), docker=FakeDocker()) if live else None)
    return create_app(SESSION, staging, live_broker), events, docker


def remote(app, role: str = "staging") -> RemoteBroker:
    return RemoteBroker("http://broker", role, transport=httpx.ASGITransport(app=app))  # type: ignore[arg-type]


def test_start_returns_a_handle_stamped_with_the_app_session_and_stop_removes_it():
    app, _, _ = build()

    async def flow():
        b = remote(app)
        handle = await b.start_tool("ignored-by-client", ToolBundle(spec=SPEC, slots=SLOTS))
        live_handle = await remote(app, "live").start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS))
        await b.stop_tool(handle)
        return handle, live_handle

    handle, live_handle = asyncio.run(flow())
    assert handle.session == SESSION and handle.tool == TOOL and handle.version == SPEC.version
    assert handle.url == f"http://{handle.container}:8080/mcp" and handle.host_url is None
    assert "-live-" in live_handle.container


def test_stop_removes_the_container_and_volume():
    app, _, docker = build()

    async def flow():
        b = remote(app)
        handle = await b.start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS))
        await b.stop_tool(handle)
        return handle

    handle = asyncio.run(flow())
    assert any(c[0] == "rm" and handle.container in c for c in docker.calls)
    assert any(c[:3] == ["volume", "rm", "-f"] and handle.volume in c for c in docker.calls)


def test_reset_and_changes_go_through_the_staging_broker():
    app, events, _ = build(changes={"customers": 2})

    async def flow():
        b = remote(app)
        await b.reset_staging("ignored")
        return await b.staging_changes("ignored")

    assert asyncio.run(flow()) == {"customers": 2}
    assert events == ["reset"]


def test_changes_are_none_when_the_staging_broker_has_no_hook():
    app, _, _ = build(changes=None)
    assert asyncio.run(remote(app).staging_changes(SESSION)) is None


def test_static_check_failure_comes_back_as_broker_error_with_findings():
    app, _, _ = build()
    bad = ToolBundle(spec=SPEC, slots={**SLOTS, "helpers": "def broken(:\n    pass"})
    with pytest.raises(BrokerError) as e:
        asyncio.run(remote(app).start_tool(SESSION, bad))
    assert e.value.code == "static_check_failed"
    assert e.value.findings and isinstance(e.value.findings[0], StaticFinding)
    assert e.value.findings[0].slot == "helpers"


def test_stop_with_a_handle_from_another_session_is_refused():
    app, _, _ = build()

    async def flow():
        b = remote(app)
        handle = await b.start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS))
        foreign = handle.model_copy(update={"session": "other0002"})
        with pytest.raises(BrokerError) as e:
            await b.stop_tool(foreign)
        return e.value.code

    assert asyncio.run(flow()) == "wrong_session"


def test_live_target_without_a_live_broker_is_no_live():
    app, _, _ = build(live=False)
    with pytest.raises(BrokerError) as e:
        asyncio.run(remote(app, "live").start_tool(SESSION, ToolBundle(spec=SPEC, slots=SLOTS)))
    assert e.value.code == "no_live"


def test_teardown_returns_what_is_left_for_the_session():
    app, _, _ = build()
    assert asyncio.run(remote(app).teardown(SESSION)) == []


def test_health_reports_the_app_session():
    app, _, _ = build()
    async def flow():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://broker") as c:
            return (await c.get("/health")).json()

    assert asyncio.run(flow()) == {"session": SESSION}


def test_sandbox_workbench_runs_tests_through_remote_brokers():
    app, _, _ = build()
    seen: list[str] = []

    async def caller(url, spec, args):
        seen.append(url)
        if isinstance(args.get("tier"), str) and args["tier"] != args["tier"].upper():
            return ToolCallResult(tool=TOOL, version=spec.version, target="staging", ok=False,
                                  error={"code": "invalid_input", "message": "upper case"})
        return ToolCallResult(tool=TOOL, version=spec.version, target="staging", ok=True,
                              data={"count": 520 if not args else 13})

    async def lister(url):
        return [ToolListing(name=TOOL, params=["state", "tier"])]

    wb = SandboxWorkbench(SESSION, remote(app, "staging"), remote(app, "live"), caller=caller, lister=lister)

    async def flow():
        await wb.write_spec(SPEC)
        for slot, code in SLOTS.items():
            assert (await wb.write_slot(TOOL, slot, code)).ok
        await wb.write_tests(TOOL, GOOD_CASES)
        report = await wb.run_tests(TOOL)
        assert await wb.close() == []
        return report

    report = asyncio.run(flow())
    assert report.tool == TOOL and report.version == SPEC.version and report.static_ok
    assert seen and all(url.startswith("http://") for url in seen)


def test_cli_writes_through_the_session_broker_and_saves_a_registry(tmp_path, monkeypatch, capsys):
    import json

    import agentos.__main__ as cli
    from agentos.llm import FakeLLM, LLMResult
    from agentos.registry import Registry
    from tests.agentos.test_write import OBJECTIVE, PROBE, PublicProbe, build_actions

    app, resets, _ = build(changes={})
    actions = [
        *build_actions(),
        {"type": "register_tool", "tool": "refund_delayed"},
        {"type": "call_tool", "tool": "refund_delayed", "args": {}},
        PROBE,
        {"type": "submit", "summary": "Compensation complete", "self_check": "Checked refund records"},
    ]
    live_calls = []

    async def caller(url, spec, args):
        if "-live-" in url:
            live_calls.append(url)
        return ToolCallResult(tool=spec.tool_name, version=spec.version, target="staging",
                              ok=True, data={"refunded": 2})

    async def lister(url):
        return [ToolListing(name="refund_delayed", params=[])]

    def workbench(session, staging, live, **options):
        return SandboxWorkbench(session, staging, live, caller=caller, lister=lister, **options)

    monkeypatch.setenv("AGENTOS_BROKER_URL", "http://broker")
    monkeypatch.setenv("AGENTOS_SESSION", SESSION)
    monkeypatch.setattr(cli, "RemoteBroker", lambda url, role="staging": remote(app, role))
    monkeypatch.setattr(cli, "SandboxWorkbench", workbench)
    monkeypatch.setattr(cli, "ShopProbe", lambda *_: PublicProbe())
    monkeypatch.setattr(cli, "LLMClient", lambda *_, **__: FakeLLM(
        LLMResult(text=json.dumps(action), model="script", completion_tokens=1) for action in actions
    ))
    monkeypatch.setattr("sys.argv", ["agentos", "run", "--objective", OBJECTIVE.id,
                                   "--docs", "fake", "--log-dir", str(tmp_path)])
    assert cli.main() == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "submitted"
    assert len(live_calls) == 1 and resets
    path = Path(summary["registry"])
    assert path.parent == tmp_path
    assert Registry(path).lifecycle("refund_delayed", "0.1.0") == "REGISTERED"
