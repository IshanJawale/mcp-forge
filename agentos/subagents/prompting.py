"""Prompts for the builder, test_writer and debugger archetypes (AGENT.md §4, TEAM I10). Owner: Ishan.

The prompt texts live in `prompts/<archetype>.md` with `{name}` placeholders; this module renders the
context blocks (spec, notes, slots, check findings, test failures, attempt history) and fills them.
Everything here is pure: the subagent loop (Soham, S7) calls these functions to build the system
message of each step; the prompt evaluation (`experiments/prompt_eval.py`) calls them too.

`fill` replaces only `{identifier}` placeholders, so literal JSON in a prompt (`{"kind": "ok"}`)
stays as it is. A missing or unknown placeholder is an error, never a silent blank.
"""

from __future__ import annotations

import ast
import json
import re
import textwrap
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal

from agentos.builder.template import IMPORT_ALLOWLIST, RESERVED, signature
from agentos.builder.workbench import Attempt
from agentos.schemas.results import ResearchNotes
from agentos.schemas.tools import SLOT_NAMES, SlotName, StaticFinding, TestReport, ToolSpec

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
Archetype = Literal["builder", "builder_slots", "test_writer", "debugger"]
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
_CODE_BLOCK = re.compile(r"```[a-zA-Z0-9_+-]*[ \t]*\n(.*?)(?:\n[ \t]*```|\Z)", re.S)
NONE = "(none)"
# Builder code steps reply with plain code, not JSON: the step already fixes the slot, so the harness
# builds the write_code action itself. Code inside a JSON string (escaped newlines and quotes) is
# much harder for a 0.8B model: in the prompt eval, 9 of 15 JSON slot replies never closed.
CODE_REPLY = "Reply with only the Python code of this slot, in one ```python block. Nothing else."
# Output budget per builder step. The line caps in builder_slots.md, in tokens with headroom; a
# degenerate small-model reply (the same import 200 times) stops early instead of eating 1024 tokens.
SLOT_MAX_TOKENS: dict[str, int] = {"imports_extra": 96, "helpers": 500, "auth_logic": 800,
                                   "request_logic": 1200, "tool_body": 1000}
TEST_WRITER_MAX_TOKENS = 1600  # 3-6 cases as JSON; 1024 cut two of three suites off in the eval
# Build order: imports last, because only then is it known what the code uses.
BUILD_ORDER: tuple[SlotName, ...] = ("helpers", "auth_logic", "request_logic", "tool_body", "imports_extra")
# imports_extra is a choice from this menu (a grammar enum), never free text: a 0.8B model asked for
# "import lines only" wrote code into the slot or looped until the cap. Consistent with IMPORT_ALLOWLIST;
# `datetime` only as names, so `datetime.fromisoformat` means the class.
IMPORT_CHOICES: tuple[str, ...] = ("import re", "import math", "from datetime import datetime, timedelta, timezone",
                                   "from datetime import date", "from typing import Any")


class PromptError(ValueError):
    """A prompt template and its values do not match."""


def code_rules() -> str:
    """`prompts/code_rules.md`: the rules every slot write and edit follows (the 4B's recurring mistakes)."""
    return (PROMPT_DIR / "code_rules.md").read_text(encoding="utf-8").strip()


def load_prompt(archetype: Archetype) -> str:
    return (PROMPT_DIR / f"{archetype}.md").read_text(encoding="utf-8")


def placeholders(template: str) -> set[str]:
    return set(_PLACEHOLDER.findall(template))


def fill(template: str, values: Mapping[str, str]) -> str:
    wanted = placeholders(template)
    missing, unknown = wanted - set(values), set(values) - wanted
    if missing or unknown:
        raise PromptError(f"missing {sorted(missing)}, unknown {sorted(unknown)}")
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)


# ---------------------------------------------------------------------- context blocks
def _compact(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(", ", ": "))


def spec_block(spec: ToolSpec) -> str:
    data = spec.model_dump(exclude={"server_name", "version"})
    data["examples"] = [{"description": e.description, "args": e.args} for e in spec.examples]
    return _compact(data)


def params_block(spec: ToolSpec) -> str:
    props = spec.input_schema.get("properties", {}) or {}
    required = set(spec.input_schema.get("required", []) or [])
    if not props:
        return "(none: args must be {})"
    return ", ".join(f"{name} ({schema.get('type', 'any')}{', required' if name in required else ''})"
                     for name, schema in props.items())


