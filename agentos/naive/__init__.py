"""Unconstrained ReAct baseline using the shared ShopSim sandbox (PLAN §9.6).

Owner: Soham (TEAM.md S10).
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
from collections import deque
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from agentos.builder.workbench import Workbench, WorkbenchError
from agentos.events import EventBus
from agentos.harness.readonly import AnswerObjective
from agentos.harness.session import Probe, RunBudget
from agentos.harness.shop_probe import ProbeError
from agentos.harness.write import ActionObjective
from agentos.llm import CompletionClient, LLMError
from agentos.rag.index import DocsError, DocsIndex
from agentos.schemas.actions import (
    ApiProbe,
    CallTool,
    GiveUp,
    RegisterTool,
    RunTests,
    SearchDocs,
    Submit,
    WriteSpec,
    WriteTests,
)
from agentos.schemas.results import RunOutcome
from agentos.schemas.tools import SlotName

_REPLY = re.compile(r"^Action:[ \t]*(\w+)[ \t]*\r?\nAction Input:[ \t]*(.*)\Z", re.M | re.S)


class WriteFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["write_file"]
    tool: str
    source: str


BaselineAction = Annotated[
    ApiProbe | CallTool | GiveUp | RegisterTool | RunTests | SearchDocs | Submit | WriteFile | WriteSpec | WriteTests,
    Field(discriminator="type"),
]
_ACTION = TypeAdapter(BaselineAction)


def parse_reply(reply: str) -> BaselineAction:
    match = _REPLY.search(reply.strip())
    if match is None:
        raise ValueError("Use Action and Action Input lines.")
    arguments = json.loads(match[2])
    if not isinstance(arguments, dict) or "type" in arguments:
        raise ValueError("Action Input must be a JSON object without a type field.")
    return _ACTION.validate_python({"type": match[1], **arguments})


def source_slots(tool: str, source: str) -> dict[SlotName, str]:
    """Accept one Python module and map its source into the broker's checked sandbox envelope."""
    tree = ast.parse(source)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == tool]
    if len(functions) != 1 or functions[0].decorator_list:
        raise ValueError(f"Define exactly one plain function named {tool}.")
    function = functions[0]
    imports, helpers = [], []
    for statement in tree.body:
        if statement is function:
            continue
        (imports if isinstance(statement, ast.Import | ast.ImportFrom) else helpers).append(ast.unparse(statement))
    body = ast.unparse(ast.Module(body=function.body, type_ignores=[]))
    return {"imports_extra": "\n".join(imports), "helpers": "\n\n".join(helpers), "tool_body": body}


