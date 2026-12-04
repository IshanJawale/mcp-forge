"""Typed results returned by the lead and its subagents (AGENT.md §3–4)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agentos.schemas.tools import Diagnosis, SlotName, TestCase

__all__ = ["CodeDraft", "Diagnosis", "ResearchNotes", "RunOutcome", "TestSuite"]


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EndpointNote(_Result):
    method: str
    path: str
    params: list[str]
    response_fields: list[str]


class ResearchNotes(_Result):
    endpoints: list[EndpointNote]
    auth: str
    pagination: str
    limits: str
    conventions: str
    gotchas: list[str]
    contradictions: list[str]
    sources: list[str]


class CodeDraft(_Result):
    tool: str
    version: str
    slots: dict[SlotName, str]


class TestSuite(_Result):
    __test__ = False

    tool: str
    cases: list[TestCase] = Field(default_factory=list)
    spec_issues: list[str] = Field(default_factory=list)


class RunOutcome(_Result):
    status: Literal["submitted", "gave_up", "budget_exhausted"]
    tools_built: list[str]
    summary: str
    self_check: str
    answer_json: str | None = None
