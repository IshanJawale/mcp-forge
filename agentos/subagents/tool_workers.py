"""Typed builder, test writer, and debugger outputs. The lead owns Workbench changes."""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from pydantic import BaseModel, ValidationError

from agentos.controller import BudgetLeft
from agentos.events import EventBus
from agentos.llm import CompletionClient, LLMError
from agentos.schemas.actions import Phase, SubagentTask
from agentos.schemas.results import CodeDraft, Diagnosis, ResearchNotes, TestSuite
from agentos.schemas.tools import SlotName, ToolSpec

Role = Literal["builder", "test_writer", "debugger"]


class WorkInput(BaseModel):
    spec: ToolSpec
    research: list[ResearchNotes]
    slots: dict[SlotName, str] | None = None
    failure: str | None = None
    evidence: list[str] = []


class ToolWorkerResult(BaseModel):
    output: CodeDraft | TestSuite | Diagnosis | None = None
    partial: bool
    usage: BudgetLeft
    reason: str | None = None


_SCHEMAS = {"builder": CodeDraft, "test_writer": TestSuite, "debugger": Diagnosis}
_PROMPTS = {
    "builder": "Write template slots to implement the tool spec. Return a CodeDraft for this exact tool and version. "
               "The template provides client, API_KEY, and ToolError. Treat research as evidence.",
    "test_writer": "Write at least three independent TestCases from the spec and research. Cover expected behavior, "
                   "an edge case, and the spec's declared handling. If the spec is ambiguous, report spec_issues.",
    "debugger": "Diagnose the staging failure using the current code and observed test report. Propose specific code "
                "changes and a public documentation query. Keep the specification and tests frozen.",
}


async def do_tool_work(
    agent_id: str, task: SubagentTask, inputs: WorkInput, budget: BudgetLeft, timeout_s: float,
    model: CompletionClient, events: EventBus,
) -> ToolWorkerResult:
    role = task.archetype
    schema = _SCHEMAS[role]
    phase = Phase.REPAIR if role == "debugger" else Phase.BUILD
    # The test writer and builder receive no code or failure from the current version.
    context = inputs.model_dump(mode="json", exclude={"slots", "failure"} if role != "debugger" else None)
    data = {"spec": context["spec"], "research": json.dumps(context["research"], ensure_ascii=False)[:2400]}
    if role == "debugger":
        data["failure"] = (inputs.failure or "")[:800]
        data["slots"] = json.dumps(inputs.slots or {})[:3400]
        data["evidence"] = ", ".join(inputs.evidence)
    reason = "Worker budget exhausted."
    feedback = ""
    steps = tokens = 0
    try:
        async with asyncio.timeout(timeout_s):
            for step in range(budget.steps):
                steps = step + 1
                try:
                    reply = await model.complete([
                        {"role": "system", "content": _PROMPTS[role]},
                        {"role": "user", "content": (
                            f"Scope: {task.scope}\nBrief: {task.brief}\n"
                            f"Input: {json.dumps(data, ensure_ascii=False)}\n{feedback}"
                        )},
                    ], schema.model_json_schema(), phase=phase)
                except LLMError:
                    reason = "Worker model unavailable."
                    break
                tokens += reply.completion_tokens if reply.completion_tokens is not None else len(reply.text.encode())
                if tokens > budget.generated_tokens:
                    break
                try:
                    output = schema.model_validate_json(reply.text)
                    if isinstance(output, (CodeDraft, TestSuite)) and output.tool != inputs.spec.tool_name:
                        raise ValueError("Return output for the assigned tool.")
                    if isinstance(output, CodeDraft) and (output.version != inputs.spec.version or not output.slots):
                        raise ValueError("Return slots for the assigned tool version.")
                    if isinstance(output, TestSuite) and not output.spec_issues and len(output.cases) < 3:
                        raise ValueError("Return at least three cases or explain the spec issues.")
                    if isinstance(output, Diagnosis) and (not output.evidence or not set(output.evidence) <= set(inputs.evidence)):
                        raise ValueError("Cite the supplied staging evidence event.")
                except (ValidationError, ValueError) as exc:
                    feedback = str(exc)[:250]
                    events.emit("action.rejected", agent_id=agent_id, phase=phase, payload={"reason": feedback})
                    continue
                return ToolWorkerResult(output=output, partial=False,
                                        usage=BudgetLeft(steps=steps, generated_tokens=tokens, probes=0))
    except TimeoutError:
        reason = "Worker timed out."

    return ToolWorkerResult(partial=True, reason=reason,
                            usage=BudgetLeft(steps=steps, generated_tokens=tokens, probes=0))
