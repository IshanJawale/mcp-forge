"""Tool Builder contracts (owner: Ishan; PLAN §13, AGENT.md §2 and §4).

Model-facing models (the LLM writes them): ToolSpec, TestCase/Expectation, Diagnosis.
Harness-facing models (the Workbench returns them): SlotCheck, ToolState, TestReport,
RegisteredTool, ToolCallResult.

Model-facing schemas are compiled into llama.cpp grammars, so keep them simple: no regex
lookarounds, no recursion, and short enums. If you change one, re-check that the grammar
compiles and that the 0.8B model still produces valid output (CLAUDE.md).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SlotName = Literal["imports_extra", "helpers", "auth_logic", "request_logic", "tool_body"]
SLOT_NAMES: tuple[SlotName, ...] = ("imports_extra", "helpers", "auth_logic", "request_logic", "tool_body")

SNAKE = r"^[a-z][a-z0-9_]{1,47}$"
Scalar = str | int | float | bool | None


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------- spec (written by the lead)
class ToolExample(_Strict):
    description: str = Field(max_length=200)
    args: dict[str, Any]


class ToolSpec(_Strict):
    """What a tool must do. Written in SPEC, then frozen once tests have run (PLAN §13.2)."""

    tool_name: str = Field(pattern=SNAKE)
    server_name: str = Field(pattern=SNAKE)
    description: str = Field(max_length=400)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    endpoints_used: list[str] = Field(min_length=1)  # e.g. ["GET /orders", "POST /refunds"]
    handles: list[str] = []  # the agent's own claims: "pagination:cursor", "auth_refresh", "429_retry", ...
    examples: list[ToolExample] = Field(min_length=2)
    version: str = "0.1.0"


# ---------------------------------------------------------------------- tests as data (Test Writer)
class ExpectOk(_Strict):
    """The call returns a result, not the template's error envelope."""

    kind: Literal["ok"]


class ExpectError(_Strict):
    """The call returns the error envelope (e.g. invalid input); optionally with this error code."""

    kind: Literal["error"]
    code: str | None = None


class ExpectCount(_Strict):
    """A number in the result (or the length of a list) compared with a value. `path` is a dotted path."""

    kind: Literal["count"]
    path: str
    op: Literal["==", ">=", "<=", ">", "<"]
    value: int


class ExpectField(_Strict):
    """A field equals a value. `items[*].reason` means every element of `items`."""

    kind: Literal["field"]
    path: str
    equals: Scalar


class ExpectIdempotent(_Strict):
    """Calling the tool twice with the same args changes staging no more than calling it once."""

    kind: Literal["idempotent"]


Expectation = Annotated[ExpectOk | ExpectError | ExpectCount | ExpectField | ExpectIdempotent,
                        Field(discriminator="kind")]


class TestCase(_Strict):
    __test__ = False  # not a pytest class

    name: str = Field(pattern=SNAKE)
    args: dict[str, Any]
    expect: Expectation


# ---------------------------------------------------------------------- repair (Debugger)
class FixStep(_Strict):
    slot: SlotName
    change: str = Field(max_length=300)


class Diagnosis(_Strict):
    """Debugger result (AGENT.md §4.4). Never proposes loosening tests or changing the spec."""

    symptom: str = Field(max_length=300)
    suspected_cause: str = Field(max_length=300)
    trap_guess: str | None = None
    evidence: list[str] = []  # "event:<id>" / "doc:<chunk_id>"
    doc_query: str = Field(default="", max_length=200)
    fix_plan: list[FixStep] = Field(min_length=1)


# ---------------------------------------------------------------------- what the Workbench returns
class StaticFinding(BaseModel):
    rule: str  # "syntax" | "import_not_allowed" | "banned_call" | "ruff:<code>" | "bandit:<id>"
    message: str
    slot: SlotName | None = None
    line: int | None = None


class SlotCheck(BaseModel):
    """Result of write_slot: the template was re-rendered and checked."""

    tool: str
    slot: SlotName
    version: str
    ok: bool
    findings: list[StaticFinding] = []
    slots_filled: list[SlotName] = []


class TestResult(BaseModel):
    __test__ = False

    name: str
    source: Literal["case", "builtin"]  # builtin = schema conformance, fuzz, idempotency, MCP smoke
    passed: bool
    message: str = ""  # normalised: "expected refunded >= 47, got 20"


class TestReport(BaseModel):
    __test__ = False

    tool: str
    version: str
    static_ok: bool
    static_findings: list[StaticFinding] = []
    results: list[TestResult] = []

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed_count(self) -> int:
        return sum(r.passed for r in self.results)

    @property
    def passed(self) -> bool:
        return self.static_ok and self.total > 0 and self.passed_count == self.total

    def summary(self) -> str:
        """One-line observation in the AGENT.md §2.4 style."""
        head = f"[run_tests {self.tool} v{self.version}]"
        if not self.static_ok:
            first = self.static_findings[0] if self.static_findings else None
            detail = f"{first.rule}: {first.message}" if first else "static checks failed"
            return f"{head} static checks failed · {detail}"
        fails = [r for r in self.results if not r.passed]
        out = f"{head} {self.passed_count}/{self.total} passed"
        if fails:
            out += " · " + " · ".join(f"FAIL {r.name}: {r.message}" for r in fails[:3])
        return out


Lifecycle = Literal["SPECIFIED", "BUILDING", "TESTED", "REGISTERED"]


class ToolState(BaseModel):
    """Snapshot of one tool on the Workbench (feeds the context manager's ARTEFACTS slot)."""

    tool: str
    version: str
    lifecycle: Lifecycle
    spec: ToolSpec
    slots_filled: list[SlotName] = []
    test_cases: int = 0
    frozen: bool = False  # spec and tests are frozen after the first test run (PLAN §13.6)
    repairs: int = 0
    last_report: str | None = None  # TestReport.summary()
    registered_version: str | None = None


class RegisteredTool(BaseModel):
    tool: str
    version: str
    server_name: str


class ToolError(BaseModel):
    code: str
    message: str
    hint: str | None = None


class ToolCallResult(BaseModel):
    tool: str
    version: str
    target: Literal["live", "staging"]
    ok: bool
    data: Any = None
    error: ToolError | None = None
    duration_ms: int = 0