class NaiveHarness:
    def __init__(
        self, model: CompletionClient, docs: DocsIndex, probe: Probe, events: EventBus, *,
        corpus: Path, budget: RunBudget, workbench: Workbench | None = None,
    ) -> None:
        self._model = model
        self._docs = docs
        self._probe = probe
        self._events = events
        self._budget = budget
        self._workbench = workbench
        self._docs_text = "\n\n".join(
            f"{page.relative_to(corpus)}\n{page.read_text(encoding='utf-8')}" for page in sorted(corpus.rglob("*.md"))
        )[:16_000]

    async def run(self, objective: AnswerObjective | ActionObjective) -> RunOutcome:
        self._events.emit("session.started", payload={"objective_id": objective.id, "mode": "naive",
                                                     "budget": self._budget.model_dump(mode="json")})
        built: list[str] = []
        try:
            async with asyncio.timeout(self._budget.time_s):
                return await self._loop(objective, built)
        except TimeoutError:
            return self._finish("budget_exhausted", "Wall time budget exhausted. Inspect live state after any live call.", built)
        except LLMError as exc:
            return self._finish("gave_up", str(exc), built)

    def _finish(self, status: Literal["gave_up", "budget_exhausted"], reason: str, tools: list[str]) -> RunOutcome:
        self._events.emit("run.gave_up", payload={"reason": reason, "status": status})
        return RunOutcome(status=status, summary=reason, self_check="", tools_built=tools)

    async def _loop(self, objective: AnswerObjective | ActionObjective, built: list[str]) -> RunOutcome:
        recent: deque[str] = deque(maxlen=6)
        tokens = probes = 0
        attempted_live = False
        public_actions = "search_docs(query), api_probe(path, params), submit(summary, self_check, answer_json), give_up(reason)"
        if self._workbench is not None:
            public_actions += (
                ", write_spec(spec), write_file(tool, source), write_tests(tool, cases), run_tests(tool), "
                "register_tool(tool), call_tool(tool, args). Write one Python module with a plain tool function "
                "matching the spec. The sandbox provides client, API_KEY, and ToolError."
            )
        for _ in range(self._budget.steps):
            reply = await self._model.complete([
                {"role": "system", "content": (
                    "Act on the objective. Respond in plain text with Thought, Action, and Action Input lines. "
                    "Action Input is a JSON object. Use only these actions: " + public_actions
                )},
                {"role": "user", "content": (
                    f"Objective: {objective.task}\nPublic docs:\n{self._docs_text}\n\n"
                    f"Recent observations:\n" + "\n".join(recent)
                )},
            ])
            tokens += reply.completion_tokens if reply.completion_tokens is not None else len(reply.text)
            if tokens > self._budget.generated_tokens:
                return self._finish("budget_exhausted", "Generated token budget exhausted.", built)
            try:
                action = parse_reply(reply.text)
            except ValueError:
                self._events.emit("action.rejected", payload={"reason": "Unparseable response"})
                recent.append("Invalid action. Use the response format.")
                continue
            self._events.emit("action.proposed", payload=action.model_dump(mode="json"))
            try:
                match action:
                    case Submit():
                        answer = objective.validate_answer(action.answer_json or "") if isinstance(objective, AnswerObjective) else None
                        self._events.emit("run.submitted", payload={"summary": action.summary, "self_check": action.self_check,
                                                                    "answer": json.loads(answer) if answer else None})
                        return RunOutcome(status="submitted", summary=action.summary, self_check=action.self_check,
                                          answer_json=answer, tools_built=built)
                    case GiveUp():
                        return self._finish("gave_up", action.reason, built)
                    case SearchDocs():
                        recent.append("\n".join(chunk.text for chunk in self._docs.search(action.query, min(action.k, 4)))[:1500])
                    case ApiProbe():
                        if probes >= self._budget.probes:
                            return self._finish("budget_exhausted", "Public GET budget exhausted.", built)
                        probes += 1
                        observation = await self._probe.get(action.path, action.params)
                        self._events.emit("api.probe", payload={"path": action.path, "params": action.params,
                                                               "observation": observation})
                        recent.append(json.dumps(observation)[:1500])
                    case CallTool():
                        if self._workbench is None:
                            raise ValueError("Action unavailable.")
                        if attempted_live:
                            return self._finish("gave_up", "Live call already attempted. Inspect live state.", built)
                        attempted_live = True
                        self._events.emit("tool.called", payload={"tool": action.tool, "target": "live", "args": action.args})
                        result = await self._workbench.call_tool(action.tool, action.args, target="live")
                        self._events.emit("tool.result", payload=result.model_dump(mode="json"))
                        if not result.ok:
                            return self._finish("gave_up", "Live call failed. Inspect live state.", built)
                        recent.append(result.model_dump_json()[:1500])
                    case _:
                        recent.append(await self._build(action, built))
            except (ValueError, SyntaxError, ValidationError, WorkbenchError, ProbeError, DocsError) as exc:
                if isinstance(action, CallTool) and attempted_live:
                    return self._finish("gave_up", "Live call was refused or failed. Inspect live state.", built)
                message = str(exc)[:500]
                self._events.emit("action.rejected", payload={"reason": message})
                recent.append("Action failed: " + message)
        return self._finish("budget_exhausted", "Step budget exhausted.", built)

    async def _build(self, action: WriteSpec | WriteFile | WriteTests | RunTests | RegisterTool, built: list[str]) -> str:
        workbench = self._workbench
        if workbench is None:
            raise ValueError("Action unavailable.")
        match action:
            case WriteSpec():
                state = await workbench.write_spec(action.spec.model_copy(update={"version": "0.1.0"}))
                self._events.emit("tool.spec_written", payload=state.model_dump(mode="json"))
                return f"Saved specification for {state.tool}."
            case WriteFile():
                checks = []
                for slot, content in source_slots(action.tool, action.source).items():
                    # Replace removed optional slots as well as written slots.
                    check = await workbench.write_slot(action.tool, slot, content or "# empty")
                    self._events.emit("tool.static_check", payload=check.model_dump(mode="json"))
                    checks.extend(item.message for item in check.findings)
                return "\n".join(checks)[:1500] or "Saved module."
            case WriteTests():
                state = await workbench.write_tests(action.tool, action.cases)
                self._events.emit("tool.tests_written", payload=state.model_dump(mode="json"))
                return f"Saved {state.test_cases} tests."
            case RunTests():
                report = await workbench.run_tests(action.tool)
                self._events.emit("tool.test_run", payload={**report.model_dump(mode="json"), "passed": report.passed})
                return report.model_dump_json()[:1500]
            case RegisterTool():
                registered = await workbench.register(action.tool)
                self._events.emit("tool.registered", payload=registered.model_dump(mode="json"))
                built.append(f"{registered.tool}@{registered.version}")
                return f"Registered {built[-1]}."
