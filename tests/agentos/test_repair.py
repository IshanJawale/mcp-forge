"""Repair mechanics (TEAM.md I9, PLAN §13.6-13.7): scripted repair sequences.

Unit tests script the reports through FakeWorkbench (same ToolLedger as the real one). The `docker`
test runs the M2 shape for real with SandboxWorkbench: a broken tool fails on staging, one slot
patch repairs it, it is registered and answers on live; a later broken edit doesn't touch live.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from agentos.builder import (
    MAX_REPAIRS,
    FakeWorkbench,
    WorkbenchError,
    fail_report,
    pass_report,
    static_fail_report,
)
from agentos.builder.sandboxed import SandboxWorkbench
from agentos.sandbox import BrokerConfig, SandboxBroker
from agentos.schemas.tools import TestCase, ToolCallResult, ToolError
from hidden.shopsim.tools import BROKEN, CASES, KNOWN_GOOD, REQUEST

SPEC, SLOTS = KNOWN_GOOD["count_customers"]
TOOL = "count_customers"
GOOD_CASES = [TestCase.model_validate(c) for c in CASES[TOOL]]


def run(coro):
    return asyncio.run(coro)


async def build(wb, body: str = "v1"):
    await wb.write_spec(SPEC)
    await wb.write_slot(TOOL, "tool_body", body)
    await wb.write_tests(TOOL, GOOD_CASES)
    return await wb.run_tests(TOOL)


def test_a_scripted_repair_sequence_bumps_patch_versions_and_keeps_history():
    wb = FakeWorkbench(test_reports={TOOL: [fail_report("all_customers_paginated", "expected count == 520, got 50"),
                                            static_fail_report("syntax", "invalid syntax", "request_logic"),
                                            pass_report()]})

    async def flow():
        assert not (await build(wb)).passed
        await wb.write_slot(TOOL, "request_logic", "follow next_cursor")  # repair 1 → 0.1.1
        await wb.write_slot(TOOL, "helpers", "def h():\n    return 1")    # same repair, no second bump
        assert not (await wb.run_tests(TOOL)).static_ok
        await wb.write_slot(TOOL, "request_logic", "fixed")                # repair 2 → 0.1.2
        assert (await wb.run_tests(TOOL)).passed
        return await wb.register(TOOL)

    reg = run(flow())
    assert reg.version == "0.1.2"
    history = wb.history(TOOL)
    assert [(a.version, a.kind, a.slots_changed, a.passed, a.failing) for a in history] == [
        ("0.1.0", "build", ["tool_body"], False, ["all_customers_paginated"]),
        ("0.1.1", "repair", ["helpers", "request_logic"], False, ["syntax"]),
        ("0.1.2", "repair", ["request_logic"], True, []),
    ]
    assert "expected count == 520, got 50" in history[0].summary
    st = wb.state(TOOL)
    assert st.repairs == 2 and st.frozen and st.lifecycle == "REGISTERED"


def test_repair_limit_then_respec_reopens_spec_and_tests():
    wb = FakeWorkbench(test_reports={TOOL: [fail_report("a", "still wrong")]})

    async def flow():
        await build(wb)
        for i in range(MAX_REPAIRS):
            await wb.write_slot(TOOL, "tool_body", f"repair {i}")
            await wb.run_tests(TOOL)
        with pytest.raises(WorkbenchError) as e:
            await wb.write_slot(TOOL, "tool_body", "one more")
        assert e.value.code == "repair_limit" and "respec" in e.value.message
        st = await wb.write_spec(SPEC, respec=True)  # the controller's call
        await wb.write_tests(TOOL, GOOD_CASES)       # tests can be rewritten for the new spec
        await wb.write_slot(TOOL, "tool_body", "new approach")
        await wb.run_tests(TOOL)
        await wb.write_slot(TOOL, "tool_body", "repairs are allowed again")
        return st

    st = run(flow())
    assert st.version == "0.2.0" and not st.frozen
    history = wb.history(TOOL)
    assert len(history) == 1 + MAX_REPAIRS + 1 and history[-1].kind == "respec" and history[-1].version == "0.2.0"
    assert wb.state(TOOL).version == "0.2.1" and wb.state(TOOL).repairs == MAX_REPAIRS + 1


def test_an_edit_after_a_passing_run_is_a_new_untested_version_and_live_keeps_the_registered_one():
    wb = FakeWorkbench()

    async def flow():
        await build(wb, "good")
        await wb.register(TOOL)
        check = await wb.write_slot(TOOL, "tool_body", "tweak")
        assert check.version == "0.1.1"
        with pytest.raises(WorkbenchError) as e:
            await wb.register(TOOL)
        assert e.value.code == "not_tested"
        return await wb.call_tool(TOOL, {}, target="live"), await wb.call_tool(TOOL, {}, target="staging")

    live, staging = run(flow())
    assert (live.version, staging.version) == ("0.1.0", "0.1.1")
    assert wb.ledger.record(TOOL, "0.1.0").slots == {"tool_body": "good"}   # what live runs
    assert wb.ledger.record(TOOL, "0.1.1").slots == {"tool_body": "tweak"}  # current, untested
    assert wb.state(TOOL).repairs == 0 and wb.state(TOOL).lifecycle == "TESTED"


def test_a_fix_after_the_app_changed_bumps_the_minor_version():
    wb = FakeWorkbench(test_reports={TOOL: [pass_report(), fail_report("a", "401 on v2")]})

    async def flow():
        await build(wb)
        await wb.register(TOOL)
        await wb.run_tests(TOOL)  # app moved to v2: the same version now fails
        wb.ledger.mark_app_changed(TOOL)
        return await wb.write_slot(TOOL, "auth_logic", "v2 token flow")

    assert run(flow()).version == "0.2.0"
    assert wb.history(TOOL)[-1].kind == "build" and wb.state(TOOL).repairs == 1


# ---------------------------------------------------------------------- SandboxWorkbench with a fake Docker
class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, args, timeout=60.0):
        self.calls.append(args)
        return {"inspect": (0, "true\n", ""), "port": (0, "127.0.0.1:50123\n", "")}.get(args[0], (0, "", ""))


def fake_workbench():
    seen: list[tuple[str, str]] = []

    async def caller(url, spec, args):
        seen.append((url, spec.version))
        if isinstance(args.get("tier"), str) and args["tier"] != args["tier"].upper():
            return ToolCallResult(tool=TOOL, version=spec.version, target="staging", ok=False,
                                  error=ToolError(code="invalid_input", message="upper case"))
        return ToolCallResult(tool=TOOL, version=spec.version, target="staging", ok=True,
                              data={"count": 520 if not args else 13})

    async def lister(url):
        from agentos.mcp_client import ToolListing
        return [ToolListing(name=TOOL, params=["state", "tier"])]

    async def nothing():
        return None

    staging = SandboxBroker(BrokerConfig(start_timeout_s=0.5), docker=FakeDocker(), reset_staging=nothing)
    live = SandboxBroker(BrokerConfig(role="live", app_base_url="http://simapp-live:8000", start_timeout_s=0.5),
                         docker=FakeDocker())
    return SandboxWorkbench("unit0001", staging, live, caller=caller, lister=lister), seen


def test_sandbox_workbench_rechecks_slots_and_routes_calls_by_target():
    wb, seen = fake_workbench()

    async def flow():
        await wb.write_spec(SPEC)
        bad = await wb.write_slot(TOOL, "helpers", "def broken(:\n    pass")
        assert not bad.ok and bad.findings[0].slot == "helpers"
        other = await wb.write_slot(TOOL, "auth_logic", SLOTS["auth_logic"])
        assert not other.ok and other.findings[0].slot == "helpers"  # reported until it is fixed
        assert (await wb.write_slot(TOOL, "helpers", "def h():\n    return 1")).ok
        for slot, code in SLOTS.items():
            assert (await wb.write_slot(TOOL, slot, code)).ok
        await wb.write_tests(TOOL, GOOD_CASES)
        report = await wb.run_tests(TOOL)
        await wb.register(TOOL)
        await wb.write_slot(TOOL, "tool_body", 'return {"count": 0}')  # 0.1.1, untested
        await wb.call_tool(TOOL, {"tier": "PLATINUM"}, target="live")
        await wb.call_tool(TOOL, {"tier": "PLATINUM"}, target="staging")
        return report

    report = run(flow())
    assert report.version == "0.1.0" and report.tool == TOOL
    assert [v for _, v in seen[-2:]] == ["0.1.0", "0.1.1"]  # live runs the registered version
    live_runs = [c for c in wb._brokers["live"]._docker.calls if c[0] == "run"]  # type: ignore[union-attr]
    assert any("APP_BASE_URL=http://simapp-live:8000" in c for c in live_runs)
    assert all("-staging-" not in " ".join(c) for c in live_runs)


def test_workbench_rejects_swapped_brokers():
    with pytest.raises(ValueError):
        SandboxWorkbench("unit0001", SandboxBroker(BrokerConfig(role="live")))


# ---------------------------------------------------------------------- Docker: the M2 shape for real
docker_only = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")


@pytest.mark.docker
@docker_only
def test_broken_tool_is_repaired_registered_and_answers_on_live():
    from agentos.env import SimEnv, StagingHooks

    image = os.getenv("AGENTOS_SANDBOX_IMAGE", "agentos/sandbox:dev")
    broken = {**SLOTS, **BROKEN["no_pagination"][0]}

    async def flow():
        async with SimEnv.local("staging") as env:
            hooks = StagingHooks(env)
            staging = SandboxBroker(BrokerConfig(image=image, expose_on_host=True), reset_staging=hooks.reset,
                                    staging_changes=hooks.changes)
            live = SandboxBroker(BrokerConfig(role="live", app_base_url="http://simapp-live:8000", image=image,
                                              expose_on_host=True))
            wb = SandboxWorkbench("repair" + os.urandom(3).hex(), staging, live, via_host=True)
            try:
                await wb.write_spec(SPEC)
                for slot, code in broken.items():
                    assert (await wb.write_slot(TOOL, slot, code)).ok
                await wb.write_tests(TOOL, GOOD_CASES)
                first = await wb.run_tests(TOOL)
                patch = await wb.write_slot(TOOL, "request_logic", REQUEST)  # the Debugger's fix
                second = await wb.run_tests(TOOL)
                reg = await wb.register(TOOL)
                answer = await wb.call_tool(TOOL, {"tier": "PLATINUM", "state": "MH"}, target="live")
                await wb.write_slot(TOOL, "tool_body", 'return [1]')  # a bad edit after registration
                still = await wb.call_tool(TOOL, {"tier": "PLATINUM", "state": "MH"}, target="live")
                edited = await wb.call_tool(TOOL, {"tier": "PLATINUM", "state": "MH"}, target="staging")
                return first, patch, second, reg, answer, still, edited, wb.history(TOOL)
            finally:
                assert await wb.close() == []

    first, patch, second, reg, answer, still, edited, history = run(flow())
    assert not first.passed and "FAIL all_customers_paginated: expected count == 520, got 50" in first.summary()
    assert patch.version == "0.1.1" and second.passed and reg.version == "0.1.1"
    assert answer.ok and answer.target == "live" and answer.data == {"count": 13} and answer.version == "0.1.1"
    assert still.ok and still.version == "0.1.1"                      # live keeps the registered version
    assert not edited.ok and edited.error.code == "bad_result" and edited.version == "0.1.2"
    assert [(a.version, a.kind, a.passed) for a in history] == [("0.1.0", "build", False), ("0.1.1", "repair", True)]
