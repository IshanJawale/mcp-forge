"""Orchestrate one write tool through the Workbench contract (PLAN §9 and §13)."""

from __future__ import annotations

import ast
import asyncio
import difflib
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, NoReturn
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue, ValidationError

from agentos.builder.static_checks import check_slot
from agentos.builder.workbench import REQUIRED_SLOTS, Workbench, WorkbenchError
from agentos.controller import Decider, ErrorCategory, ObjectiveLevel
from agentos.events import EventBus
from agentos.harness.context import ContextLimits, write_messages
from agentos.harness.guided import guided_research, note_line
from agentos.harness.playbook import Playbook, PlaybookCursor
from agentos.harness.session import LeadSession, Probe, RunBudget, RunStopped
from agentos.llm import CompletionClient, Message
from agentos.rag.index import DocsIndex
from agentos.registry import Registry, RegistryError, ToolRevision
from agentos.schemas.actions import (
    Action,
    ApiProbe,
    CallTool,
    GiveUp,
    Note,
    Phase,
    RegisterTool,
    RunTests,
    SearchDocs,
    SpawnDebugger,
    SpawnSubagents,
    StartSpec,
    StartTests,
    Submit,
    WaitSubagents,
    WriteCode,
    WriteSpec,
    WriteTests,
    parse_write_action,
)
from agentos.schemas.results import CodeDraft, Diagnosis, ResearchNotes, RunOutcome, TestSuite
from agentos.schemas.tools import RegisteredTool, SlotName, StaticFinding, TestCase, TestReport, ToolState
from agentos.subagents import SubagentManager
from agentos.subagents.builder import local_check, write_slot
from agentos.subagents.prompting import BUILD_ORDER, contract_findings
from agentos.subagents.researcher import ResearchError, ResearchResult
from agentos.subagents.tool_workers import WorkInput, merge_research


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
    slot_ok: dict[SlotName, bool] = field(default_factory=dict)  # last static check per written slot
    slot_findings: dict[SlotName, list[str]] = field(default_factory=dict)

    def missing_slots(self) -> list[SlotName]:
        """Slots still to write in BUILD_ORDER. Only tool_body (the last) is required, so once it passes
        nothing is missing; imports_extra is never asked for."""
        failing = [n for n in BUILD_ORDER if self.slot_ok.get(n) is False and n not in self.accepted]  # whole-tool checks flag any slot
        if failing:
            return failing
        if self.slot_ok.get("tool_body"):
            return []
        return [n for n in BUILD_ORDER if n != "imports_extra" and not self.slot_ok.get(n) and n not in self.accepted]
    cases: list[TestCase] = field(default_factory=list)
    artifact_events: list[UUID] = field(default_factory=list)
    failed_attempts: list[str] = field(default_factory=list)
    changed_since_test: bool = False
    research_before_repair: bool = False
    registered: RegisteredTool | None = None
    worker_research: list[ResearchNotes] = field(default_factory=list)
    last_test_event: str | None = None
    active_model: str | None = None
    research_steps: int = 0
    research_notes: list[str] = field(default_factory=list)
    slot_writes: Counter[str] = field(default_factory=Counter)  # saved writes per slot
    accepted: set[str] = field(default_factory=set)  # slots kept after SLOT_WRITE_CAP writes, despite findings
    stalled: int = 0  # consecutive steps without progress

    @property
    def built(self) -> list[str]:
        return [f"{self.registered.tool}@{self.registered.version}"] if self.registered else []


RESEARCH_STEP_CAP = 15  # lead steps in RESEARCH before the harness moves on (TASK I19: the 4B never chose to)
RESEARCH_NOTE_CAP = 4
STALL_LIMIT = 3  # lead steps without progress before the harness takes the phase's next step itself
SLOT_WRITE_CAP = 3  # writes of one slot in BUILD before it is kept as it is and the run moves on to the tests
PLAYBOOK_PATIENCE = 2  # lead steps on one playbook step before the harness sends it itself
PLAYBOOK_PLUMBING = frozenset({"helpers", "auth_logic", "request_logic"})  # demo: always the playbook's code


def _matches(action: BaseModel | None, directed: dict) -> bool:
    """The lead's action is the directed one (same type; for write_code, the same slot), maybe with other content."""
    if action is None or getattr(action, "type", None) != directed.get("type"):
        return False
    return directed.get("type") != "write_code" or getattr(action, "slot", None) == directed.get("slot")


