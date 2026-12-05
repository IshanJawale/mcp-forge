"""Hidden reference tools (TEAM.md I11): every ShopSim objective is solvable through the Tool Factory.

For each objective, in a fresh per-session environment: the reference tool goes through the real
SandboxWorkbench (render + checks, reference test cases on staging in the sandbox, register) and one
live call; the hidden verifier must then pass. This proves the template, broker, runner and repair
machinery can express a tool for every trap, and the cases become the hidden "tool validity" set.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from agentos.builder.sandboxed import SandboxWorkbench
from agentos.builder.static_checks import check_slot
from agentos.builder.template import check
from agentos.env import DockerEnvManager
from agentos.env.manager import AppRequest
from agentos.schemas.tools import TestCase
from hidden.shopsim import objectives as O
from hidden.shopsim.tools import REFERENCE

docker_only = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


def test_every_objective_has_a_reference_tool():
    assert set(REFERENCE) == set(O.objectives())


@pytest.mark.parametrize("objective", sorted(REFERENCE))
def test_reference_tool_is_well_formed(objective):
    ref = REFERENCE[objective]
    assert ref.objective == objective
    _, findings = check(ref.spec, ref.slots, check_slot)
    assert findings == []
    cases = [TestCase.model_validate(c) for c in ref.cases]
    assert len(cases) >= 3 and len({c.name for c in cases}) == len(cases)
    assert (ref.answer_key is not None) == (O.objectives()[objective].kind == "answer")


async def solve(objective: str):
    ref = REFERENCE[objective]
    mgr = DockerEnvManager()
    status = await mgr.launch_app(AppRequest())
    assert status.state == "APP_READY", status.error
    try:
        env_id = status.env_id
        wb = SandboxWorkbench(env_id, mgr.broker(env_id, "staging", expose_on_host=True),
                              mgr.broker(env_id, "live", expose_on_host=True), via_host=True)
        await wb.write_spec(ref.spec)
        for slot, code in ref.slots.items():
            check_ = await wb.write_slot(ref.spec.tool_name, slot, code)  # type: ignore[arg-type]
            assert check_.ok, check_.findings
        await wb.write_tests(ref.spec.tool_name, [TestCase.model_validate(c) for c in ref.cases])
        report = await wb.run_tests(ref.spec.tool_name)
        if not report.passed:
            return report, None, None
        await wb.register(ref.spec.tool_name)
        live = mgr.simenv(env_id, "live")
        before = await live.snapshot()
        result = await wb.call_tool(ref.spec.tool_name, ref.live_args, target="live")
        after = await live.snapshot()
        answer = result.data.get(ref.answer_key) if (result.ok and ref.answer_key and isinstance(result.data, dict)) \
            else None
        return report, result, O.verify(objective, before, after, answer)
    finally:
        assert await mgr.teardown(status.env_id) == []


@pytest.mark.docker
@docker_only
@pytest.mark.parametrize("objective", sorted(REFERENCE))
def test_reference_tool_solves_its_objective_through_the_tool_factory(objective):
    report, result, verdict = asyncio.run(solve(objective))
    assert report.passed, report.summary()
    assert result is not None and result.ok, result
    assert verdict is not None and verdict.success, verdict
