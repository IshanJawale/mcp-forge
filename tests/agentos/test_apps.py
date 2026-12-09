"""App-awareness (PLAN §17.5): one harness, Env Manager and verifier wiring for ShopSim and FactorySim."""

from __future__ import annotations

import asyncio

import httpx
import pytest

import factorysim
from agentos.apps import APPS, app_profile, find_objective, load_objectives
from agentos.env.simenv import SimEnv
from agentos.harness.factory_probe import FactoryProbe
from agentos.harness.shop_probe import ProbeError
from agentos.rag.hybrid import HybridDocs
from factorysim.admin import create_admin_app
from factorysim.config import FactoryConfig
from factorysim.server import create_app
from factorysim.state import FactoryState
from simapp.verifier import VerifierResult
from tests.agentos.test_hybrid_docs import HashEmbedder

TOKEN = "t"
M2 = [{"action": "fault", "machine_id": "M2-REFLOW-A", "mode": "overheat", "at_tick": 0},
      {"action": "tick", "steps": 12}]


def test_the_app_table_matches_each_app():
    assert app_profile("factorysim").api_key == factorysim.API_KEY
    for profile in APPS.values():
        assert profile.docs_dir.is_dir() and any(profile.docs_dir.glob("*.md"))
        assert "hidden" not in profile.docs_dir.parts and "hidden" not in profile.objectives_file.parts
    with pytest.raises(ValueError):
        app_profile("nope")


def test_objectives_resolve_to_their_app():
    assert find_objective("shopsim-platinum-maharashtra")[0] == "shopsim"
    app, entry = find_objective("factorysim-recover-m2-overheat")
    assert app == "factorysim" and entry["kind"] == "action" and entry["settle_ticks"] > 0
    assert set(load_objectives("factorysim")).isdisjoint(load_objectives("shopsim"))


def test_factory_probe_is_get_only_on_public_resources():
    assert FactoryProbe.resource("/machines") == "/v1/factory/machines"
    assert FactoryProbe.resource("/v1/factory/batches") == "/v1/factory/batches"
    for bad in ("/admin/snapshot", "/sim/tick", "/v1", "machines", "/../admin"):
        with pytest.raises(ProbeError):
            FactoryProbe.resource(bad)


def plant(scenario=None):
    state = FactoryState(FactoryConfig(seed=42, scenario=scenario or []))
    return SimEnv("http://app", "http://admin", TOKEN,
                  public_transport=httpx.ASGITransport(create_app(state)),
                  admin_transport=httpx.ASGITransport(create_admin_app(state, TOKEN)))


def test_factory_probe_reads_the_public_api():
    state = FactoryState(FactoryConfig(seed=42, scenario=M2))

    async def go():
        async with httpx.AsyncClient(base_url="http://app", transport=httpx.ASGITransport(create_app(state))) as http:
            return await FactoryProbe(http, factorysim.API_KEY).get("/machines", {})

    seen = asyncio.run(go())
    assert seen["status"] == 200 and seen["items_on_page"] >= 6


def test_clean_start_knows_factorysim_and_its_scenario():
    async def go():
        env = plant()
        assert (await env.clean_start()).ok
        await env.set_scenario(M2)
        await env.reset()
        report = await env.clean_start()  # the expected state now includes the fault
        assert report.ok, report.problems
        await env.tick(3)
        assert not (await env.clean_start()).ok

    asyncio.run(go())


def test_verify_settles_the_plant_first():
    seen = {}

    def verifier(objective_id, before, after, answer):
        seen["ticks"] = before["tick"], after["tick"]
        return VerifierResult(objective_id=objective_id, success=True, score=1.0, checks=[])

    async def go():
        env = plant(M2)
        env._verifier = verifier
        await env.begin()
        await env.verify("factorysim-recover-m2-overheat", settle_ticks=250)  # more than one admin call

    asyncio.run(go())
    before, after = seen["ticks"]
    assert after - before == 250


def test_factorysim_docs_are_the_rag_corpus():
    docs = HybridDocs("factorysim", embedder=HashEmbedder(), vector_cache=None)
    assert {c.page for c in docs.chunks} >= {"recovery-sop.md", "idempotency.md"}
