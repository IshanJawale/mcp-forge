"""SandboxWorkbench: the real, Docker-backed Workbench (PLAN §13, TEAM.md I9).

Same contract and rules as FakeWorkbench (both use ToolLedger); the difference is that the work is real:

- `write_slot` renders the template and re-checks it (I4, plus the S13 `checker` hook);
- `run_tests` runs the tests-as-data suite in the sandbox against staging (I7), through the
  staging broker;
- `call_tool` starts the tool for one call (PLAN §14.1: one container per test run or call) on the
  staging or the live broker. A live call always runs the *registered* version, even while a newer
  version is being repaired.

The harness gets this object, never Docker: the brokers are the only things that start containers.
"""

from __future__ import annotations

import asyncio
from typing import Any

from agentos.builder.runner import Caller, Lister, run_suite
from agentos.builder.template import Checker, check
from agentos.builder.workbench import Attempt, Target, ToolLedger
from agentos.mcp_client import call_tool
from agentos.sandbox.broker import BrokerError, SandboxBroker, ToolBundle
from agentos.sandbox.target import BrokerSuiteTarget
from agentos.schemas.tools import (
    RegisteredTool,
    SlotCheck,
    SlotName,
    TestCase,
    TestReport,
    ToolCallResult,
    ToolError,
    ToolSpec,
    ToolState,
)


class SandboxWorkbench:
    def __init__(self, session: str, staging: SandboxBroker, live: SandboxBroker | None = None, *,
                 checker: Checker | None = None, via_host: bool = False, caller: Caller | None = None,
                 lister: Lister | None = None) -> None:
        if staging.config.role != "staging" or (live is not None and live.config.role != "live"):
            raise ValueError("pass a staging-role broker as `staging` and a live-role broker as `live`")
        self.ledger = ToolLedger()
        self._session = session
        self._brokers: dict[Target, SandboxBroker | None] = {"staging": staging, "live": live}
        self._checker = checker
        self._via_host = via_host
        self._caller = caller
        self._lister = lister
        self._locks: dict[tuple[str, str, str], asyncio.Lock] = {}

    def _lock(self, target: str, tool: str, version: str) -> asyncio.Lock:
        # one container name per (target, tool, version): parallel callers take turns
        return self._locks.setdefault((target, tool, version), asyncio.Lock())

    async def write_spec(self, spec: ToolSpec, *, respec: bool = False) -> ToolState:
        self.ledger.spec(spec, respec=respec)
        return self.ledger.state(spec.tool_name)

    async def write_slot(self, tool: str, slot: SlotName, content: str) -> SlotCheck:
        e = self.ledger.slot(tool, slot, content)
        _, findings = check(e.spec.model_copy(update={"version": e.version}), e.slots, self._checker)
        return SlotCheck(tool=tool, slot=slot, version=e.version, ok=not findings, findings=findings,
                         slots_filled=list(e.slots))

    async def write_tests(self, tool: str, cases: list[TestCase]) -> ToolState:
        self.ledger.tests(tool, cases)
        return self.ledger.state(tool)

    async def run_tests(self, tool: str) -> TestReport:
        e = self.ledger.before_run(tool)
        spec = e.spec.model_copy(update={"version": e.version})
        broker = self._brokers["staging"]
        assert broker is not None
        async with self._lock("staging", tool, e.version):
            report = await run_suite(spec, dict(e.slots), list(e.cases),
                                     BrokerSuiteTarget(broker, self._session, via_host=self._via_host),
                                     checker=self._checker, caller=self._caller, lister=self._lister)
        report = report.model_copy(update={"tool": tool, "version": e.version})
        self.ledger.after_run(tool, report)
        return report

    async def register(self, tool: str) -> RegisteredTool:
        return self.ledger.register(tool)

    async def call_tool(self, tool: str, args: dict[str, Any], target: Target = "live") -> ToolCallResult:
        version = self.ledger.callable_version(tool, target)
        record = self.ledger.record(tool, version)
        broker = self._brokers[target]
        if broker is None:
            raise RuntimeError(f"this Workbench has no {target} broker")
        async with self._lock(target, tool, version):
            try:
                handle = await broker.start_tool(self._session, ToolBundle(spec=record.spec, slots=record.slots))
            except BrokerError as exc:
                return ToolCallResult(tool=tool, version=version, target=target, ok=False,
                                      error=ToolError(code=exc.code, message=exc.message[:300]))
            try:
                url = handle.host_url if self._via_host else handle.url
                assert url is not None, "via_host needs a broker with expose_on_host=True"
                call = self._caller or (lambda u, s, a: call_tool(u, s, a, target=target))
                result = await call(url, record.spec, args)
            finally:
                await broker.stop_tool(handle)
        return result.model_copy(update={"target": target, "version": version})

    def history(self, tool: str) -> list[Attempt]:
        return self.ledger.history(tool)

    def state(self, tool: str) -> ToolState:
        return self.ledger.state(tool)

    async def close(self) -> list[str]:
        """Remove everything this session started; returns leftovers (should be empty)."""
        left: list[str] = []
        for broker in {id(b): b for b in self._brokers.values() if b is not None}.values():
            left += await broker.teardown(self._session)
        return left