def _same_code(a: str, b: str) -> bool:
    """Equal up to blank lines and trailing spaces (a copied slot)."""
    def lines(code: str) -> list[str]:
        return [line.rstrip() for line in code.strip().splitlines() if line.strip()]
    return lines(a) == lines(b)


def _near_duplicate(text: str, earlier: list[str]) -> bool:
    return any(difflib.SequenceMatcher(None, text.lower(), old.lower()).ratio() >= 0.75 for old in earlier)


_PROMPT_FILE = Path(__file__).with_name("prompts") / "write_lead.md"
_LEAD_PROMPT, *_PHASE_SECTIONS = _PROMPT_FILE.read_text(encoding="utf-8").strip().split("\n## ")
_PHASE_PROMPTS = {
    Phase(heading): text.strip()
    for heading, _, text in (section.partition("\n") for section in _PHASE_SECTIONS)
}


def _context(
    objective: ActionObjective, session: LeadSession, workbench: Workbench, tool_run: _ToolRun,
    limits: ContextLimits, cursor: PlaybookCursor | None = None,
) -> list[Message]:
    instruction = _PHASE_PROMPTS[session.phase]
    if session.phase == Phase.REPAIR and tool_run.research_before_repair:
        instruction = "Retrieve public documentation about the staging failure before patching the code. " + instruction
    if session.phase == Phase.RESEARCH and session.subagents is not None:
        instruction += (" For disjoint resources you may spawn researchers with docs:<resource> scopes. "
                        "Wait for their IDs before starting the spec. Keep lead GET and documentation evidence.")
    elif session.subagents and session.phase == Phase.BUILD:
        instruction += " You may spawn a builder and test_writer with tool:<name> scopes, then wait for their IDs."
    elif session.subagents and session.phase == Phase.REPAIR:
        instruction += " You may spawn a debugger with a tool:<name> scope, then wait for diagnosis."
    system = f"{_LEAD_PROMPT.rstrip()}\nPhase: {session.phase.value}. {instruction}"
    if cursor is not None:
        system += cursor.direction(session.phase, list(session.subagents.pending_ids) if session.subagents else [])
    artifacts = []
    if tool_run.tool:
        state = workbench.state(tool_run.tool)
        filled = ", ".join(state.slots_filled) or "none"
        artifacts.append(f"{state.tool}@{state.version} · {state.lifecycle} · slots written: {filled} · "
                         f"{state.test_cases} saved cases")
        if session.phase == Phase.BUILD:
            artifacts.append(_next_step(tool_run))
        if state.last_report:
            artifacts.append(state.last_report[:800])
        if session.phase == Phase.REPAIR:
            artifacts.extend(f"{slot}:\n{code}" for slot, code in reversed(tool_run.slots.items()))
        artifacts.append("Tool spec: " + state.spec.model_dump_json())
    task = f"Steps left: {session.budget_left().steps}\nObjective: {objective.task}"
    if session.subagents and session.subagents.pending_ids:
        task = f"Workers to collect: {', '.join(session.subagents.pending_ids)}\n{task}"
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



def close_wrapped_body(code: str, inputs: list[str]) -> str:
    """A small model often writes tool_body as `def tool_body(...)` and never returns, so the tool returns None.
    The slot is already the body of `_run(<inputs>)`: call the wrapper with the inputs it names and return that.
    Anything else (no wrapper, or a top-level return already there) comes back unchanged."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    wrapper = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "tool_body"), None)
    if wrapper is None or any(isinstance(n, (ast.Return, ast.Raise)) for n in tree.body):
        return code
    params = [a.arg for a in (*wrapper.args.posonlyargs, *wrapper.args.args, *wrapper.args.kwonlyargs)]
    call = ", ".join(f"{name}={name}" for name in params if name in inputs)
    return code.rstrip() + f"\n\nreturn tool_body({call})\n"


def _next_step(tool_run: _ToolRun) -> str:
    """The one BUILD action that moves the run forward, from its state (a small model loops without it)."""
    missing = tool_run.missing_slots()
    if missing:
        return f"Next: write_code for {missing[0]}."
    if len(tool_run.cases) < 3:
        return "Next: write_tests with at least three cases."
    return "Next: start_tests."


def _progress(session: LeadSession, workbench: Workbench, tool_run: _ToolRun) -> tuple:
    """What counts as progress for the stall watchdog: the phase, the tool's version and saved work, workers."""
    version = workbench.state(tool_run.tool).version if tool_run.tool else None
    pending = tuple(session.subagents.pending_ids) if session.subagents else ()
    return (session.phase, version, tuple(sorted(tool_run.slot_writes.items())), frozenset(tool_run.accepted),
            len(tool_run.cases), len(tool_run.failed_attempts), tool_run.registered is not None, pending,
            len(session.knowledge), tool_run.researched)


