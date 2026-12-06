"""Model actions, phase validation, and JSON Schemas (AGENT.md §2)."""

from __future__ import annotations

import json
import re
from enum import StrEnum
from functools import lru_cache, reduce
from operator import or_
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from agentos.schemas.tools import SlotName, TestCase, ToolSpec

Archetype = Literal["researcher", "builder", "test_writer", "debugger"]
PUBLIC_RESOURCE_PATTERN = r"^/[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$"


class Phase(StrEnum):
    RESEARCH = "RESEARCH"
    SPEC = "SPEC"
    BUILD = "BUILD"
    TEST = "TEST"
    REPAIR = "REPAIR"
    REGISTER = "REGISTER"
    EXECUTE = "EXECUTE"
    SELF_CHECK = "SELF_CHECK"
    SUBMIT = "SUBMIT"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchDocs(_Strict):
    type: Literal["search_docs"]
    query: str
    k: int = Field(default=4, ge=1)


class ReadDoc(_Strict):
    type: Literal["read_doc"]
    chunk_id: str


class ApiProbe(_Strict):
    type: Literal["api_probe"]
    path: str = Field(pattern=PUBLIC_RESOURCE_PATTERN, description="Resource path only, without the query string")
    params: dict[str, str] = Field(default_factory=dict, description="Query filters with string values")


class Note(_Strict):
    type: Literal["note"]
    text: str
    sources: list[str]

    @field_validator("text")
    @classmethod
    def limit_note(cls, value: str) -> str:
        return _word_limit(value, 60)


class StartSelfCheck(_Strict):
    type: Literal["start_self_check"]


class StartSpec(_Strict):
    type: Literal["start_spec"]


class StartTests(_Strict):
    type: Literal["start_tests"]


class WriteSpec(_Strict):
    type: Literal["write_spec"]
    spec: ToolSpec


class WriteCode(_Strict):
    type: Literal["write_code"]
    tool: str
    slot: SlotName
    content: str = ""


class WriteTests(_Strict):
    type: Literal["write_tests"]
    tool: str
    cases: list[TestCase]


class RunTests(_Strict):
    type: Literal["run_tests"]
    tool: str


class RegisterTool(_Strict):
    type: Literal["register_tool"]
    tool: str


class CallTool(_Strict):
    type: Literal["call_tool"]
    tool: str
    args: dict[str, object]


class SubagentTask(_Strict):
    archetype: Archetype
    scope: str = Field(min_length=1)
    brief: str
    budget_steps: int = Field(default=20, ge=1, le=25)

    @field_validator("brief")
    @classmethod
    def limit_brief(cls, value: str) -> str:
        return _word_limit(value, 80)


class SpawnSubagents(_Strict):
    type: Literal["spawn_subagents"]
    tasks: list[SubagentTask] = Field(min_length=1, max_length=3)


class ResearcherTask(SubagentTask):
    archetype: Literal["researcher"]


class SpawnResearchers(SpawnSubagents):
    tasks: list[ResearcherTask] = Field(min_length=1, max_length=3)


class BuildWorkerTask(SubagentTask):
    archetype: Literal["builder", "test_writer"]


class SpawnBuildWorkers(SpawnSubagents):
    tasks: list[BuildWorkerTask] = Field(min_length=1, max_length=2)


class DebuggerTask(SubagentTask):
    archetype: Literal["debugger"]


class SpawnDebugger(_Strict):
    type: Literal["spawn_subagents"]
    tasks: list[DebuggerTask] = Field(min_length=1, max_length=1)


class WaitSubagents(_Strict):
    type: Literal["wait_subagents"]
    ids: list[str] = Field(min_length=1, max_length=3)


class ProposeDocCorrection(_Strict):
    type: Literal["propose_doc_correction"]
    chunk_id: str
    claim: str
    observed: str
    evidence: list[str] = Field(min_length=1)


class Submit(_Strict):
    type: Literal["submit"]
    summary: str
    self_check: str = Field(min_length=1)
    answer_json: str | None = None


class GiveUp(_Strict):
    type: Literal["give_up"]
    reason: str = Field(min_length=1)

    @field_validator("reason")
    @classmethod
    def limit_reason(cls, value: str) -> str:
        return _word_limit(value, 40)


def _word_limit(value: str, limit: int) -> str:
    if len(value.split()) > limit:
        raise ValueError(f"Use at most {limit} words")
    return value


Action = Annotated[
    SearchDocs | ReadDoc | ApiProbe | Note | StartSelfCheck | StartSpec | StartTests | WriteSpec | WriteCode
    | WriteTests | RunTests
    | RegisterTool | CallTool | SpawnSubagents | WaitSubagents | ProposeDocCorrection | Submit | GiveUp,
    Field(discriminator="type"),
]

