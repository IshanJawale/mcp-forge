"""Typed builder, test writer, and debugger outputs. The lead owns Workbench changes."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Literal

from pydantic import BaseModel, ValidationError

from agentos.builder.template import RESERVED
from agentos.controller import BudgetLeft
from agentos.events import EventBus
from agentos.llm import CompletionClient, LLMError
from agentos.schemas.actions import Phase, SubagentTask
from agentos.schemas.results import CodeDraft, Diagnosis, ResearchNotes, TestSuite
from agentos.schemas.tools import SLOT_NAMES, SlotName, ToolSpec
from agentos.subagents.builder import write_slots
from agentos.subagents.prompting import (
    NONE,
    fill,
    load_prompt,
    slots_block,
    spec_block,
    test_writer_prompt,
)

Role = Literal["builder", "test_writer", "debugger"]


class WorkInput(BaseModel):
    spec: ToolSpec
    research: list[ResearchNotes]
    slots: dict[SlotName, str] | None = None
    failure: str | None = None
    evidence: list[str] = []
    guides: dict[SlotName, str] = {}  # per-slot directions from a demo playbook; empty otherwise


class ToolWorkerResult(BaseModel):
    output: CodeDraft | TestSuite | Diagnosis | None = None
    partial: bool
    usage: BudgetLeft
    reason: str | None = None


_SCHEMAS = {"builder": CodeDraft, "test_writer": TestSuite, "debugger": Diagnosis}
_RESERVED_LIST = ", ".join(sorted(RESERVED))


def merge_research(items: list[ResearchNotes]) -> ResearchNotes | None:
    if not items:
        return None
    if len(items) == 1:
        return items[0]
    return ResearchNotes(
        endpoints=[ep for item in items for ep in item.endpoints],
        auth=" | ".join(dict.fromkeys(item.auth for item in items if item.auth)),
        pagination=" | ".join(dict.fromkeys(item.pagination for item in items if item.pagination)),
        limits=" | ".join(dict.fromkeys(item.limits for item in items if item.limits)),
        conventions=" | ".join(dict.fromkeys(item.conventions for item in items if item.conventions)),
        gotchas=list(dict.fromkeys(g for item in items for g in item.gotchas)),
        contradictions=list(dict.fromkeys(c for item in items for c in item.contradictions)),
        sources=list(dict.fromkeys(s for item in items for s in item.sources)),
    )


def _system_prompt(role: Role, task: SubagentTask, inputs: WorkInput) -> str:
    if role == "test_writer":
        return test_writer_prompt(
            inputs.spec, merge_research(inputs.research), brief=task.brief, allowed_actions=("submit_tests",),
        )
    if role == "debugger":
        return fill(load_prompt("debugger"), {
            "allowed_actions": "submit_diagnosis",
            "brief": task.brief,
            "spec": spec_block(inputs.spec),
            "code": slots_block(inputs.slots or {}, show_code=True),
            "failures": (inputs.failure or "")[:800] or NONE,
            "observations": ", ".join(inputs.evidence) or NONE,
            "history": NONE,
        })
    raise ValueError("the builder writes slot by slot (agentos.subagents.builder), not with one JSON prompt")


def repair_slots(brief: str, slots: dict[SlotName, str] | None) -> list[SlotName] | None:
    """On a repair, the slots the brief names (from the debugger's fix plan); None means every slot."""
    if not slots:
        return None
    named = [s for s in SLOT_NAMES if re.search(rf"\b{s}\b", brief)]
    return named or None


async def _build(agent_id: str, task: SubagentTask, inputs: WorkInput, budget: BudgetLeft,
                 model: CompletionClient, events: EventBus) -> ToolWorkerResult:
    """The builder: one plain-code call per slot (I10), checked locally, returned as one CodeDraft."""
    only = repair_slots(task.brief, inputs.slots)
    brief = task.brief if not inputs.failure else f"{task.brief} Last test failures: {inputs.failure[:400]}"
    slots, outcomes = await write_slots(
        model, inputs.spec, merge_research(inputs.research), existing=inputs.slots or {}, only=only, brief=brief,
        phase=Phase.REPAIR if inputs.slots else Phase.BUILD, events=events, agent_id=agent_id,
        token_budget=budget.generated_tokens, guides=inputs.guides,
    )
    usage = BudgetLeft(steps=sum(o.attempts for o in outcomes), generated_tokens=sum(o.tokens for o in outcomes), probes=0)
    changed = {o.slot: slots[o.slot] for o in outcomes if o.content}
    if not changed:
        return ToolWorkerResult(partial=True, reason="The builder produced no usable slot code.", usage=usage)
    draft = CodeDraft(tool=inputs.spec.tool_name, version=inputs.spec.version, slots=changed)
    failed = [o.slot for o in outcomes if not o.ok]
    return ToolWorkerResult(output=draft, partial=bool(failed), usage=usage,
                            reason=f"Slots with open findings: {', '.join(failed)}" if failed else None)


async def do_tool_work(
    agent_id: str, task: SubagentTask, inputs: WorkInput, budget: BudgetLeft, timeout_s: float,
    model: CompletionClient, events: EventBus,
) -> ToolWorkerResult:
    role = task.archetype
    if role == "builder":
        try:
            async with asyncio.timeout(timeout_s):
                return await _build(agent_id, task, inputs, budget, model, events)
        except TimeoutError:
            return ToolWorkerResult(partial=True, reason="Worker timed out.",
                                    usage=BudgetLeft(steps=0, generated_tokens=0, probes=0))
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
                        {"role": "system", "content": _system_prompt(role, task, inputs)},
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