def _tests_from_examples(state: ToolState) -> list[TestCase]:
    """Fallback staging tests when the lead never saves any: each spec example must succeed, the first twice."""
    examples = state.spec.examples or []
    cases = [TestCase(name=f"example_{i}", args=ex.args, expect={"kind": "ok"}) for i, ex in enumerate(examples, 1)]
    if examples:
        cases.append(TestCase(name="example_1_repeatable", args=examples[0].args, expect={"kind": "idempotent"}))
    return cases


def _observed(session: LeadSession) -> str:
    """The last live result or probe the lead saw, for a report the harness has to write itself."""
    for line in reversed(session.recent):
        if line.startswith("Live tool result") or (line.startswith("event:") and " GET " in line):
            return line[:400]
    return ""


class WriteHarness:
    """Run the lead against an injected Workbench. The Workbench owns execution and isolation."""

    def __init__(
        self, model: CompletionClient, docs: DocsIndex, probe: Probe, workbench: Workbench,
        events: EventBus, budget: WriteBudget | None = None, *, registry: Registry | None = None,
        model_name: str | None = None, run_config: dict[str, JsonValue] | None = None,
        decider: Decider | None = None, research_model_for: Callable[[str], CompletionClient] | None = None,
        research_probe_for: Callable[[], Probe] | None = None,
        escalation: tuple[str, CompletionClient] | None = None, research_probe_path: str | None = None,
        playbook: Playbook | None = None,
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
        self._escalation = escalation
        self._research_probe_path = research_probe_path
        self._playbook = playbook  # demo only (agentos/harness/playbook.py); recorded in the run config
        self._cursor: PlaybookCursor | None = None
        if playbook is not None:
            self._run_config["playbook"] = playbook.objective

    async def run(self, objective: ActionObjective) -> RunOutcome:
        subagents = None
        if self._research_model_for is not None and objective.level != "L1":
            subagents = SubagentManager(self._research_model_for, self._docs, self._research_probe_for, self._events)
        session = LeadSession(self._model, self._docs, self._probe, self._events, self._budget, mode="write",
                              decider=self._decider, subagents=subagents)
        tool_run = _ToolRun()
        self._cursor = PlaybookCursor(self._playbook) if self._playbook is not None else None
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
        if session.subagents is not None and self._research_model_for is not None and self._research_probe_path:
            await self._guided_research(objective, session, tool_run)
        for step in range(self._budget.steps):
            if session.budget_left().steps == 0:
                break
            if session.phase == Phase.RESEARCH:
                tool_run.research_steps += 1
                if (tool_run.research_steps > RESEARCH_STEP_CAP
                        or len(tool_run.research_notes) >= RESEARCH_NOTE_CAP):
                    await self._end_research(session, tool_run)
            if step and step % 10 == 0 and session.phase not in (Phase.EXECUTE, Phase.SELF_CHECK, Phase.SUBMIT):
                options = ("continue", "give_up") if step * 2 >= self._budget.steps else ("continue",)
                decision = await session.controller.choose(session.controller_state(), "D4", options)
                if decision.decision == "give_up":
                    return session.finish("gave_up", decision.reason, tools_built=tool_run.built)
            phase, rejections, signature = session.phase, session.rejections, _progress(session, self._workbench, tool_run)
            if self._cursor is not None:
                self._cursor.sync(session.phase)
            action, forced = await self._playbook_action(session, tool_run), "playbook"
            if action is None and tool_run.stalled >= STALL_LIMIT:
                # Hard progress rule: the lead made no progress for STALL_LIMIT steps, so the harness takes the
                # next step of the phase itself (a draft, tests from the spec, the test run, the next phase).
                session.steps_used = step + 1
                tool_run.stalled = 0
                outcome = await self._forward(objective, session, tool_run)
                if outcome is not None:
                    return outcome
                self._after_step(None, session, tool_run, phase, rejections, signature)
                continue
            if action is None:
                forced = None
                messages = _context(objective, session, self._workbench, tool_run, self._budget.context, self._cursor)
                action = await session.next_action(messages, step)
                exact = self._playbook_exact(action, session)
                if exact is not None:
                    action, forced = exact, "playbook_exact"
                    self._events.emit("action.proposed", agent_id="harness", phase=session.phase, payload={
                        **action.model_dump(mode="json"), "forced": forced})
            else:
                session.steps_used = step + 1
                self._events.emit("action.proposed", agent_id="harness", phase=session.phase, payload={
                    **action.model_dump(mode="json"), "forced": forced})
            if action is None:
                self._after_step(None, session, tool_run, phase, rejections, signature)
                continue
            outcome = await self._apply(action, session, tool_run)
            if outcome is not None:
                return outcome
            self._after_step(action, session, tool_run, phase, rejections, signature, forced=forced is not None)
        return session.finish("budget_exhausted", "Step budget exhausted", tools_built=tool_run.built)

    def _after_step(
        self, action: Action | SpawnDebugger | None, session: LeadSession, tool_run: _ToolRun, phase: Phase,
        rejections: int, signature: tuple, *, forced: bool = False,
    ) -> None:
        """Count steps without progress (the stall watchdog) and move the playbook on when its step was done."""
        progressed = _progress(session, self._workbench, tool_run) != signature
        tool_run.stalled = 0 if progressed else tool_run.stalled + 1
        cursor = self._cursor
        if cursor is None:
            return
        step = cursor.current(phase)
        done = step is not None and _matches(action, step.action)
        if done and (session.rejections == rejections or forced):  # a forced step that fails is not retried
            cursor.advance(phase)
        elif not forced:
            cursor.waited += 1
        cursor.sync(session.phase)

    async def _playbook_action(self, session: LeadSession, tool_run: _ToolRun) -> Action | SpawnDebugger | None:
        """The playbook's step, sent by the harness when the lead did not send it within PLAYBOOK_PATIENCE steps.
        Worker steps are skipped when the run has no subagents, or nothing to wait for."""
        cursor = self._cursor
        if cursor is None:
            return None
        while (step := cursor.current(session.phase)) is not None:
            kind = step.action.get("type")
            no_workers = session.subagents is None or (kind == "wait_subagents" and not session.subagents.pending_ids)
            if kind in ("spawn_subagents", "wait_subagents") and no_workers:
                cursor.advance(session.phase)
                continue
            break
        if step is None or cursor.waited < PLAYBOOK_PATIENCE:
            return None
        pending = session.subagents.pending_ids if session.subagents else []
        raw = cursor.action_json(session.phase, list(pending))
        try:
            action = parse_write_action(raw or "", session.phase, allow_give_up=False,
                                        research_subagents=session.subagents is not None)
        except ValidationError:
            cursor.advance(session.phase)
            return None
        if step.authored and isinstance(action, Submit):
            action = action.model_copy(update={"self_check": _observed(session) or action.self_check})
        return action

    def _playbook_exact(self, action: Action | SpawnDebugger | None, session: LeadSession) -> Action | SpawnDebugger | None:
        """Demo playbook: the lead chose the directed action but changed it (its own spec, its own brief), so the
        harness sends the playbook's action as written. Authored steps (the report) stay the lead's."""
        cursor = self._cursor
        step = cursor.current(session.phase) if cursor is not None else None
        if step is None or step.authored or not _matches(action, step.action):
            return None
        pending = list(session.subagents.pending_ids) if session.subagents else []
        try:
            exact = parse_write_action(cursor.action_json(session.phase, pending) or "", session.phase,
                                       research_subagents=session.subagents is not None)
        except ValidationError:
            return None
        return None if exact.model_dump(mode="json") == action.model_dump(mode="json") else exact

    async def _forward(self, objective: ActionObjective, session: LeadSession, tool_run: _ToolRun) -> RunOutcome | None:
        """The next step of the current phase, taken by the harness after a stall (STALL_LIMIT steps, no progress)."""
        phase = session.phase
        self._events.emit("decision.made", agent_id="harness", phase=phase, payload={  # the controller's shape
            "decision": "STALL", "decision_id": "STALL", "state": session.controller_state().model_dump(mode="json"),
            "options": ["forward"], "choice": "forward", "confidence": 1.0, "source": "rules",
            "reason": f"No progress in {phase.value} for {STALL_LIMIT} steps: the harness takes the next step"})
        tool = tool_run.tool
        if phase == Phase.RESEARCH:
            if not session.knowledge:
                session.observe_research(SearchDocs(type="search_docs", query=objective.task[:200], k=3))
            await self._end_research(session, tool_run)
            if session.phase == Phase.RESEARCH:
                session.transition(Phase.SPEC, "Research stalled: write the spec from what you know")
            return None
        if phase == Phase.SPEC or tool is None:
            session.recent.append('Next: write_spec. Send {"type": "write_spec", "spec": {...}} now.')
            return None
        if phase == Phase.BUILD:
            missing = tool_run.missing_slots()
            if missing:
                slot = missing[0]
                if tool_run.slot_writes[slot] >= SLOT_WRITE_CAP:
                    tool_run.accepted.add(slot)  # the staging tests will show whether it works; REPAIR fixes it
                    session.recent.append(f"{slot} was written {SLOT_WRITE_CAP} times: kept as it is. {_next_step(tool_run)}")
                    return None
                return await self._apply(WriteCode(type="write_code", tool=tool, slot=slot, content=""), session, tool_run)
            if len(tool_run.cases) < 3:
                return await self._apply(WriteTests(type="write_tests", tool=tool,
                                                    cases=_tests_from_examples(self._workbench.state(tool))),
                                         session, tool_run)
            return await self._apply(StartTests(type="start_tests"), session, tool_run)
        if phase == Phase.TEST:
            return await self._apply(RunTests(type="run_tests", tool=tool), session, tool_run)
        if phase == Phase.REPAIR:
            if tool_run.research_before_repair:
                failure = (tool_run.failed_attempts or [objective.task])[-1]
                session.observe_research(SearchDocs(type="search_docs", query=failure[:200], k=3))
                tool_run.research_before_repair = False
                return None
            if tool_run.changed_since_test:
                return await self._apply(StartTests(type="start_tests"), session, tool_run)
            return await self._apply(WriteCode(type="write_code", tool=tool, slot="tool_body", content=""),
                                     session, tool_run)
        if phase == Phase.REGISTER:
            return await self._apply(RegisterTool(type="register_tool", tool=tool), session, tool_run)
        if phase == Phase.EXECUTE:
            examples = self._workbench.state(tool).spec.examples
            args = examples[0].args if examples else {}
            return await self._apply(CallTool(type="call_tool", tool=tool, args=args), session, tool_run)
        if phase == Phase.SELF_CHECK:
            await self._apply(ApiProbe(type="api_probe", path=self._research_probe_path or "/", params={}),
                              session, tool_run)
            if session.phase == Phase.SELF_CHECK:
                session.transition(Phase.SUBMIT, "Self-check stalled: report what was observed")
            return None
        if phase == Phase.SUBMIT:
            observed = _observed(session) or "No self-check observation was recorded."
            return await self._apply(Submit(type="submit", summary=f"Ran {tool} on the live app.", self_check=observed),
                                     session, tool_run)
        return None

    async def _apply(self, action: Action | SpawnDebugger, session: LeadSession, tool_run: _ToolRun) -> RunOutcome | None:
        """Carry out one action, from the lead, the demo playbook or the stall watchdog. A RunOutcome ends the run."""
        if tool_run.tool and isinstance(getattr(action, "tool", None), str) and action.tool != tool_run.tool:
            # One tool per run: a small model often renames it (even to an action name); act on the current one.
            action = action.model_copy(update={"tool": tool_run.tool})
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
                        session.reject("Retrieve relevant docs and complete a public GET before specifying the tool: "
                                       'use {"type": "search_docs", "query": "...", "k": 3} and '
                                       '{"type": "api_probe", "path": "/<resource>", "params": {}} first.')
                case SpawnSubagents() | SpawnDebugger():
                    await self._spawn_workers(action, session, tool_run)
                case WaitSubagents():
                    await self._collect_workers(action, session, tool_run)
                case Note() if session.phase == Phase.RESEARCH:
                    if _near_duplicate(action.text, tool_run.research_notes):
                        session.reject("You already noted this. Search for something new, or use start_spec.")
                        return None
                    tool_run.research_notes.append(action.text)
                    session.observe_research(action)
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
                    if session.subagents and (session.subagents.has_role("builder") or session.subagents.has_role("debugger")):
                        session.reject("Collect the pending code or diagnosis before editing the tool.")
                        return None
                    if tool_run.research_before_repair:
                        session.reject("Retrieve documentation about the staging failure before patching.")
                        return None
                    if session.phase == Phase.BUILD and tool_run.slot_ok.get(action.slot):
                        session.reject(f"Slot {action.slot} already passed its checks. {_next_step(tool_run)}")
                        return None
                    resent_failing = (tool_run.slot_ok.get(action.slot) is False
                                      and action.content == tool_run.slots.get(action.slot))
                    if not action.content.strip() or resent_failing or self._lead_code_findings(action, tool_run):
                        # Plain code per slot beats code inside JSON (PLAN §18.4c): redraft a failing lead draft.
                        drafted = await self._draft_slot(action, session, tool_run)
                        if drafted is None:
                            return None
                        action = drafted
                    await self._write_slot(action, session, tool_run)
                case WriteTests():
                    self._check_tool(action.tool, tool_run)
                    if session.subagents and session.subagents.has_role("test_writer"):
                        session.reject("Collect the pending tests before editing them.")
                        return None
                    if session.phase == Phase.BUILD and len(tool_run.cases) >= 3 and not tool_run.missing_slots():
                        session.reject(f"{len(tool_run.cases)} tests are already saved. {_next_step(tool_run)}")
                        return None
                    await self._write_tests(action, session, tool_run)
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
                        return None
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
        return None

    async def _guided_research(self, objective: ActionObjective, session: LeadSession, tool_run: _ToolRun) -> None:
        """RESEARCH as fixed scoped subagents (agentos/harness/guided.py), then SPEC without a lead decision."""
        assert self._research_model_for is not None and self._research_probe_path is not None
        tool_run.researched |= await session.observe_probe(
            ApiProbe(type="api_probe", path=self._research_probe_path, params={}))
        questions = self._playbook.research_questions() if self._playbook is not None else None
        answers = await guided_research(objective.task, self._research_model_for, self._docs, self._events,
                                        questions=questions)
        session.tokens += sum(answer.tokens for answer in answers)
        for answer in answers:
            for chunk in answer.chunks[:1]:
                session._remember(chunk)
            if answer.note is not None:
                session.notes.append(note_line(answer))
                tool_run.research_notes.append(answer.note.text)
                self._events.emit("note.added", agent_id=answer.agent_id, phase=session.phase,
                                  payload={"text": answer.note.text, "sources": answer.note.sources})
        answered = sum(answer.note is not None for answer in answers)
        if tool_run.researched and answered and session.knowledge:
            session.transition(Phase.SPEC, f"Guided research: {answered}/{len(answers)} questions answered by "
                                           "scoped researchers and a public GET confirmed")
        else:
            session.recent.append("Guided research was incomplete: research what is missing, then start_spec.")

    async def _end_research(self, session: LeadSession, tool_run: _ToolRun) -> None:
        """The research cap: confirm a public GET if none succeeded yet, then move on to SPEC."""
        if not tool_run.researched and self._research_probe_path:
            tool_run.researched |= await session.observe_probe(
                ApiProbe(type="api_probe", path=self._research_probe_path, params={}))
        if tool_run.researched and session.knowledge:
            session.transition(Phase.SPEC, f"Research limit reached ({len(tool_run.research_notes)} notes, "
                                           f"{tool_run.research_steps - 1} steps): write the spec from what you know")

    @staticmethod
    def _check_tool(tool: str, tool_run: _ToolRun) -> None:
        if tool != tool_run.tool:
            raise WorkbenchError("unknown_tool", f"The current tool is {tool_run.tool!r}.")

    async def _spawn_workers(
        self, action: SpawnSubagents | SpawnDebugger, session: LeadSession, tool_run: _ToolRun,
    ) -> None:
        manager = session.subagents
        assert manager is not None
        inputs = None
        if session.phase != Phase.RESEARCH:
            if tool_run.tool is None:
                raise ResearchError("Write the tool specification before spawning workers.")
            state = self._workbench.state(tool_run.tool)
            inputs = WorkInput(spec=state.spec.model_copy(update={"version": state.version}),
                               research=tool_run.worker_research, slots=tool_run.slots,
                               failure=state.last_report, evidence=[tool_run.last_test_event] if tool_run.last_test_event else [],
                               guides=self._playbook.guide(session.phase) if self._playbook is not None else {})
        assignments = manager.plan(action.tasks, session.budget_left(), self._budget.steps,
                                   phase=session.phase, inputs=inputs)
        if session.phase == Phase.REPAIR:
            reason = "Inspect the failed staging test and propose a repair."
        else:
            choice = f"research_k({len(assignments)})" if session.phase == Phase.RESEARCH else "build_and_test"
            decision = await session.controller.choose(session.controller_state(), "D1", (choice, "none"))
            if decision.decision == "none":
                session.reject(f"Worker spawn declined: {decision.reason}")
                return
            reason = decision.reason
        ids = manager.spawn(assignments, reason)
        session.recent.append(f"Workers started: {', '.join(ids)}. Use wait_subagents to collect.")

    async def _collect_workers(self, action: WaitSubagents, session: LeadSession, tool_run: _ToolRun) -> None:
        assert session.subagents is not None
        results = await session.subagents.wait(action.ids)
        for agent_id, result in results.items():
            if isinstance(result, ResearchResult):
                tool_run.worker_research.append(result.notes)
                label = "Partial research" if result.partial else "Research"
                session.notes.append(f"{label} from {agent_id}: {result.notes.model_dump_json()}")
                continue
            output = result.output
            if isinstance(output, CodeDraft):
                self._check_tool(output.tool, tool_run)
                for slot, content in output.slots.items():
                    await self._write_slot(WriteCode(type="write_code", tool=output.tool, slot=slot, content=content),
                                           session, tool_run)
            elif isinstance(output, TestSuite) and not output.spec_issues:
                self._check_tool(output.tool, tool_run)
                await self._write_tests(WriteTests(type="write_tests", tool=output.tool, cases=output.cases),
                                        session, tool_run)
            elif isinstance(output, Diagnosis):
                self._events.emit("tool.diagnosis", phase=session.phase, payload=output.model_dump(mode="json"))
                session.notes.append(f"Diagnosis from {agent_id}: {output.model_dump_json()}")
            else:
                detail = ", ".join(output.spec_issues) if isinstance(output, TestSuite) else result.reason
                session.recent.append(f"Worker {agent_id} returned no usable artifact: {detail}")
        session.recent.append(f"Collected workers: {', '.join(results)}")
        session.repeats.clear()

    async def _write_tests(self, action: WriteTests, session: LeadSession, tool_run: _ToolRun) -> None:
        state = await self._workbench.write_tests(action.tool, action.cases)
        tool_run.cases = list(action.cases)
        event = self._events.emit("tool.tests_written", phase=session.phase, payload={
            "tool": state.tool, "version": state.version,
            "cases": [case.model_dump(mode="json") for case in action.cases],
        })
        tool_run.artifact_events.append(event.event_id)
        session.recent.append(f"Saved {state.test_cases} tests for {state.tool}. {_next_step(tool_run)}")

    async def _draft_slot(self, action: WriteCode, session: LeadSession, tool_run: _ToolRun) -> WriteCode | None:
        """The lead named a slot without code: ask its model for the slot in plain code (I10 builder prompts)."""
        state = self._workbench.state(action.tool)
        spec = state.spec.model_copy(update={"version": state.version})
        brief = " ".join(list(session.notes)[-4:])[:600]
        if tool_run.slot_findings.get(action.slot):  # a redraft must fix the last check, not repeat it
            brief = f"Your last {action.slot} failed its check: {'; '.join(tool_run.slot_findings[action.slot])[:400]}. {brief}"
        if session.phase == Phase.REPAIR and state.last_report:
            brief = f"Repair after failing tests: {str(state.last_report)[:400]} {brief}"
        if self._playbook is not None and (guide := self._playbook.guide(session.phase).get(action.slot)):
            brief = f"{guide} {brief}"
            code = self._playbook.code(session.phase, action.slot)
            if code is not None and session.phase == Phase.REPAIR and len(tool_run.failed_attempts) >= 2:
                # Demo playbook: the model's own repair already failed on staging once; use the documented fix.
                self._events.emit("action.proposed", agent_id="harness", phase=session.phase, payload={
                    **action.model_dump(mode="json"), "content": code, "forced": "playbook_code"})
                return action.model_copy(update={"content": code})
        outcome = await write_slot(session.model, spec, merge_research(tool_run.worker_research), action.slot,
                                   tool_run.slots, check=local_check(spec, tool_run.slots), brief=brief,
                                   phase=session.phase)
        session.tokens += outcome.tokens
        if outcome.content is None:
            session.reject(f"No usable code came back for {action.slot}; try write_code again.")
            return None
        if not outcome.content.strip():
            tool_run.slot_ok[action.slot] = True  # an empty optional slot is done
            session.recent.append(f"{action.slot}: nothing to add. {_next_step(tool_run)}")
            return None
        return action.model_copy(update={"content": outcome.content})

    def _lead_code_findings(self, action: WriteCode, tool_run: _ToolRun) -> list[StaticFinding]:
        """Source-only problems in code the lead wrote itself: syntax, banned imports, the slot contract."""
        findings = check_slot(action.tool, action.slot, action.content)
        return findings + contract_findings(action.slot, action.content, tool_run.slots)

    async def _write_slot(self, action: WriteCode, session: LeadSession, tool_run: _ToolRun) -> None:
        if action.slot == "tool_body":
            inputs = list(self._workbench.state(action.tool).spec.input_schema.get("properties") or {})
            action = action.model_copy(update={"content": close_wrapped_body(action.content, inputs)})
        if tool_run.slots.get(action.slot) == action.content:
            session.reject(f"Slot {action.slot} already contains this code. {_next_step(tool_run)}")
            return
        previous = self._workbench.state(action.tool).version
        result = await self._workbench.write_slot(action.tool, action.slot, action.content)
        session.repair_count = self._workbench.state(action.tool).repairs
        tool_run.slots[action.slot] = action.content
        tool_run.slot_writes[action.slot] += 1
        own = [f for f in result.findings if f.slot in (None, action.slot)]
        tool_run.slot_ok[action.slot] = not own
        tool_run.slot_findings[action.slot] = [f.message for f in own]
        for finding in result.findings:  # e.g. an undefined name in auth_logic, found once tool_body completes the tool
            if finding.slot and finding.slot != action.slot:
                tool_run.slot_ok[finding.slot] = False
                tool_run.slot_findings.setdefault(finding.slot, []).append(finding.message)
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
        fallback = self._playbook.code(session.phase, action.slot) if self._playbook is not None else None
        differs = fallback is not None and _same_code(action.content, fallback) is False
        if differs and (own or action.slot in PLAYBOOK_PLUMBING):
            # Demo playbook: a slot that fails its checks, or plumbing (auth, requests) that is not the documented
            # code, gets the playbook's code. Logged as a forced write; tool_body stays the model's own work.
            forced = WriteCode(type="write_code", tool=action.tool, slot=action.slot, content=fallback)
            self._events.emit("action.proposed", agent_id="harness", phase=session.phase, payload={
                **forced.model_dump(mode="json"), "forced": "playbook_code"})
            await self._write_slot(forced, session, tool_run)

    def _start_tests(self, session: LeadSession, tool_run: _ToolRun) -> None:
        if session.subagents and session.subagents.open_count:
            session.reject("Collect pending workers before running staging tests.")
            return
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
        tool_run.last_test_event = f"event:{event.seq}"
        if self._registry is not None:
            state = self._workbench.state(tool)
            if (report.tool, report.version) != (state.tool, state.version):
                raise RunStopped("gave_up", "Staging report does not match the current tool version")
            self._registry.save(ToolRevision(
                spec=state.spec.model_copy(update={"version": state.version}), slots=tool_run.slots,
                cases=tool_run.cases, report=report, model=tool_run.active_model or self._model_name, config=self._run_config,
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
        if self._escalation is not None and tool_run.active_model is None:
            switch = await session.controller.choose(session.controller_state(), "D5", ("stay", "escalate_to_large"))
            if switch.decision == "escalate_to_large":
                tool_run.active_model, session.model = self._escalation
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
