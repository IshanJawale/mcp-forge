"""FactorySim in its own container, driven through SimEnv (AGENTOS_RUN_DOCKER=1)."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from agentos.env import SimEnv, snapshot_hash
from factorysim import API_KEY, fresh_snapshot
from hidden.factorysim.objectives import verify
from tests.factorysim.conftest import M2_OVERHEAT

ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.getenv("AGENTOS_FACTORYSIM_IMAGE", "agentos/factorysim:dev")
docker = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def container() -> Iterator[tuple[str, str]]:
    subprocess.run(["docker", "build", "-q", "-f", "docker/factorysim.Dockerfile", "-t", IMAGE, "."],
                   cwd=ROOT, check=True, capture_output=True, timeout=900)
    name, public, admin = f"factorysim-test-{uuid4().hex[:8]}", free_port(), free_port()
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{public}:8000",
                    "-p", f"127.0.0.1:{admin}:9000", IMAGE], check=True, capture_output=True, timeout=60)
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{public}/health", timeout=2)  # noqa: S310
                break
            except OSError:
                assert time.monotonic() < deadline, subprocess.run(["docker", "logs", name], capture_output=True,
                                                                  text=True).stdout
                time.sleep(0.5)
        yield f"http://127.0.0.1:{public}", f"http://127.0.0.1:{admin}"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)


@pytest.mark.docker
@docker
def test_container_serves_the_contract_through_simenv(container):
    public, admin = container
    scenario = M2_OVERHEAT

    async def flow():
        async with SimEnv(public, admin, os.environ.get("SIMAPP_ADMIN_TOKEN", "admin-dev-token"),
                          verifier=verify) as env:
            assert (await env.health())["app"] == "factorysim"
            reset = await env.reset(seed=42, version="v1")
            assert reset.row_counts["machines"] == 6
            assert (await env.config())["role"] == "live"
            # a clean start for FactorySim: the fresh-state hash is computed with factorysim.fresh_snapshot
            await _post(env, "/admin/scenario", {"scenario": scenario})
            await env.reset(seed=42)
            assert snapshot_hash(await env.snapshot()) == snapshot_hash(fresh_snapshot(42, scenario))
            stats = await env.stats()
            assert stats.request_seq == 0 and not any(stats.stats.values())

            ok = await env.probe_get("/v1/factory/metrics", headers={"X-API-Key": API_KEY})
            assert ok.status == 200 and ok.body["failed_machines"] == 1
            assert (await env.probe_get("/v1/factory/metrics")).status == 401
            assert (await env.stats()).request_seq == 2

            await env.begin()
            return await env.verify("factorysim-recover-m2-overheat")

    result = asyncio.run(flow())
    assert not result.success  # nothing was done yet, so the recovery objective is not met


async def _post(env: SimEnv, path: str, body: dict) -> dict:
    return await env._admin_call("POST", path, json=body)  # noqa: SLF001  (test-only admin helper)
