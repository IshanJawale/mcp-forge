"""Demo playbooks (PLAN §17.6, TASK I19): scripted directions for a live FactorySim demo. OPT-IN, never for experiments.

A playbook tells the lead, phase by phase, the exact next action to send, so a demo shows every part of FORGE
in order: guided research by scoped researcher subagents over the RAG docs, a spec, a builder subagent writing
a first (deliberately incomplete) tool, staging tests that catch it, a debugger subagent, a repaired version
that passes, registration over MCP, the live call, a self-check and the report.

Everything in a playbook comes from the public docs (factorysim/docs/recovery-sop.md, junctions-and-routing.md,
lines-and-throttle.md): nothing is taken from `hidden/`. The model still writes the code itself; the playbook
only directs it. A run with a playbook is marked in its config (`playbook: <id>`) and is not an experiment
result: the grid and recordings for results never pass `--playbook`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, JsonValue

from agentos.harness.guided import Question
from agentos.schemas.actions import Phase
from agentos.schemas.tools import SlotName

PLAYBOOK_DIR = Path(__file__).with_name("playbooks")
PENDING = "{pending}"  # in a wait_subagents step: the ids of the workers still running
_CODE = re.compile(r"```(?:python)?\n(.*?)```", re.S)  # the literal code in a slot guide


class PlaybookStep(BaseModel):
    say: str  # the direction, in one sentence
    action: dict[str, JsonValue]  # the lead action to send, as JSON
    authored: bool = False  # the lead writes the content itself (summary, self-check); the action is an example


class PlaybookQuestion(BaseModel):
    key: str
    text: str
    query: str


class Playbook(BaseModel):
    objective: str
    questions: list[PlaybookQuestion] = Field(default_factory=list)
    guides: dict[str, dict[SlotName, str]] = Field(default_factory=dict)  # stage (first | repair) → slot → guide
    steps: dict[Phase, list[PlaybookStep]]

    def research_questions(self) -> list[Question] | None:
        return [Question(q.key, q.text, q.query) for q in self.questions] or None

    def code(self, phase: Phase, slot: str) -> str | None:
        """The literal code in a slot's guide (its fenced block), if the guide has one."""
        found = _CODE.search(self.guide(phase).get(slot, ""))
        return found.group(1).strip("\n") + "\n" if found else None

    def guide(self, phase: Phase) -> dict[SlotName, str]:
        """Per-slot guidance for the builder: the first version's, with the repair stage's on top in REPAIR."""
        first = self.guides.get("first", {})
        return {**first, **self.guides.get("repair", {})} if phase == Phase.REPAIR else dict(first)


def load_playbook(app: str, objective_id: str, root: Path = PLAYBOOK_DIR) -> Playbook | None:
    """The playbook for one objective, with its `${name}` vars filled in; None when the app has none for it."""
    path = root / f"{app}.yaml"
    if not path.exists():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entry = (data.get("objectives") or {}).get(objective_id)
    if entry is None:
        return None
    text = json.dumps({key: value for key, value in data.items() if key not in ("objectives", "vars")})
    for name, value in {**(data.get("vars") or {}), **(entry or {})}.items():
        text = text.replace("${" + name + "}", str(value))
    return Playbook.model_validate({"objective": objective_id, **json.loads(text)})


class PlaybookCursor:
    """Where the run is in the playbook: one position per phase, reset whenever the run enters that phase again
    (a second failing test runs the REPAIR steps again)."""

    def __init__(self, playbook: Playbook) -> None:
        self.playbook = playbook
        self._index: dict[Phase, int] = {}
        self.waited = 0  # lead steps spent on the current step
        self.phase: Phase | None = None

    def sync(self, phase: Phase) -> None:
        """Follow the run: entering a phase (again) starts its steps from the top."""
        if phase != self.phase:
            self.phase = phase
            self._index[phase] = 0
            self.waited = 0

    def current(self, phase: Phase) -> PlaybookStep | None:
        steps = self.playbook.steps.get(phase, [])
        index = self._index.get(phase, 0)
        return steps[index] if index < len(steps) else None

    def advance(self, phase: Phase) -> None:
        self._index[phase] = self._index.get(phase, 0) + 1
        self.waited = 0

    def action_json(self, phase: Phase, pending: list[str]) -> str | None:
        step = self.current(phase)
        if step is None:
            return None
        text = json.dumps(step.action)
        return text.replace(json.dumps(PENDING), json.dumps(pending[:3]))

    def direction(self, phase: Phase, pending: list[str]) -> str:
        step = self.current(phase)
        if step is None:
            return ""
        how = "Write it in your own words, like" if step.authored else "Send exactly"
        return f"\nDEMO DIRECTIONS: {step.say}\n{how}: {self.action_json(phase, pending)}"
