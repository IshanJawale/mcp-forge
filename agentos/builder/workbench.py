"""The Workbench contract: how the harness drives the Tool Builder (PLAN §13, TEAM.md).

The harness maps actions straight onto it:
  write_spec -> write_spec · write_code -> write_slot · write_tests -> write_tests
  run_tests -> run_tests · register_tool -> register · call_tool -> call_tool

Rule violations raise WorkbenchError. The harness turns them into observations for the model,
so they must be short and actionable. The rules live in ToolLedger and are shared by every
implementation (FakeWorkbench now, the real Docker-backed Workbench later), so the fake behaves
exactly like the real thing.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from agentos.schemas.tools import (
    SLOT_NAMES,
    RegisteredTool,
    SlotName,
    TestCase,
    TestReport,
    ToolCallResult,
    ToolSpec,
    ToolState,
)

Target = Literal["live", "staging"]

ErrorCode = Literal[
    "unknown_tool",        # no spec written for this tool name
    "tool_exists",         # write_spec for an existing tool without respec=True
    "spec_frozen",         # spec cannot change after tests ran (only a controller respec may)
    "tests_frozen",        # tests cannot change after they ran
    "too_few_tests",       # fewer than MIN_TEST_CASES cases
    "duplicate_test_name",
    "invalid_slot",
    "empty_slot",
    "missing_slots",       # run_tests before tool_body is written
    "no_tests",            # run_tests before write_tests
    "not_tested",          # register before a passing test run
    "tests_failing",       # register after a failing run
    "not_registered",      # call_tool on live with an unregistered tool
]

MIN_TEST_CASES = 3  # AGENT.md §4.3
REQUIRED_SLOTS: tuple[SlotName, ...] = ("tool_body",)


class WorkbenchError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@runtime_checkable
class Workbench(Protocol):
    async def write_spec(self, spec: ToolSpec, *, respec: bool = False) -> ToolState: ...

    async def write_slot(self, tool: str, slot: SlotName, content: str) -> Any: ...  # -> SlotCheck

    async def write_tests(self, tool: str, cases: list[TestCase]) -> ToolState: ...

    async def run_tests(self, tool: str) -> TestReport: ...  # always against staging

    async def register(self, tool: str) -> RegisteredTool: ...

    async def call_tool(self, tool: str, args: dict[str, Any], target: Target = "live") -> ToolCallResult: ...

    def state(self, tool: str) -> ToolState: ...


# ---------------------------------------------------------------------- shared rules
def bump(version: str, part: Literal["major", "minor", "patch"]) -> str:
    major, minor, patch = (int(x) for x in version.split("."))
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


class _Entry:
    def __init__(self, spec: ToolSpec) -> None:
        self.spec = spec
        self.version = spec.version
        self.slots: dict[SlotName, str] = {}
        self.cases: list[TestCase] = []
        self.frozen = False
        self.repairs = 0
        self.needs_bump = False  # set by a failing run; the next slot write starts a repair
        self.last_report: TestReport | None = None
        self.registered_version: str | None = None

    def lifecycle(self) -> str:
        if self.registered_version == self.version:
            return "REGISTERED"
        if self.last_report is not None:
            return "TESTED"
        return "BUILDING" if self.slots else "SPECIFIED"


class ToolLedger:
    """State machine for every tool on a Workbench. Pure Python, no I/O, unit-testable."""

    def __init__(self) -> None:
        self._tools: dict[str, _Entry] = {}

    def _get(self, tool: str) -> _Entry:
        if tool not in self._tools:
            known = ", ".join(sorted(self._tools)) or "none"
            raise WorkbenchError("unknown_tool", f"No spec for '{tool}'. Write a spec first. Known tools: {known}.")
        return self._tools[tool]

    def spec(self, spec: ToolSpec, respec: bool = False) -> None:
        cur = self._tools.get(spec.tool_name)
        if cur is None:
            self._tools[spec.tool_name] = _Entry(spec)
            return
        if not respec:
            code: ErrorCode = "spec_frozen" if cur.frozen else "tool_exists"
            raise WorkbenchError(code, f"'{spec.tool_name}' already has a spec. Fix the code instead of the spec.")
        # Controller-approved respec: new minor version, the tests must be rewritten (and freeze again).
        entry = _Entry(spec.model_copy(update={"version": bump(cur.version, "minor")}))
        entry.version = entry.spec.version
        entry.slots = dict(cur.slots)
        entry.repairs = cur.repairs
        self._tools[spec.tool_name] = entry

    def slot(self, tool: str, slot: str, content: str) -> _Entry:
        e = self._get(tool)
        if slot not in SLOT_NAMES:
            raise WorkbenchError("invalid_slot", f"Unknown slot '{slot}'. Slots: {', '.join(SLOT_NAMES)}.")
        if not content.strip():
            raise WorkbenchError("empty_slot", f"Slot '{slot}' is empty.")
        if e.needs_bump:  # first change after a failing run = one repair
            e.version = bump(e.version, "patch")
            e.repairs += 1
            e.needs_bump = False
        e.slots[slot] = content  # type: ignore[index]
        return e

    def tests(self, tool: str, cases: list[TestCase]) -> _Entry:
        e = self._get(tool)
        if e.frozen:
            raise WorkbenchError("tests_frozen", "Tests are frozen after they ran. Fix the code, not the tests.")
        if len(cases) < MIN_TEST_CASES:
            raise WorkbenchError("too_few_tests", f"Write at least {MIN_TEST_CASES} test cases.")
        names = [c.name for c in cases]
        if len(set(names)) != len(names):
            raise WorkbenchError("duplicate_test_name", "Test case names must be unique.")
        e.cases = list(cases)
        return e

    def before_run(self, tool: str) -> _Entry:
        e = self._get(tool)
        missing = [s for s in REQUIRED_SLOTS if s not in e.slots]
        if missing:
            raise WorkbenchError("missing_slots", f"Write slot(s) {', '.join(missing)} before running tests.")
        if not e.cases:
            raise WorkbenchError("no_tests", "No test cases yet. Tests must be written before they can run.")
        return e

    def after_run(self, tool: str, report: TestReport) -> None:
        e = self._get(tool)
        e.frozen = True
        e.last_report = report
        e.needs_bump = not report.passed

    def register(self, tool: str) -> RegisteredTool:
        e = self._get(tool)
        if e.last_report is None or e.last_report.version != e.version:
            raise WorkbenchError("not_tested", f"Run the tests on v{e.version} before registering.")
        if not e.last_report.passed:
            raise WorkbenchError("tests_failing", f"v{e.version} has failing tests: {e.last_report.summary()}")
        e.registered_version = e.version
        return RegisteredTool(tool=tool, version=e.version, server_name=e.spec.server_name)

    def callable_version(self, tool: str, target: Target) -> str:
        e = self._get(tool)
        if target == "live":
            if e.registered_version is None:
                raise WorkbenchError("not_registered", "Only registered tools can run on the live app.")
            return e.registered_version
        return e.version

    def entry(self, tool: str) -> _Entry:
        return self._get(tool)

    def state(self, tool: str) -> ToolState:
        e = self._get(tool)
        return ToolState(tool=tool, version=e.version, lifecycle=e.lifecycle(), spec=e.spec,  # type: ignore[arg-type]
                         slots_filled=list(e.slots), test_cases=len(e.cases), frozen=e.frozen, repairs=e.repairs,
                         last_report=e.last_report.summary() if e.last_report else None,
                         registered_version=e.registered_version)
