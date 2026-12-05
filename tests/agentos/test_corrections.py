"""Corrections memory (TEAM.md I3, PLAN §12.2): accepted only with matching evidence from this session.

Evidence comes from real ShopSim responses: probes go through `ShopProbe` against an in-process app
and are logged as `api.probe` events exactly as the harness logs them.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import httpx
import pytest

from agentos.events import EventBus
from agentos.harness.shop_probe import ShopProbe
from agentos.rag import CorrectionsStore, EvidenceLog, HybridDocs, check_correction
from agentos.rag.corrections import concrete_terms
from simapp.api.app import create_app
from simapp.state import SimState
from tests.agentos.test_hybrid_docs import HashEmbedder

ORDERS = "orders.md#list-orders"
TICKETS = "tickets.md#batch-update"


def probe(bus: EventBus, path: str, params: dict[str, str]):
    """One real GET against ShopSim, logged like ReadOnlyHarness._observe_probe."""
    state = SimState()

    async def get():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(state)),
                                     base_url="http://simapp-live") as client:
            return await ShopProbe(client, state.config).get(path, params)

    observation = asyncio.run(get())
    return bus.emit("api.probe", payload={"path": path, "params": params, "observation": observation})


@pytest.fixture
def session():
    log = EvidenceLog()
    bus = EventBus(uuid4(), log)
    docs = HybridDocs(embedder=HashEmbedder(), vector_cache=None, evidence=log.get)
    return bus, log, docs


@pytest.fixture
def old_filter_probe(session):
    bus, _, _ = session
    event = probe(bus, "/orders", {"min_delay_days": "5"})
    assert event.payload["observation"]["status"] == 400  # the documented name is rejected, hint lists the real one
    return event


def test_concrete_terms():
    assert concrete_terms("filter is `min_delivery_delay_days`, max 25, enum DELIVERED") == \
        {"min_delivery_delay_days", "25", "DELIVERED"}
    assert concrete_terms("the API returns HTTP 400 for this GET") == {"400"}
    assert concrete_terms("the docs are wrong") == set()


def test_doc_drift_correction_grounded_in_an_error_hint_is_accepted(session, old_filter_probe):
    _, _, docs = session
    verdict = docs.propose_correction(ORDERS, "the filter is `min_delay_days`",
                                      "the API only accepts `min_delivery_delay_days`", [f"event:{old_filter_probe.seq}"])
    assert verdict.accepted, verdict.reason
    chunk = docs.read(ORDERS)
    assert "min_delivery_delay_days" in chunk.correction and "min_delay_days" in chunk.correction
    assert ORDERS in [c.chunk_id for c in docs.search("filter orders by delay")]


@pytest.mark.parametrize("claim,observed,reason", [
    ("the filter is `min_delay_days`", "the API accepts `min_late_days`", "not found in the cited evidence: min_late_days"),
    ("the filter is `min_delay_days`", "the filter name is different", "observed must name"),
    ("the field is `warehouse_code`", "the API accepts `min_delivery_delay_days`", "claim does not match"),
    ("the filter is `min_delay_days`", "`min_delay_days` is unknown, `status` works", "restates this chunk"),
])
def test_ungrounded_or_pointless_corrections_are_rejected(session, old_filter_probe, claim, observed, reason):
    _, _, docs = session
    verdict = docs.propose_correction(ORDERS, claim, observed, [str(old_filter_probe.seq)])
    assert not verdict.accepted and reason in verdict.reason
    assert docs.read(ORDERS).correction is None


def test_evidence_must_be_real_events_of_this_session_and_of_the_right_kind(session, old_filter_probe):
    bus, _, docs = session
    note = bus.emit("note.added", payload={"text": "I think it is min_delivery_delay_days"})
    good = ("the filter is `min_delay_days`", "use `min_delivery_delay_days`")
    assert "not an event of this session" in docs.propose_correction(ORDERS, *good, ["event:99"]).reason
    assert "not an event of this session" in docs.propose_correction(ORDERS, *good, [str(uuid4())]).reason
    assert "api_probe" in docs.propose_correction(ORDERS, *good, [f"event:{note.seq}"]).reason
    assert "cite at least one" in docs.propose_correction(ORDERS, *good, []).reason
    other_session = HybridDocs(embedder=HashEmbedder(), vector_cache=None, evidence=EvidenceLog().get)
    assert not other_session.propose_correction(ORDERS, *good, [f"event:{old_filter_probe.seq}"]).accepted
    no_source = HybridDocs(embedder=HashEmbedder(), vector_cache=None)
    assert "no evidence source" in no_source.propose_correction(ORDERS, *good, ["event:1"]).reason


@pytest.mark.parametrize("ref", ["event:{seq}", "#{seq}", "{seq}", "e{seq}", "{uuid}"])
def test_evidence_reference_formats(session, old_filter_probe, ref):
    _, log, _ = session
    resolved = log.get(ref.format(seq=old_filter_probe.seq, uuid=old_filter_probe.event_id))
    assert resolved is not None and resolved.event_id == old_filter_probe.event_id


def test_passing_test_run_is_evidence_and_a_failing_one_is_not(session):
    bus, _, docs = session
    details = {"error": {"code": "batch_too_large", "details": {"max": 25}}}
    passing = bus.emit("tool.test_run", payload={"report": {"passed": 3, "total": 3}, "observations": [details]})
    failing = bus.emit("tool.test_run", payload={"report": {"passed": 1, "total": 3}, "observations": [details]})
    claim, observed = "a batch can contain up to 50 updates", "the maximum batch size is 25 (`batch_too_large`)"
    assert not docs.propose_correction(TICKETS, claim, observed, [f"event:{failing.seq}"]).accepted
    assert docs.propose_correction(TICKETS, claim, observed, [f"event:{passing.seq}"]).accepted


def test_corrections_are_per_version(session, old_filter_probe):
    _, _, docs = session
    args = ("the filter is `min_delay_days`", "use `min_delivery_delay_days`", [f"event:{old_filter_probe.seq}"])
    assert docs.propose_correction(ORDERS, *args).accepted
    docs.set_version("v2")
    assert docs.read(ORDERS).correction is None          # a v1 fix may be wrong on v2
    docs.set_version("v1")
    assert docs.read(ORDERS).correction is not None


def test_reset_and_opt_in_carry_over(session, old_filter_probe):
    _, log, docs = session
    assert docs.propose_correction(ORDERS, "the filter is `min_delay_days`", "use `min_delivery_delay_days`",
                                   [f"event:{old_filter_probe.seq}"]).accepted
    saved = docs.corrections.export()

    shared = CorrectionsStore()
    shared.load(saved)                                   # reuse experiment: carry-over named in the config
    next_objective = HybridDocs(embedder=HashEmbedder(), vector_cache=None, evidence=log.get, store=shared)
    assert next_objective.read(ORDERS).correction is not None
    fresh_trial = HybridDocs(embedder=HashEmbedder(), vector_cache=None, evidence=log.get)
    assert fresh_trial.read(ORDERS).correction is None   # independent trials start empty

    docs.reset_corrections()
    assert docs.read(ORDERS).correction is None and docs.corrections.export() == []


def test_check_is_deterministic(session, old_filter_probe):
    _, log, docs = session
    args = (docs.read(ORDERS).text, "the filter is `min_delay_days`", "use `min_delivery_delay_days`",
            [f"event:{old_filter_probe.seq}"], log.get)
    assert {check_correction(*args) for _ in range(5)} == {(True, "evidence confirmed")}