def notes_block(notes: ResearchNotes | None) -> str:
    if notes is None:
        return NONE
    lines = [f"- {e.method} {e.path} params: {', '.join(e.params) or '-'}; fields: {', '.join(e.response_fields)}"
             for e in notes.endpoints]
    for label, text in (("auth", notes.auth), ("pagination", notes.pagination), ("limits", notes.limits),
                        ("conventions", notes.conventions)):
        if text:
            lines.append(f"{label}: {text}")
    lines += [f"gotcha: {g}" for g in notes.gotchas]
    lines += [f"docs vs observed: {c}" for c in notes.contradictions]
    return "\n" + "\n".join(lines) if lines else NONE


def defined_functions(code: str) -> list[str]:
    """Top-level `def name(args)` lines of a slot (names the next slots can call); [] if it doesn't parse."""
    try:
        tree = ast.parse(textwrap.dedent(code))
    except SyntaxError:
        return []
    return [f"{node.name}({ast.unparse(node.args)})" + (f" -> {ast.unparse(node.returns)}" if node.returns else "")
            for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]


# The slot contract (builder_slots.md): what each slot must define at top level for the next slots to call.
SLOT_CONTRACT: dict[str, tuple[str, ...]] = {"auth_logic": ("get_token", "renew_token"),
                                             "request_logic": ("api_get", "get_all")}
# The functions a slot owns, wherever the model writes them (api_write is optional, but still request_logic's).
CONTRACT_OWNER: dict[str, str] = {name: slot for slot, names in SLOT_CONTRACT.items() for name in names} | {
    "api_write": "request_logic"}


def contract_findings(slot: SlotName, code: str, written: Mapping[str, str]) -> list[StaticFinding]:
    """Cheap structural check of the slot contract, so a small model gets a precise LAST CHECK and a retry:
    required functions defined at top level, nothing wrapped in a function named after the slot, and no
    redefinition of what an earlier slot already defines. It says nothing about whether the logic is right."""
    names = [f.split("(", 1)[0] for f in defined_functions(code)]
    if not names and slot in ("tool_body", "imports_extra"):
        return []
    out: list[StaticFinding] = []
    if slot in names:
        out.append(StaticFinding(rule="slot_contract", slot=slot, message=(
            f"do not wrap the slot in `def {slot}()`: write its functions at the top level")))
    missing = [n for n in SLOT_CONTRACT.get(slot, ()) if n not in names]
    if missing:
        out.append(StaticFinding(rule="slot_contract", slot=slot, message=(
            f"define {', '.join(f'{n}()' for n in missing)} at the top level of {slot}")))
    earlier = {n.split("(", 1)[0]: s for s in SLOT_NAMES if s != slot and s in written
               for n in defined_functions(written[s])}
    foreign = [n for n in names if CONTRACT_OWNER.get(n, slot) != slot and n not in earlier]
    if foreign:
        out.append(StaticFinding(rule="slot_contract", slot=slot, message=(
            f"{', '.join(foreign)} belongs in {CONTRACT_OWNER[foreign[0]]}: do not define it in {slot}")))
    again = [n for n in names if n in earlier]
    if again:
        out.append(StaticFinding(rule="slot_contract", slot=slot, message=(
            f"{', '.join(again)} already defined in {earlier[again[0]]}: call it, do not define it again")))
    return out


def slots_block(slots: Mapping[str, str], *, show_code: bool = False) -> str:
    """Builder: each written slot with the functions it defines. Debugger: the code, slot by slot."""
    if not show_code:
        lines = []
        for s in SLOT_NAMES:
            if s not in slots:
                continue
            funcs = defined_functions(slots[s]) if s != "tool_body" else []
            lines.append(f"- {s}: " + (", ".join(funcs) if funcs else "written" if slots[s].strip() else "empty"))
        todo = [s for s in BUILD_ORDER if s not in slots]
        return "\n".join([*lines, f"still to write: {', '.join(todo) or '-'}"])
    parts = [f"--- {s}\n{slots[s].strip() or '(empty)'}" for s in SLOT_NAMES if s in slots]
    return "\n" + "\n".join(parts) if parts else NONE


def slot_guides() -> dict[str, str]:
    """`prompts/builder_slots.md`: one `## <slot>` section per slot."""
    text = load_prompt("builder_slots")
    sections = re.split(r"^## ([a-z_]+)\s*$", text, flags=re.M)[1:]
    guides = {name: body.strip() for name, body in zip(sections[::2], sections[1::2], strict=True)}
    if set(guides) != set(SLOT_NAMES):
        raise PromptError(f"builder_slots.md must have one section per slot, got {sorted(guides)}")
    return guides


