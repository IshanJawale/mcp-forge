"""Orchestrate one write tool through the Workbench contract (PLAN §9 and §13)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, NoReturn
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue

from agentos.builder.workbench import REQUIRED_SLOTS, Workbench, WorkbenchError
from agentos.controller import Decider, ErrorCategory, ObjectiveLevel
from agentos.events import EventBus
from agentos.harness.context import ContextLimits, write_messages
from agentos.harness.session import LeadSession, Probe, RunBudget, RunStopped
from agentos.llm import CompletionClient, Message
from agentos.rag.index import DocsIndex
from agentos.registry import Registry, RegistryError, ToolRevision
from agentos.schemas.actions import (
    ApiProbe,
    CallTool,
    GiveUp,
    Phase,
    RegisterTool,
    RunTests,
    SpawnSubagents,
    StartSpec,
    StartTests,
    Submit,
    WaitSubagents,
    WriteCode,
    WriteSpec,
    WriteTests,
)
from agentos.schemas.results import RunOutcome
from agentos.schemas.tools import RegisteredTool, SlotName, TestCase, TestReport, ToolState
from agentos.subagents import SubagentManager
from agentos.subagents.researcher import ResearchError


class ActionObjective(BaseModel):
    id: str
    task: str
    kind: Literal["action"] = "action"
    level: ObjectiveLevel | None = None


class WriteBudget(RunBudget):
    steps: int = Field(default=60, ge=1)
    probes: int = Field(default=30, ge=1)
    generated_tokens: int = Field(default=12000, ge=1)
    time_s: int = Field(default=600, ge=1)
    repairs: int = Field(default=5, ge=1)
    context: ContextLimits = Field(default_factory=ContextLimits)


@dataclass
class _ToolRun:
    tool: str | None = None
    researched: bool = False
    slots: dict[SlotName, str] = field(default_factory=dict)
    cases: list[TestCase] = field(default_factory=list)
    artifact_events: list[UUID] = field(default_factory=list)
    failed_attempts: list[str] = field(default_factory=list)
    changed_since_test: bool = False
    research_before_repair: bool = False
    registered: RegisteredTool | None = None

    @property
    def built(self) -> list[str]:
        return [f"{self.registered.tool}@{self.registered.version}"] if self.registered else []


_PROMPT_FILE = Path(__file__).with_name("prompts") / "write_lead.md"
_LEAD_PROMPT, *_PHASE_SECTIONS = _PROMPT_FILE.read_text(encoding="utf-8").strip().split("\n## ")
_PHASE_PROMPTS = {
    Phase(heading): text.strip()
    for heading, _, text in (section.partition("\n") for section in _PHASE_SECTIONS)
}


def _context(
    objective: ActionObjective, session: LeadSession, workbench: Workbench, tool_run: _ToolRun,
    limits: ContextLimits,
) -> list[Message]:
    instruction = _PHASE_PROMPTS[session.phase]
    if session.phase == Phase.REPAIR and tool_run.research_before_repair:
        instruction = "Retrieve public documentation about the staging failure before patching the code. " + instruction
    if session.phase == Phase.RESEARCH and session.subagents is not None:
        instruction += (" For disjoint resources you may spawn researchers with docs:<resource> scopes. "
                        "Wait for their IDs before starting the spec. Keep lead GET and documentation evidence.")
    system = f"{_LEAD_PROMPT.rstrip()}\nPhase: {session.phase.value}. {instruction}"
    artifacts = []
    if tool_run.tool:
        state = workbench.state(tool_run.tool)
        artifacts.append(f"{state.tool}@{state.version} · {state.lifecycle} · {state.test_cases} saved cases")
        if state.last_report:
            artifacts.append(state.last_report[:800])
        if session.phase == Phase.REPAIR:
            artifacts.extend(f"{slot}:\n{code}" for slot, code in reversed(tool_run.slots.items()))
        artifacts.append("Tool spec: " + state.spec.model_dump_json())
    task = f"Steps left: {session.budget_left().steps}\nObjective: {objective.task}"
    if session.subagents and session.subagents.pending_ids:
        task = f"Researchers to collect: {', '.join(session.subagents.pending_ids)}\n{task}"
    return write_messages(
        limits,
        system=system,
        task=task,
        knowledge=reversed(session.knowledge.values()),
        artifacts=artifacts,
        memory=reversed(session.notes),
        recent=reversed(session.recent),
        attempts=reversed(tool_run.failed_attempts),
    )


class WriteHarness:
    """Run the lead against an injected Workbench. The Workbench owns execution and isolation."""

    def __init__(
        self, model: CompletionClient, docs: DocsIndex, probe: Probe, workbench: Workbench,
        events: EventBus, budget: WriteBudget | None = None, *, registry: Registry | None = None,
        model_name: str | None = None, run_config: dict[str, JsonValue] | None = None,
        decider: Decider | None = None, research_model_for: Callable[[str], CompletionClient] | None = None,
        research_probe_for: Callable[[], Probe] | None = None,
    ) -> None:
        self._model = model
        self._docs = docs
        self._probe = probe
        self._workbench = workbench
        self._events = events
        self._budget = budget or WriteBudget()
        self._registry = registry
        self._model_name = model_name or type(model).__name__
        self._run_config = {**(run_config or {}), "budget": self._budget.model_dump(mode="json")}
        self._decider = decider
        self._research_model_for = research_model_for
        self._research_probe_for = research_probe_for or (lambda: probe)

    async def run(self, objective: ActionObjective) -> RunOutcome:
        subagents = None
        if self._research_model_for is not None and objective.level != "L1":
            subagents = SubagentManager(self._research_model_for, self._docs, self._research_probe_for, self._events)
        session = LeadSession(self._model, self._docs, self._probe, self._events, self._budget, mode="write",
                              decider=self._decider, subagents=subagents)
        tool_run = _ToolRun()
        session.start(objective.id, objective.level)
        try:
            async with asyncio.timeout(self._budget.time_s):
                return await self._run(objective, session, tool_run)
        except TimeoutError:
            reason = "Wall time budget exhausted"
            if session.phase == Phase.EXECUTE:
                reason += " during execution. Check live state before retrying."
            return session.finish("budget_exhausted", reason, tools_built=tool_run.built)
        except RunStopped as exc:
            return session.finish(exc.status, str(exc), tools_built=tool_run.built)
        finally:
            if subagents is not None:
                await subagents.close()

    async def _run(self, objective: ActionObjective, session: LeadSession, tool_run: _ToolRun) -> RunOutcome:
        for step in range(self._budget.steps):
            if session.budget_left().steps == 0:
                break
            if step and step % 10 == 0 and session.phase not in (Phase.EXECUTE, Phase.SELF_CHECK, Phase.SUBMIT):
                options = ("continue", "give_up") if step * 2 >= self._budget.steps else ("continue",)
                decision = await session.controller.choose(session.controller_state(), "D4", options)
                if decision.decision == "give_up":
                    return session.finish("gave_up", decision.reason, tools_built=tool_run.built)
            messages = _context(objective, session, self._workbench, tool_run, self._budget.context)
            action = await session.next_action(messages, step)
            if action is None:
                continue
            try:
                match action:
                    case GiveUp():
                        return session.finish("gave_up", action.reason, tools_built=tool_run.built)
                    case ApiProbe():
                        success = await session.observe_probe(action)
                        if success and session.phase == Phase.SELF_CHECK:
                            session.transition(Phase.SUBMIT, "Completed a successful live self-check GET")
                        elif session.phase == Phase.RESEARCH:
                            tool_run.researched |= success
                    case StartSpec():
                        if session.subagents and session.subagents.open_count:
                            session.reject("Wait for the outstanding researchers before specifying the tool.")
                        elif tool_run.researched and session.knowledge:
                            session.transition(Phase.SPEC, "Retrieved docs and confirmed a public GET")
                        else:
                            session.reject("Retrieve relevant docs and complete a public GET before specifying the tool.")
                    case SpawnSubagents():
                        assert session.subagents is not None
                        assignments = session.subagents.plan(action.tasks, session.budget_left(), self._budget.steps)
                        options = (f"research_k({len(assignments)})", "none")
                        decision = await session.controller.choose(session.controller_state(), "D1", options)
                        if decision.decision == "none":
                            session.reject(f"Research spawn declined: {decision.reason}")
                        else:
                            ids = session.subagents.spawn(assignments, decision.reason)
                            session.recent.append(f"Researchers started: {', '.join(ids)}. Use wait_subagents to collect.")
                    case WaitSubagents():
                        assert session.subagents is not None
                        results = await session.subagents.wait(action.ids)
                        for agent_id, result in results.items():
                            label = "Partial research" if result.partial else "Research"
                            session.notes.append(f"{label} from {agent_id}: {result.notes.model_dump_json()}")
                        session.recent.append(f"Collected researchers: {', '.join(results)}")
                        session.repeats.clear()
                    case WriteSpec():
                        spec = action.spec.model_copy(update={"version": "0.1.0"})
                        state = await self._workbench.write_spec(spec)
                        tool_run.tool = state.tool
                        event = self._events.emit("tool.spec_written", phase=session.phase,
                                                  payload=state.model_dump(mode="json"))
                        tool_run.artifact_events.append(event.event_id)
                        session.transition(Phase.BUILD, "Stored the tool specification")
                    case WriteCode():
                        self._check_tool(action.tool, tool_run)
                        if tool_run.research_before_repair:
                            session.reject("Retrieve documentation about the staging failure before patching.")
                            continue
                        await self._write_slot(action, session, tool_run)
                    case WriteTests():
                        self._check_tool(action.tool, tool_run)
                        state = await self._workbench.write_tests(action.tool, action.cases)
                        tool_run.cases = list(action.cases)
                        event = self._events.emit("tool.tests_written", phase=session.phase, payload={
                            "tool": state.tool, "version": state.version,
                            "cases": [case.model_dump(mode="json") for case in action.cases],
                        })
                        tool_run.artifact_events.append(event.event_id)
                        session.recent.append(f"Saved {state.test_cases} tests for {state.tool}")
                    case StartTests():
                        self._start_tests(session, tool_run)
                    case RunTests():
                        self._check_tool(action.tool, tool_run)
                        await self._run_tests(action.tool, session, tool_run)
                    case RegisterTool():
                        self._check_tool(action.tool, tool_run)
                        await self._register(action.tool, session, tool_run)
                    case CallTool():
                        self._check_tool(action.tool, tool_run)
                        await self._execute(action, session, tool_run)
                    case Submit():
                        if not action.self_check.strip():
                            session.reject("Describe the observed self-check.")
                            continue
                        self._events.emit("run.submitted", phase=session.phase, payload={
                            "summary": action.summary, "self_check": action.self_check, "tools": tool_run.built,
                        })
                        return RunOutcome(
                            status="submitted", tools_built=tool_run.built, summary=action.summary,
                            self_check=action.self_check,
                        )
                    case _:
                        if session.observe_research(action):
                            tool_run.research_before_repair = False
            except WorkbenchError as exc:
                if exc.code == "repair_limit":
                    raise RunStopped("budget_exhausted", exc.message) from exc
                session.reject(f"{exc.code}: {exc.message}")
            except RegistryError as exc:
                raise RunStopped("gave_up", str(exc)) from exc
            except ResearchError as exc:
                session.reject(str(exc))

        return session.finish("budget_exhausted", "Step budget exhausted", tools_built=tool_run.built)

    @staticmethod
    def _check_tool(tool: str, tool_run: _ToolRun) -> None:
        if tool != tool_run.tool:
            raise WorkbenchError("unknown_tool", f"The current tool is {tool_run.tool!r}.")

    async def _write_slot(self, action: WriteCode, session: LeadSession, tool_run: _ToolRun) -> None:
        if tool_run.slots.get(action.slot) == action.content:
            session.reject(f"Slot {action.slot} already contains this code.")
            return
        previous = self._workbench.state(action.tool).version
        result = await self._workbench.write_slot(action.tool, action.slot, action.content)
        session.repair_count = self._workbench.state(action.tool).repairs
        tool_run.slots[action.slot] = action.content
        tool_run.changed_since_test = True
        session.repeats.clear()
        event = self._events.emit("tool.code_written", phase=session.phase, payload={
            "tool": action.tool, "version": result.version, "slot": action.slot, "content": action.content,
        })
        tool_run.artifact_events.append(event.event_id)
        self._events.emit("tool.static_check", phase=session.phase, payload=result.model_dump(mode="json"))
        if result.version != previous:
            self._events.emit("tool.repair", phase=session.phase, payload={
                "tool": action.tool, "previous_version": previous, "version": result.version, "slot": action.slot,
            })
        readings = [finding.message for finding in result.findings]
        summary = "passed" if result.ok else "failed: " + "; ".join(readings)
        session.recent.append(f"{action.slot} saved in v{result.version}. Static check {summary}"[:800])

    def _start_tests(self, session: LeadSession, tool_run: _ToolRun) -> None:
        if tool_run.tool is None:
            session.reject("Write a tool specification before requesting tests.")
            return
        state: ToolState = self._workbench.state(tool_run.tool)
        if not state.test_cases or any(slot not in state.slots_filled for slot in REQUIRED_SLOTS):
            session.reject("Write the tool_body slot and save test cases before requesting tests.")
            return
        if session.phase == Phase.REPAIR and not tool_run.changed_since_test:
            session.reject("Patch at least one code slot before rerunning the frozen tests.")
            return
        session.transition(Phase.TEST, "Tool code and staging tests are ready")

    async def _run_tests(self, tool: str, session: LeadSession, tool_run: _ToolRun) -> None:
        report = await self._workbench.run_tests(tool)
        tool_run.changed_since_test = False
        event = self._events.emit("tool.test_run", phase=session.phase, payload={
            **report.model_dump(mode="json"), "passed": report.passed, "all_passed": report.passed,
            "passed_count": report.passed_count, "total": report.total, "target": "staging",
        })
        if self._registry is not None:
            state = self._workbench.state(tool)
            if (report.tool, report.version) != (state.tool, state.version):
                raise RunStopped("gave_up", "Staging report does not match the current tool version")
            self._registry.save(ToolRevision(
                spec=state.spec.model_copy(update={"version": state.version}), slots=tool_run.slots,
                cases=tool_run.cases, report=report, model=self._model_name, config=self._run_config,
                event_ids=[*tool_run.artifact_events, event.event_id],
            ))
        session.recent.append(report.summary()[:800])
        session.test_pass_ratio = report.passed_count / report.total if report.total else None
        if report.passed:
            session.transition(Phase.REGISTER, "The current tool version passed staging tests")
            return
        tool_run.failed_attempts.append(report.summary()[:800])
        session.error_categories.append(_failure_category(report))
        if session.repair_count >= self._budget.repairs:
            await session.controller.choose(session.controller_state(), "D4", ("give_up",))
            raise RunStopped("budget_exhausted", "Repair budget exhausted after a failing staging test")
        options = ("repair", "re_research") if report.static_ok else ("repair",)
        decision = await session.controller.choose(session.controller_state(), "D3", options)
        tool_run.research_before_repair = decision.decision == "re_research"
        session.transition(Phase.REPAIR, "A staging test failed")

    async def _register(self, tool: str, session: LeadSession, tool_run: _ToolRun) -> None:
        registered = await self._workbench.register(tool)
        if self._registry is not None:
            self._registry.register(registered.tool, registered.version)
        tool_run.registered = registered
        self._events.emit("tool.registered", phase=session.phase, payload=registered.model_dump(mode="json"))
        session.transition(Phase.EXECUTE, f"Registered {tool}@{registered.version}")

    async def _execute(self, action: CallTool, session: LeadSession, tool_run: _ToolRun) -> None:
        registered = tool_run.registered
        if registered is None or registered.tool != action.tool:
            session.reject("Register a passing tool version before live execution.")
            return
        self._events.emit("tool.called", phase=session.phase, payload={
            "tool": action.tool, "version": registered.version, "target": "live", "args": action.args,
        })
        try:
            result = await self._workbench.call_tool(action.tool, action.args, target="live")
        except WorkbenchError as exc:
            await _stop_after_live_failure(session, f"Live call failed: {exc.code}.")
        self._events.emit("tool.result", phase=session.phase, payload=result.model_dump(mode="json"))
        if (result.tool, result.version, result.target) != (registered.tool, registered.version, "live"):
            await _stop_after_live_failure(session, "Live result does not match the registered tool.")
        if not result.ok:
            code = result.error.code if result.error else "unknown"
            await _stop_after_live_failure(session, f"Live call failed: {code}.")
        session.recent.append(f"Live tool result: {json.dumps(result.data)[:750]}")
        session.transition(Phase.SELF_CHECK, "The registered tool returned a successful live result")


async def _stop_after_live_failure(session: LeadSession, reason: str) -> NoReturn:
    session.error_categories.append("runtime")
    session.recent.append(reason)
    await session.controller.choose(session.controller_state(), "D4", ("give_up",))
    raise RunStopped("gave_up", f"{reason} Check live state before retrying.")


def _failure_category(report: TestReport) -> ErrorCategory:
    if not report.static_ok:
        return "static"
    messages = " ".join(result.message.lower() for result in report.results if not result.passed)
    if any(term in messages for term in ("unknown_field", "unknown_param", "unknown field", "unknown parameter")):
        return "api_mismatch"
    if any(term in messages for term in ("token_expired", "invalid_token", "http_401")):
        return "auth"
    if "rate_limit" in messages or "http_429" in messages:
        return "rate_limit"
    return "assertion"
