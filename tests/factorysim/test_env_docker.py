"""FactorySim through the real Env Manager and Tool Factory (PLAN §17.5).

In a fresh per-session environment launched with the objective's fault scenario: clean start holds, the hidden
reference recovery tool goes through the SandboxWorkbench (checks, its cases on staging in the sandbox,
register), one live call, the plant settles, and the hidden verifier passes. The same path a model's tool takes.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from agentos.apps import find_objective
from agentos.builder.sandboxed import SandboxWorkbench
from agentos.builder.static_checks import check_slot
from agentos.builder.template import check
from agentos.env import DockerEnvManager
from agentos.env.manager import AppRequest
from agentos.schemas.tools import TestCase
from hidden.factorysim import objectives as O
from hidden.factorysim.tools import REFERENCE

docker_only = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


@pytest.mark.parametrize("objective", sorted(REFERENCE))
def test_reference_tool_is_well_formed(objective):
    ref = REFERENCE[objective]
    _, findings = check(ref.spec, ref.slots, check_slot)
    assert findings == []
    assert len(ref.cases) >= 3


async def solve(objective: str):
    ref = REFERENCE[objective]
    app, entry = find_objective(objective)
    mgr = DockerEnvManager()
    status = await mgr.launch_app(AppRequest(app=app, scenario=entry["scenario"]))
    assert status.state == "APP_READY", status.error
    try:
        env_id = status.env_id
        wb = SandboxWorkbench(env_id, mgr.broker(env_id, "staging", expose_on_host=True),
                              mgr.broker(env_id, "live", expose_on_host=True), via_host=True)
        await wb.write_spec(ref.spec)
        for slot, code in ((s, c) for s, c in ref.slots.items() if c.strip()):  # empty slots stay unwritten
            assert (await wb.write_slot(ref.spec.tool_name, slot, code)).ok  # type: ignore[arg-type]
        await wb.write_tests(ref.spec.tool_name, [TestCase.model_validate(c) for c in ref.cases])
        report = await wb.run_tests(ref.spec.tool_name)
        if not report.passed:
            return report, None, None
        await wb.register(ref.spec.tool_name)
        live = mgr.simenv(env_id, "live")
        await live.begin()
        result = await wb.call_tool(ref.spec.tool_name, ref.live_args, target="live")
        live._verifier = O.verify  # the control plane injects hidden's verifier
        verdict = await live.verify(objective, settle_ticks=int(entry.get("settle_ticks", 0)))
        return report, result, verdict
    finally:
        assert await mgr.teardown(status.env_id) == []


@pytest.mark.docker
@docker_only
@pytest.mark.parametrize("objective", sorted(REFERENCE))
def test_reference_recovery_solves_its_objective_in_a_session(objective):
    report, result, verdict = asyncio.run(solve(objective))
    assert report.passed, report.summary()
    assert result is not None and result.ok, result
    assert verdict is not None and verdict.success, verdict.summary()