def builder_step(spec: ToolSpec, slot: SlotName) -> str:
    """The user turn of a builder step: which slot to write now, and what it must define."""
    sig, _ = signature(spec.input_schema)
    guide = fill(slot_guides()[slot], {k: v for k, v in {
        "allowlist": ", ".join(IMPORT_ALLOWLIST), "tool_name": spec.tool_name, "signature": sig,
    }.items() if k in placeholders(slot_guides()[slot])})
    return f"Write the {slot} slot now.\n{guide}\n{CODE_REPLY}"


def imports_step(slots: Mapping[str, str]) -> str:
    """The user turn of the imports step: the code written so far, and the menu to pick from."""
    code = slots_block({s: slots[s] for s in SLOT_NAMES if s != "imports_extra" and s in slots}, show_code=True)
    return (f"Write the imports_extra slot now.\n{slot_guides()['imports_extra']}\n"
            f"CODE: {code}\nCHOICES: " + "; ".join(IMPORT_CHOICES))


def imports_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["imports"],
            "properties": {"imports": {"type": "array", "maxItems": len(IMPORT_CHOICES), "uniqueItems": True,
                                       "items": {"type": "string", "enum": list(IMPORT_CHOICES)}}}}


def imports_content(reply: str) -> str | None:
    """The imports_extra slot from an imports-step reply; None if it is not the required JSON."""
    try:
        chosen = json.loads(reply)["imports"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(chosen, list) or not set(chosen) <= set(IMPORT_CHOICES):
        return None
    return "\n".join(c for c in IMPORT_CHOICES if c in chosen)  # menu order, duplicates dropped


def extract_code(reply: str) -> str:
    """The code of a builder reply: the first fenced block (closed or cut off by the token cap), else
    the whole reply. Prose around the block is dropped."""
    match = _CODE_BLOCK.search(reply)
    return (match.group(1) if match else reply).strip("\n")


def check_block(findings: Iterable[StaticFinding] | None) -> str:
    items = list(findings or [])
    if not items:
        return "ok"
    return "; ".join(f"{f.slot or 'file'}" + (f" line {f.line}" if f.line else "") + f" {f.rule}: {f.message}"
                     for f in items[:5])


def failures_block(report: TestReport) -> str:
    if not report.static_ok:
        return check_block(report.static_findings)
    fails = [r for r in report.results if not r.passed]
    head = f"{report.passed_count}/{report.total} passed"
    return head + "".join(f"\nFAIL {r.name}: {r.message}" for r in fails[:8])


def history_block(attempts: Iterable[Attempt]) -> str:
    lines = [f"- v{a.version} {a.kind}: {'passed' if a.passed else 'failed'}"
             + (f", changed {', '.join(a.slots_changed)}" if a.slots_changed else "")
             + (f", failing {', '.join(a.failing[:4])}" if a.failing else "")
             for a in attempts]
    return "\n" + "\n".join(lines[-5:]) if lines else NONE


# ---------------------------------------------------------------------- one function per archetype
def builder_prompt(spec: ToolSpec, notes: ResearchNotes | None, slots: Mapping[str, str], *,
                   last_check: Iterable[StaticFinding] | None = None, brief: str = "") -> str:
    return fill(load_prompt("builder"), {
        "reserved": ", ".join(sorted(RESERVED)),
        "brief": brief or f"Implement {spec.tool_name}.",
        "spec": spec_block(spec),
        "notes": notes_block(notes),
        "slots": slots_block(slots),
        "last_check": check_block(last_check),
        "rules": code_rules(),
    })


def test_writer_prompt(spec: ToolSpec, notes: ResearchNotes | None, *, brief: str = "",
                       allowed_actions: Iterable[str] = ("write_tests", "read_doc", "note", "submit")) -> str:
    return fill(load_prompt("test_writer"), {
        "allowed_actions": ", ".join(allowed_actions),
        "brief": brief or f"Write the tests for {spec.tool_name}.",
        "params": params_block(spec),
        "spec": spec_block(spec),
        "notes": notes_block(notes),
    })


def debugger_prompt(spec: ToolSpec, slots: Mapping[str, str], report: TestReport, *,
                    observations: Iterable[str] = (), history: Iterable[Attempt] = (), brief: str = "",
                    allowed_actions: Iterable[str] = ("search_docs", "read_doc", "api_probe", "note",
                                                      "propose_doc_correction", "submit")) -> str:
    obs = list(observations)[-6:]
    return fill(load_prompt("debugger"), {
        "allowed_actions": ", ".join(allowed_actions),
        "brief": brief or f"Find why {spec.tool_name} fails its tests and plan the fix.",
        "spec": spec_block(spec),
        "code": slots_block(slots, show_code=True),
        "failures": failures_block(report),
        "observations": "\n" + "\n".join(obs) if obs else NONE,
        "history": history_block(history),
    })