_PHASE_MODELS: dict[Phase, tuple[type[BaseModel], ...]] = {
    Phase.RESEARCH: (SearchDocs, ReadDoc, ApiProbe, Note, SpawnSubagents, WaitSubagents, ProposeDocCorrection),
    Phase.SPEC: (SearchDocs, ReadDoc, Note, WriteSpec),
    Phase.BUILD: (WriteCode, WriteTests, ReadDoc, Note, SpawnSubagents, WaitSubagents),
    Phase.TEST: (RunTests, Note, ReadDoc),
    Phase.REPAIR: (SearchDocs, ReadDoc, ApiProbe, WriteCode, Note, SpawnDebugger, WaitSubagents, ProposeDocCorrection),
    Phase.REGISTER: (RegisterTool,),
    Phase.EXECUTE: (CallTool, Note),
    Phase.SELF_CHECK: (ApiProbe, Note),
    Phase.SUBMIT: (Submit, GiveUp),
}

_READ_ONLY_MODELS: dict[Phase, tuple[type[BaseModel], ...]] = {
    Phase.RESEARCH: (SearchDocs, ReadDoc, ApiProbe, Note, StartSelfCheck),
    Phase.SELF_CHECK: (ApiProbe, Note),
    Phase.SUBMIT: (Submit, GiveUp),
}

_WRITE_LEAD_MODELS = {
    **_PHASE_MODELS,
    Phase.RESEARCH: (SearchDocs, ReadDoc, ApiProbe, Note, ProposeDocCorrection, StartSpec),
    Phase.BUILD: (WriteCode, WriteTests, ReadDoc, Note, StartTests),
    Phase.REPAIR: (SearchDocs, ReadDoc, ApiProbe, WriteCode, Note, ProposeDocCorrection, StartTests),
}

_WRITE_RESEARCH_MODELS = {
    **_WRITE_LEAD_MODELS,
    Phase.RESEARCH: (*_WRITE_LEAD_MODELS[Phase.RESEARCH], SpawnResearchers, WaitSubagents),
    Phase.BUILD: (*_WRITE_LEAD_MODELS[Phase.BUILD], SpawnBuildWorkers, WaitSubagents),
    Phase.REPAIR: (*_WRITE_LEAD_MODELS[Phase.REPAIR], SpawnDebugger, WaitSubagents),
}


@lru_cache
def _action_adapter(
    phase: Phase, allow_give_up: bool, profile: Literal["full", "read_only", "write_lead", "write_research"],
) -> TypeAdapter:
    profiles = {"full": _PHASE_MODELS, "read_only": _READ_ONLY_MODELS, "write_lead": _WRITE_LEAD_MODELS,
                "write_research": _WRITE_RESEARCH_MODELS}
    models = profiles[profile][phase]
    if allow_give_up and GiveUp not in models:
        models += (GiveUp,)
    action_union = reduce(or_, models)
    if len(models) > 1:
        return TypeAdapter(Annotated[action_union, Field(discriminator="type")])
    return TypeAdapter(action_union)


def action_schema(phase: Phase, *, allow_give_up: bool = False, read_only: bool = False) -> dict:
    return _action_adapter(phase, allow_give_up, "read_only" if read_only else "full").json_schema()


def parse_action(
    raw: str, phase: Phase, *, allow_give_up: bool = False, read_only: bool = False
) -> Action | SpawnDebugger:
    return _action_adapter(phase, allow_give_up, "read_only" if read_only else "full").validate_json(raw)


_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_+-]*\s*\n(.*?)\n\s*```\s*$", re.S)


def _normalize_raw_json(raw: str) -> str:
    text = raw.strip()
    match = _FENCE.match(text)
    if match:
        text = match.group(1).strip()
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict) and data.get("type") == "write_spec" and "spec" not in data and "tool_name" in data:
        spec = {k: v for k, v in data.items() if k != "type"}
        return json.dumps({"type": "write_spec", "spec": spec})
    return text


def allowed_write_actions(phase: Phase, *, allow_give_up: bool = False, research_subagents: bool = False) -> tuple[str, ...]:
    profile = _WRITE_RESEARCH_MODELS if research_subagents else _WRITE_LEAD_MODELS
    models = profile[phase]
    if allow_give_up and GiveUp not in models:
        models += (GiveUp,)
    names: list[str] = []
    for model in models:
        ann = model.model_fields["type"].annotation
        args = getattr(ann, "__args__", ())
        if args:
            names.append(str(args[0]))
    return tuple(names)


def write_action_schema(phase: Phase, *, allow_give_up: bool = False, research_subagents: bool = False) -> dict:
    return _action_adapter(phase, allow_give_up, "write_research" if research_subagents else "write_lead").json_schema()


def parse_write_action(
    raw: str, phase: Phase, *, allow_give_up: bool = False, research_subagents: bool = False,
) -> Action | SpawnDebugger:
    return _action_adapter(phase, allow_give_up, "write_research" if research_subagents else "write_lead").validate_json(
        _normalize_raw_json(raw)
    )
