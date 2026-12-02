"""Solvability and verifier tests: every objective is solvable through the public API, the
hidden verifier accepts the reference solution, and rejects no-ops and naive solutions."""

from __future__ import annotations

import pytest

from hidden.shopsim import objectives as O
from hidden.shopsim.reference.client import RefClient
from hidden.shopsim.reference.solutions import (
    SOLUTIONS,
    delay_compensation,
    naive_delay_compensation_first_page,
    naive_late_pune_march_utc,
)
from simapp.objectives import load_objectives
from tests.simapp.conftest import API_KEY


def _run(make_app, solution, version: str = "v1", use_idempotency: bool = True, **cfg):
    state, client = make_app(**cfg)
    if version == "v2":
        state.config = state.config.model_copy(update={"version": "v2"})
    before = state.snapshot()
    answer = solution(RefClient(client, API_KEY, version=version, use_idempotency=use_idempotency))
    return before, state.snapshot(), answer, state


def test_every_public_objective_has_a_verifier_and_solution():
    public = load_objectives("shopsim")
    assert set(public) == set(O.objectives()) == set(SOLUTIONS)


@pytest.mark.parametrize("objective_id", sorted(SOLUTIONS))
def test_reference_solution_passes(make_app, objective_id):
    before, after, answer, _ = _run(make_app, SOLUTIONS[objective_id])
    result = O.verify(objective_id, before, after, answer)
    assert result.success, result.summary()


@pytest.mark.parametrize("objective_id", sorted(SOLUTIONS))
def test_noop_fails(make_app, objective_id):
    state, _ = make_app()
    snap = state.snapshot()
    kind = load_objectives("shopsim")[objective_id]["kind"]
    answer = None if kind == "action" else ([] if objective_id == "shopsim-late-pune-march" else None)
    assert not O.verify(objective_id, snap, snap, answer).success


def test_expected_sets_are_non_trivial(make_app):
    state, _ = make_app()
    s = state.snapshot()
    assert len(O.expected_late_pune_march(s)) >= 5
    assert len(O.expected_delay_compensation(s)) >= 8
    cancel, ticket, _ = O.expected_recall(s)
    assert len(cancel) >= 6 and len(ticket) >= 10
    escalate, held = O.expected_escalation(s)
    assert len(escalate) >= 5 and len(held) >= 2
    rebalance, _, _ = O.expected_rebalance(s)
    assert len(rebalance) >= 10
    approve, reject = O.expected_damaged_returns(s)
    assert len(approve) >= 5 and len(reject) >= 4


def test_naive_utc_shipping_city_answer_fails(make_app):
    before, after, answer, _ = _run(make_app, naive_late_pune_march_utc)
    assert not O.verify("shopsim-late-pune-march", before, after, answer).success


def test_naive_first_page_compensation_fails(make_app):
    before, after, answer, _ = _run(make_app, naive_delay_compensation_first_page)
    assert not O.verify("shopsim-delay-compensation", before, after, answer).success


def test_retrying_without_idempotency_creates_duplicates_and_fails(make_app):
    before, after, answer, state = _run(make_app, delay_compensation, use_idempotency=False, flaky_commit_every=3)
    assert state.stats["flaky_503"] >= 1
    result = O.verify("shopsim-delay-compensation", before, after, answer)
    assert not result.success


def test_reference_solution_works_after_v2_switch(make_app):
    before, after, answer, _ = _run(make_app, delay_compensation, version="v2")
    result = O.verify("shopsim-delay-compensation", before, after, answer)
    assert result.success, result.summary()


def test_traps_actually_fire_during_reference_run(make_app):
    _, _, _, state = _run(make_app, delay_compensation)
    assert state.stats["expired_token_hits"] >= 1
    assert state.stats["flaky_503"] >= 1
