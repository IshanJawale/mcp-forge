"""FakeWorkbench: a scripted Workbench for building the harness before the real builder exists.

It enforces the same rules as the real Workbench (it uses the shared ToolLedger). Instead of
rendering code and running Docker, it returns scripted results:

    wb = FakeWorkbench(
        test_reports={"refund_delayed": [
            fail_report("count_all_delayed", "expected refunded >= 47, got 20"),
            pass_report(),
        ]},
        call_results={"refund_delayed": [{"refunded": 47}]},
    )

Each run_tests pops the next scripted report. When the script runs out, the last report
repeats. The fake fills in the tool name and the current version. With no script, every run
passes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentos.builder.workbench import Attempt, Target, ToolLedger
from agentos.schemas.tools import (
    RegisteredTool,
    SlotCheck,
    SlotName,
    StaticFinding,
    TestCase,
    TestReport,
    TestResult,
    ToolCallResult,
    ToolError,
    ToolSpec,
    ToolState,
)


def pass_report(*names: str) -> TestReport:
    names = names or ("case_1", "case_2", "case_3")
    return TestReport(tool="", version="", static_ok=True,
                      results=[TestResult(name=n, source="case", passed=True) for n in names])


def fail_report(name: str, message: str, passing: tuple[str, ...] = ("case_1", "case_2")) -> TestReport:
    results = [TestResult(name=n, source="case", passed=True) for n in passing]
    results.append(TestResult(name=name, source="case", passed=False, message=message))
    return TestReport(tool="", version="", static_ok=True, results=results)


def static_fail_report(rule: str, message: str, slot: SlotName | None = None) -> TestReport:
    return TestReport(tool="", version="", static_ok=False,
                      static_findings=[StaticFinding(rule=rule, message=message, slot=slot)])


class FakeWorkbench:
    def __init__(
        self,
        test_reports: dict[str, list[TestReport]] | None = None,
        call_results: dict[str, list[Any]] | None = None,
        slot_findings: Callable[[str, SlotName, str], list[StaticFinding]] | None = None,
    ) -> None:
        self.ledger = ToolLedger()
        self._reports = {k: list(v) for k, v in (test_reports or {}).items()}
        self._calls = {k: list(v) for k, v in (call_results or {}).items()}
        self._slot_findings = slot_findings
        self.calls: list[tuple[str, dict[str, Any], Target]] = []  # for assertions in tests

    async def write_spec(self, spec: ToolSpec, *, respec: bool = False) -> ToolState:
        self.ledger.spec(spec, respec=respec)
        return self.ledger.state(spec.tool_name)

    async def write_slot(self, tool: str, slot: SlotName, content: str) -> SlotCheck:
        e = self.ledger.slot(tool, slot, content)
        findings = self._slot_findings(tool, slot, content) if self._slot_findings else []
        return SlotCheck(tool=tool, slot=slot, version=e.version, ok=not findings, findings=findings,
                         slots_filled=list(e.slots))

    async def write_tests(self, tool: str, cases: list[TestCase]) -> ToolState:
        self.ledger.tests(tool, cases)
        return self.ledger.state(tool)

    async def run_tests(self, tool: str) -> TestReport:
        e = self.ledger.before_run(tool)
        script = self._reports.get(tool)
        if script:
            template = script.pop(0) if len(script) > 1 else script[0]
        else:
            template = pass_report(*(c.name for c in e.cases))
        report = template.model_copy(update={"tool": tool, "version": e.version}, deep=True)
        self.ledger.after_run(tool, report)
        return report

    async def register(self, tool: str) -> RegisteredTool:
        return self.ledger.register(tool)

    async def call_tool(self, tool: str, args: dict[str, Any], target: Target = "live") -> ToolCallResult:
        version = self.ledger.callable_version(tool, target)
        self.calls.append((tool, args, target))
        script = self._calls.get(tool)
        data: Any = (script.pop(0) if len(script) > 1 else script[0]) if script else {"ok": True}
        if isinstance(data, ToolError):
            return ToolCallResult(tool=tool, version=version, target=target, ok=False, error=data)
        return ToolCallResult(tool=tool, version=version, target=target, ok=True, data=data)

    def history(self, tool: str) -> list[Attempt]:
        return self.ledger.history(tool)

    def state(self, tool: str) -> ToolState:
        return self.ledger.state(tool)
