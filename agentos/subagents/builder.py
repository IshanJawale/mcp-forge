"""Slot-by-slot plain-code builder (TEAM I10, PLAN §13.3, AGENT.md §4.2).

One model call per template slot, in BUILD_ORDER: the system prompt is `builder_prompt` (spec, notes,
slots written so far, LAST CHECK), the user turn names the slot and its contract (`builder_step`), and the
reply is plain Python code, not JSON. `imports_extra` is a grammar-constrained menu instead. A slot whose
check finds problems is retried once with those findings. The prompt eval measured this shape at 100%
slot parse on the 0.8B model, against 40% for slots inside a JSON action.

Who checks a slot is the caller's choice (`SlotCheck`): the lead writes through the Workbench, so its
check *is* the write; a builder subagent checks locally (render + parse only, nothing executes) and
returns a `CodeDraft` for the lead to write.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field

from agentos.builder.template import check as template_check
from agentos.events import EventBus
from agentos.limits import builder_config
from agentos.llm import CompletionClient, LLMError, LLMResult
from agentos.schemas.actions import Phase
from agentos.schemas.results import ResearchNotes
from agentos.schemas.tools import SlotName, StaticFinding, ToolSpec
from agentos.subagents.prompting import (
    BUILD_ORDER,
    SLOT_MAX_TOKENS,
    builder_prompt,
    builder_step,
    contract_findings,
    extract_code,
    imports_content,
    imports_schema,
    imports_step,
)

SlotCheck = Callable[[SlotName, str], Awaitable[list[StaticFinding]]]


@dataclass
class SlotOutcome:
    slot: SlotName
    content: str | None  # None: the model gave no usable code; "": the slot has nothing to add
    findings: list[StaticFinding] = field(default_factory=list)
    attempts: int = 0
    tokens: int = 0

    @property
    def ok(self) -> bool:
        return self.content is not None and not self.findings


def tuned(model: CompletionClient, slot: SlotName) -> CompletionClient:
    """A client with the slot's output budget, plus the code repeat penalty for free-code slots."""
    tune = getattr(model, "tuned", None)
    if tune is None:  # fakes and recorded clients take no per-call settings
        return model
    penalty = None if slot == "imports_extra" else builder_config().code_repeat_penalty
    return tune(max_tokens=SLOT_MAX_TOKENS[slot], repeat_penalty=penalty)


def _tokens(res: LLMResult) -> int:
    return res.completion_tokens if res.completion_tokens is not None else len(res.text.encode())


def _reply_code(res: LLMResult) -> str | None:
    """Plain code from a reply; None for an empty reply cut off by the token cap."""
    code = extract_code(res.text)
    if res.finish_reason == "length" and not code.strip():
        return None
    return code


async def write_slot(
    model: CompletionClient, spec: ToolSpec, notes: ResearchNotes | None, slot: SlotName,
    written: Mapping[str, str], *, check: SlotCheck, brief: str = "",
    last_check: Iterable[StaticFinding] | None = None, phase: Phase = Phase.BUILD,
) -> SlotOutcome:
    """Ask for one slot, check it, retry once with the findings. `written` is not modified."""
    llm = tuned(model, slot)
    menu = slot == "imports_extra"
    outcome = SlotOutcome(slot=slot, content=None)
    findings = list(last_check or [])
    others = {k: v for k, v in written.items() if k != slot}
    for _attempt in range(2):
        outcome.attempts += 1
        system = builder_prompt(spec, notes, others, last_check=findings, brief=brief)
        user, schema = (imports_step(others), imports_schema()) if menu else (builder_step(spec, slot), None)
        try:
            res = await llm.complete([{"role": "system", "content": system}, {"role": "user", "content": user}],
                                     schema, phase=phase)
        except LLMError:
            return outcome
        outcome.tokens += _tokens(res)
        content = imports_content(res.text) if menu else _reply_code(res)
        if content is None:
            return outcome
        outcome.content = content
        if not content.strip():
            outcome.findings = []
            return outcome
        own = [f for f in await check(slot, content) if f.slot in (None, slot)]
        own += contract_findings(slot, content, others)
        outcome.findings = own
        if not own:
            return outcome
        findings = own  # retry once with them in LAST CHECK
    return outcome


def local_check(spec: ToolSpec, written: Mapping[str, str]) -> SlotCheck:
    """A source-only check for workers that do not own the Workbench: render with the new slot, parse."""

    async def run(slot: SlotName, content: str) -> list[StaticFinding]:
        _, findings = template_check(spec, {**written, slot: content})
        return findings

    return run


async def write_slots(
    model: CompletionClient, spec: ToolSpec, notes: ResearchNotes | None, *, existing: Mapping[str, str] | None = None,
    only: Iterable[SlotName] | None = None, brief: str = "", last_check: Iterable[StaticFinding] | None = None,
    phase: Phase = Phase.BUILD, events: EventBus | None = None, agent_id: str = "builder",
    token_budget: int | None = None, guides: Mapping[str, str] | None = None,
) -> tuple[dict[SlotName, str], list[SlotOutcome]]:
    """Write `only` (default: every slot, in BUILD_ORDER) on top of `existing`, each checked locally.
    Returns the full slot map and one outcome per slot attempted."""
    slots: dict[SlotName, str] = dict(existing or {})
    wanted = set(only) if only is not None else set(BUILD_ORDER)
    outcomes: list[SlotOutcome] = []
    used = 0
    for slot in BUILD_ORDER:
        if slot not in wanted:
            continue
        if token_budget is not None and used >= token_budget:
            break
        prior = [f for f in (last_check or []) if f.slot in (None, slot)]
        guide = (guides or {}).get(slot)  # a demo playbook's direction for this slot (agentos/harness/playbook.py)
        outcome = await write_slot(model, spec, notes, slot, slots, check=local_check(spec, slots),
                                   brief=f"{guide} {brief}".strip() if guide else brief, last_check=prior, phase=phase)
        used += outcome.tokens
        outcomes.append(outcome)
        if outcome.content is not None:
            slots[slot] = outcome.content
        if events is not None:
            events.emit("tool.static_check", agent_id=agent_id, phase=phase, payload={
                "tool": spec.tool_name, "slot": slot, "draft": True, "ok": outcome.ok, "attempts": outcome.attempts,
                "findings": [f"{f.rule}: {f.message}"[:160] for f in outcome.findings],
            })
    return slots, outcomes
