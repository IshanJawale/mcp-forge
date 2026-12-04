"""SimEnv (TEAM.md I1, PLAN §14.1): admin wrapper, GET-only probe, clean-start proof, injected verifier.

Unit tests run ShopSim in-process (ASGI transport). The `docker` tests hit the compose services
and the sandbox image; run them with AGENTOS_RUN_DOCKER=1 after `docker compose up -d`.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from uuid import uuid4

import httpx
import pytest

from agentos.env import SimEnv, SimEnvError, expected_snapshot_hash, snapshot_hash
from agentos.events import EventBus
from hidden.shopsim.objectives import verify as shopsim_verify  # tests may see hidden/; agentos may not
from simapp.admin import create_admin_app
from simapp.api.app import create_app
from simapp.config import SimAppConfig
from simapp.state import SimState

run = asyncio.run
TOKEN = "test-admin-token"
OBJ = "shopsim-platinum-maharashtra"


def make_env(seed: int = 42, **kwargs) -> tuple[SimState, SimEnv, list]:
    state = SimState(SimAppConfig(seed=seed))
    events: list = []
    env = SimEnv("http://shopsim", "http://shopsim-admin", TOKEN, bus=EventBus(uuid4(), events.append),
                 public_transport=httpx.ASGITransport(app=create_app(state)),
                 admin_transport=httpx.ASGITransport(app=create_admin_app(state, admin_token=TOKEN)), **kwargs)
    return state, env, events


def platinum_mh(snapshot) -> int:
    return sum(1 for c in snapshot["customers"].values() if c["tier"] == "PLATINUM" and c["state"] == "MH")


def test_snapshot_hash_is_deterministic_and_seed_specific():
    a, b = SimState(SimAppConfig(seed=42)).snapshot(), SimState(SimAppConfig(seed=42)).snapshot()
    assert snapshot_hash(a) == snapshot_hash(b) == expected_snapshot_hash(42)
    assert expected_snapshot_hash(42) != expected_snapshot_hash(7)
    assert expected_snapshot_hash(42).startswith("sha256:")


def test_fresh_app_passes_the_clean_start_check():
    _, env, events = make_env()

    async def flow():
        async with env:
            assert (await env.health())["status"] == "ok"
            return await env.clean_start()

    report = run(flow())
    assert report.ok, report.problems
    assert report.snapshot_hash == report.expected_hash and report.request_seq == 0
    assert [e.type for e in events] == ["env.app_ready"] and events[0].payload["clean"] is True


def test_used_app_fails_the_check_until_reset():
    state, env, events = make_env()

    async def flow():
        async with env:
            await env.probe_get("/v1/customers")                     # one public request (401, still counted)
            state.conn.execute("UPDATE customers SET name = 'Tampered' WHERE rowid = 1")  # and a DB change
            dirty = await env.clean_start()
            reset = await env.reset()
            clean = await env.clean_start()
            return dirty, reset, clean

    dirty, reset, clean = run(flow())
    assert not dirty.ok and dirty.request_seq == 1
    assert any("database differs" in p for p in dirty.problems) and any("requests" in p for p in dirty.problems)
    assert reset.row_counts["customers"] == 520 and clean.ok
    assert [e.type for e in events] == ["env.app_ready", "env.reset", "env.app_ready"]


def test_health_probes_keep_the_app_clean():
    _, env, _ = make_env()

    async def flow():
        async with env:
            for _ in range(3):
                assert (await env.probe_get("/health")).status == 200
            return await env.clean_start()

    assert run(flow()).ok


def test_reset_with_overrides_and_version_switch():
    _, env, events = make_env()

    async def flow():
        async with env:
            r = await env.reset(seed=7, traps={"rate_limit": False})
            v = await env.set_version("v2")
            cfg = await env.config()
            clean = await env.clean_start()  # seed read from the app's config
            return r, v, cfg, clean

    r, v, cfg, clean = run(flow())
    assert r.config["seed"] == 7 and r.config["traps"]["rate_limit"] is False
    assert v == "v2" and cfg["version"] == "v2"
    assert clean.ok and clean.expected_hash == expected_snapshot_hash(7)
    assert "app.version_changed" in [e.type for e in events]


@pytest.mark.parametrize("path,kwargs,code", [
    ("/admin/snapshot", {}, "bad_path"),
    ("http://evil.example/x", {}, "bad_path"),
    ("//evil.example/x", {}, "bad_path"),
    ("v1/customers", {}, "bad_path"),
    ("/v1/refunds", {"method": "POST"}, "not_get"),
])
def test_probe_is_get_only_and_public_only(path, kwargs, code):
    _, env, _ = make_env()

    async def flow():
        async with env:
            await env.probe_get(path, **kwargs)

    with pytest.raises(SimEnvError) as e:
        run(flow())
    assert e.value.code == code


def test_wrong_admin_token_and_unreachable_admin():
    state = SimState(SimAppConfig())
    bad = SimEnv("http://s", "http://a", "wrong", admin_transport=httpx.ASGITransport(
        app=create_admin_app(state, admin_token=TOKEN)))
    with pytest.raises(SimEnvError) as e:
        run(bad.snapshot())
    assert e.value.code == "admin_auth"
    down = SimEnv("http://s", "http://127.0.0.1:9", TOKEN, timeout_s=1)
    with pytest.raises(SimEnvError) as e:
        run(down.health())
    assert e.value.code == "admin_unreachable"


def test_verify_uses_the_injected_verifier_against_the_baseline():
    _, env, events = make_env(verifier=shopsim_verify)

    async def flow():
        async with env:
            await env.begin()
            expected = platinum_mh(await env.snapshot())
            wrong = await env.verify(OBJ, answer=expected + 1)
            right = await env.verify(OBJ, answer=expected)
            return wrong, right

    wrong, right = run(flow())
    assert not wrong.success and right.success and right.score == 1.0
    assert [e.payload["success"] for e in events if e.type == "verifier.result"] == [False, True]


def test_verify_requires_a_verifier_and_a_baseline():
    _, no_verifier, _ = make_env()
    with pytest.raises(SimEnvError) as e:
        run(no_verifier.verify(OBJ, 1))
    assert e.value.code == "no_verifier"
    _, no_baseline, _ = make_env(verifier=shopsim_verify)
    with pytest.raises(SimEnvError) as e:
        run(no_baseline.verify(OBJ, 1))
    assert e.value.code == "no_baseline"


# ---------------------------------------------------------------------- Docker integration
docker = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


@pytest.mark.docker
@docker
@pytest.mark.parametrize("role", ["live", "staging"])
def test_compose_services_reset_to_a_clean_start(role):
    """Exit test (TEAM.md week 1): SimEnv.reset()/verify() work against Docker."""

    async def flow():
        async with SimEnv.local(role, verifier=shopsim_verify) as env:
            await env.reset(seed=42, version="v1")
            clean = await env.clean_start()
            await env.begin()
            answer = platinum_mh(await env.snapshot())
            return clean, await env.verify(OBJ, answer=answer)

    clean, result = run(flow())
    assert clean.ok, clean.problems
    assert result.success


SANDBOX_IMAGE = os.getenv("AGENTOS_SANDBOX_IMAGE", "agentos/sandbox:dev")
SANDBOX_FLAGS = ["--rm", "--read-only", "--tmpfs", "/tmp:size=32m", "--memory", "256m", "--cpus", "0.5",
                 "--pids-limit", "64", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]


def sandbox(*args: str, network: str = "none") -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "run", *SANDBOX_FLAGS, "--network", network, SANDBOX_IMAGE, *args],
                          capture_output=True, text=True, timeout=120)


@pytest.mark.docker
@docker
def test_sandbox_image_runs_hardened():
    """PLAN §14.2 profile: non-root, read-only root, MCP SDK present, no network."""
    probe = ("import os, socket, httpx, pydantic; from mcp.server.mcpserver import MCPServer; print(os.getuid());"
             "open('/tmp/ok','w').write('x');"
             "\ntry:\n open('/tool_write','w')\nexcept OSError: print('ro')"
             "\ntry:\n socket.create_connection(('1.1.1.1', 53), 2)\nexcept OSError: print('offline')")
    out = sandbox("python", "-c", probe)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["10001", "ro", "offline"]
