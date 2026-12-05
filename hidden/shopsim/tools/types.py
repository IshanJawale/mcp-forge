"""The shape of one hidden reference tool (TEAM.md I11, PLAN §18.3 "tool validity")."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agentos.schemas.tools import ToolSpec


@dataclass(frozen=True)
class ReferenceTool:
    """A known-good tool that solves one objective when registered and called on the live app.

    - `cases`: the reference test set (TestCase dicts). They must pass on a freshly reset staging app;
      they are also the hidden set that measures the validity of agent-built tools.
    - `live_args`: the arguments of the single live call that solves the objective.
    - `answer_key`: for answer objectives, `result[answer_key]` is the submitted answer; None for
      action objectives (the verifier inspects the database instead).
    """

    objective: str
    spec: ToolSpec
    slots: dict[str, str]
    cases: list[dict[str, Any]]
    live_args: dict[str, Any] = field(default_factory=dict)
    answer_key: str | None = None
