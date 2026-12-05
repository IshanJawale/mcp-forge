"""Tests for FakeEnvManager (PLAN §17.2): lifecycle, rules, error codes, fail_on, logs, copies, order."""

from __future__ import annotations

import asyncio

import pytest

from agentos.env import EnvError, EnvManager, FakeEnvManager
from agentos.env.manager import AgentRequest, AppRequest


def run(coro):  # noqa: ANN001, ANN201 - tiny helper, the repo has no pytest-asyncio
    return asyncio.run(coro)


def test_fake_is_env_manager() -> None:
    assert isinstance(FakeEnvManager(), EnvManager)


def test_happy_path_launch_to_teardown() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        st = await mgr.launch_app(AppRequest(seed=7))
        assert st.state == "APP_READY"
        assert st.clean_start is True
        assert st.app.seed == 7
        assert st.networks == ["agentos_sim_fake0001", "agentos_ctrl_fake0001"]
        assert [(c.name, c.role, c.running, c.healthy) for c in st.containers] == [
            ("agentos-fake0001-simapp-live", "simapp-live", True, True),
            ("agentos-fake0001-simapp-staging", "simapp-staging", True, True),
        ]
        assert st.row_counts == {"customers": 520, "orders": 2400}

        st = await mgr.launch_agent("fake0001", AgentRequest(model="builder-small", config="FSD-S"))
        assert st.state == "AGENT_READY"
        assert st.agent is not None and st.agent.config == "FSD-S"
        harness = [c for c in st.containers if c.role == "harness"]
        assert len(harness) == 1
        assert harness[0].name == "agentos-fake0001-harness"
        assert harness[0].running is True and harness[0].healthy is None

        assert mgr.mark("fake0001", "RUNNING").state == "RUNNING"
        assert mgr.mark("fake0001", "SUBMITTED").state == "SUBMITTED"
        assert mgr.mark("fake0001", "VERIFIED").state == "VERIFIED"

        assert await mgr.teardown("fake0001") == []
        st = await mgr.status("fake0001")
        assert st.state == "TORN_DOWN"
        assert st.containers == [] and st.networks == []

    run(scenario())


def test_ids_are_deterministic() -> None:
    async def scenario() -> list[str]:
        mgr = FakeEnvManager()
        return [(await mgr.launch_app(AppRequest())).env_id for _ in range(3)]

    assert run(scenario()) == ["fake0001", "fake0002", "fake0003"]
    assert run(scenario()) == ["fake0001", "fake0002", "fake0003"]


def test_launch_agent_only_from_app_ready() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest())
        await mgr.launch_agent("fake0001", AgentRequest())
        with pytest.raises(EnvError) as exc:
            await mgr.launch_agent("fake0001", AgentRequest())
        assert exc.value.code == "bad_state"
        assert "AGENT_READY" in exc.value.message

    run(scenario())


def test_unknown_env_errors() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        for call in (
            mgr.status("nope"),
            mgr.logs("nope", "simapp-live"),
            mgr.launch_agent("nope", AgentRequest()),
            mgr.set_version("nope", "v2"),
        ):
            with pytest.raises(EnvError) as exc:
                await call
            assert exc.value.code == "unknown_env"
        with pytest.raises(EnvError) as exc:
            mgr.mark("nope", "RUNNING")
        assert exc.value.code == "unknown_env"

    run(scenario())


def test_mark_rejects_disallowed_transition() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest())
        with pytest.raises(EnvError) as exc:
            mgr.mark("fake0001", "VERIFIED")
        assert exc.value.code == "bad_transition"
        assert "APP_READY → VERIFIED" in exc.value.message

    run(scenario())


def test_set_version_validates_and_updates() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest())
        st = await mgr.set_version("fake0001", "v2")
        assert st.app.version == "v2"
        with pytest.raises(EnvError) as exc:
            await mgr.set_version("fake0001", "v9")  # type: ignore[arg-type]
        assert exc.value.code == "bad_version"

    run(scenario())


def test_logs_tail_and_missing_container() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest(seed=42))
        lines = await mgr.logs("fake0001", "simapp-live")
        assert lines == [
            "ShopSim v1 (live, seed 42): API :8000, admin :9000",
            "GET /health 200",
        ]
        assert await mgr.logs("fake0001", "simapp-live", tail=1) == ["GET /health 200"]
        with pytest.raises(EnvError) as exc:
            await mgr.logs("fake0001", "harness")  # no harness until launch_agent
        assert exc.value.code == "no_container"

        await mgr.launch_agent("fake0001", AgentRequest(model="builder-small", config="FSD-S"))
        assert await mgr.logs("fake0001", "harness") == ["harness ready", "model builder-small config FSD-S"]

    run(scenario())


def test_torn_down_rules() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest())
        await mgr.teardown("fake0001")
        assert (await mgr.status("fake0001")).state == "TORN_DOWN"
        assert await mgr.teardown("fake0001") == []  # second teardown is fine
        for call in (
            mgr.logs("fake0001", "simapp-live"),
            mgr.launch_agent("fake0001", AgentRequest()),
            mgr.set_version("fake0001", "v2"),
        ):
            with pytest.raises(EnvError) as exc:
                await call
            assert exc.value.code == "torn_down"
        with pytest.raises(EnvError) as exc:
            mgr.mark("fake0001", "RUNNING")
        assert exc.value.code == "torn_down"
        assert [s.env_id for s in await mgr.list()] == ["fake0001"]

    run(scenario())


def test_fail_on_launch_app_sets_error_state() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager(fail_on="launch_app")
        st = await mgr.launch_app(AppRequest())
        assert st.state == "ERROR"
        assert st.error == "launch_app: simulated failure"
        assert st.containers == []
        assert (await mgr.status(st.env_id)).state == "ERROR"

    run(scenario())


def test_fail_on_launch_agent_sets_error_state() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager(fail_on="launch_agent")
        await mgr.launch_app(AppRequest())
        st = await mgr.launch_agent("fake0001", AgentRequest())
        assert st.state == "ERROR"
        assert st.error == "launch_agent: simulated failure"
        assert all(c.role != "harness" for c in st.containers)

    run(scenario())


def test_fail_on_rejects_unknown_step() -> None:
    with pytest.raises(ValueError):
        FakeEnvManager(fail_on="teardown")


def test_status_returns_copies() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest())
        st = await mgr.status("fake0001")
        st.state = "TORN_DOWN"
        st.containers.clear()
        st.app.version = "v2"
        fresh = await mgr.status("fake0001")
        assert fresh.state == "APP_READY"
        assert len(fresh.containers) == 2
        assert fresh.app.version == "v1"

    run(scenario())


def test_list_is_in_creation_order() -> None:
    async def scenario() -> None:
        mgr = FakeEnvManager()
        await mgr.launch_app(AppRequest(seed=1))
        await mgr.launch_app(AppRequest(seed=2))
        await mgr.launch_app(AppRequest(seed=3))
        envs = await mgr.list()
        assert [e.env_id for e in envs] == ["fake0001", "fake0002", "fake0003"]
        assert [e.app.seed for e in envs] == [1, 2, 3]

    run(scenario())
