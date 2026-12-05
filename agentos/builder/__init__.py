"""Workbench: spec, slot rendering into templates/mcp_tool, tests-as-data runner, static checks, repair mechanics. FakeWorkbench for tests.

Owner: Ishan (TEAM.md). PLAN.md §13. Status: contract + fake done; real Workbench planned.
"""

from agentos.builder.fake import FakeWorkbench, fail_report, pass_report, static_fail_report
from agentos.builder.workbench import (
    MAX_REPAIRS,
    MIN_TEST_CASES,
    Attempt,
    ToolLedger,
    VersionRecord,
    Workbench,
    WorkbenchError,
    bump,
)

__all__ = ["MAX_REPAIRS", "MIN_TEST_CASES", "Attempt", "VersionRecord", "FakeWorkbench", "ToolLedger", "Workbench", "WorkbenchError", "bump", "fail_report",
           "pass_report", "static_fail_report"]
