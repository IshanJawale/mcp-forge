"""Tool template rendering and the per-slot re-check (PLAN §13.3, TEAM.md I4).

The agent writes one slot at a time (`write_code {slot, content}`); after each write the harness
renders `templates/server.py.j2` with every slot written so far and re-checks the result:

- each slot parses on its own (module level, or as a function body for `tool_body`);
- the rendered file parses as a whole;
- `imports_extra` holds only import statements; `tool_body` returns something;
- slots don't redefine names the template relies on (`mcp`, `ToolError`, the tool function, ...);
- the deeper static checks (import allowlist, banned calls, ruff, bandit: S13 `check_slot`)
  plug in through the `checker` hook.

Findings carry the slot and the line *inside that slot*, so the model can fix the right place.
Nothing here executes generated code: it is parsed, never run (CLAUDE.md hard rule).
"""

from __future__ import annotations

import ast
import keyword
import re
import textwrap
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel

from agentos.schemas.tools import SLOT_NAMES, SlotName, StaticFinding, ToolSpec

# Which slot owns a contract function (agentos/subagents/prompting.py SLOT_CONTRACT; kept here to avoid a cycle).
_CONTRACT_OWNER = {"get_token": "auth_logic", "renew_token": "auth_logic",
                   "api_get": "request_logic", "get_all": "request_logic", "api_write": "request_logic"}

TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "templates"
TEMPLATE_NAME = "server.py.j2"
Checker = Callable[[str, SlotName, str], list[StaticFinding]]  # S13: check_slot(tool, slot, code)

# Names the template defines and the slots must not redefine at module level.
RESERVED = frozenset({"mcp", "client", "ToolError", "_envelope", "_run", "BASE_URL", "API_KEY", "log",
                      "json", "logging", "os", "sys", "time", "uuid", "httpx", "MCPServer"})
# Extra modules `imports_extra` may import (PLAN §13.4 allowlist minus what the template already imports,
# which slots must not re-import: see RESERVED). The S13 checker enforces it; the prompts show it.
IMPORT_ALLOWLIST = ("datetime", "re", "math", "typing", "pydantic")
_JSON_TYPES = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "array": "list",
               "object": "dict"}
_FENCE = re.compile(r"^\s*```[a-zA-Z0-9_+-]*\s*\n(.*?)\n\s*```\s*$", re.S)
_EMPTY = {"imports_extra": "", "helpers": "", "auth_logic": "", "request_logic": "",
          "tool_body": 'raise ToolError("not_implemented", "tool_body has not been written yet")'}


class TemplateError(ValueError):
    """The spec can't be turned into a Python signature (bad or reserved parameter names)."""


class RenderedTool(BaseModel):
    source: str
    signature: str
    slot_lines: dict[str, tuple[int, int]]  # slot -> (first, last) line of its content in `source`, 1-based


def normalize_slot(content: str) -> str:
    """Strip a markdown code fence (small models add them), common indentation and trailing space."""
    match = _FENCE.match(content)
    if match:
        content = match.group(1)
    lines = [line.rstrip() for line in textwrap.dedent(content.expandtabs(4)).strip("\n").splitlines()]
    return "\n".join(lines)


def unwrap_tool_body(code: str, tool_name: str) -> str:
    """Small models often write `tool_body` as the whole function. If the slot is exactly one `def` of the
    tool (or of `_run`), keep only its body; anything else is left as written for the checks to report."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    if len(tree.body) != 1 or not isinstance(fn := tree.body[0], ast.FunctionDef) or fn.name not in {tool_name, "_run"}:
        return code
    lines = code.splitlines()
    return textwrap.dedent("\n".join(lines[fn.body[0].lineno - 1:fn.end_lineno])).strip("\n")


TEMPLATE_MODULES = frozenset({"json", "logging", "os", "sys", "time", "uuid", "httpx"})
_REDUNDANT_IMPORT = re.compile(r"^import\s+(\w+(?:\s*,\s*\w+)*)\s*$")


def drop_template_imports(code: str) -> str:
    """Drop top-level `import json` / `import time, uuid` lines for modules the template already imports.
    They are no-ops (same module, same name), but would trip the reserved-name check. Anything that
    rebinds a name differently (`from json import loads`, `import json as j`) is left for the checks."""
    kept = [line for line in code.splitlines()
            if not ((m := _REDUNDANT_IMPORT.match(line)) and {n.strip() for n in m.group(1).split(",")} <= TEMPLATE_MODULES)]
    return "\n".join(kept)


def _slot_code(slot: str, content: str, tool_name: str) -> str:
    code = drop_template_imports(normalize_slot(content))
    return unwrap_tool_body(code, tool_name) if slot == "tool_body" else code


def signature(input_schema: Mapping[str, Any]) -> tuple[str, str]:
    """JSON Schema properties → (`a: str, b: int | None = None`, `a=a, b=b`). Required params come first."""
    props: Mapping[str, Any] = input_schema.get("properties", {}) or {}
    required = set(input_schema.get("required", []) or [])
    params: list[tuple[bool, str]] = []
    for name, prop in props.items():
        if not name.isidentifier() or keyword.iskeyword(name) or name in RESERVED or name.startswith("_"):
            raise TemplateError(f"parameter name '{name}' is not allowed (must be a plain snake_case identifier)")
        py_type = _JSON_TYPES.get(prop.get("type", "string"), "str") if isinstance(prop, Mapping) else "str"
        if name in required:
            params.append((False, f"{name}: {py_type}"))
        else:
            default = prop.get("default") if isinstance(prop, Mapping) else None
            if default is not None and not isinstance(default, str | int | float | bool):
                default = None  # only scalar defaults are rendered; the tool body handles the rest
            params.append((True, f"{name}: {py_type} | None = {default!r}"))
    params.sort(key=lambda p: p[0])  # stable: required (False) before optional (True)
    sig = ", ".join(text for _, text in params)
    names = [text.split(":")[0] for _, text in params]
    return sig, ", ".join(f"{n}={n}" for n in names)


def _env() -> Environment:
    return Environment(loader=FileSystemLoader(TEMPLATE_DIR), undefined=StrictUndefined, keep_trailing_newline=True,
                       autoescape=False)  # nosec B701  # renders Python source, not HTML


def render(spec: ToolSpec, slots: Mapping[str, str]) -> RenderedTool:
    """Render server.py from the spec and the slots written so far (unwritten slots get placeholders)."""
    sig, call_args = signature(spec.input_schema)
    body = {name: _slot_code(name, slots[name], spec.tool_name) if slots.get(name) else _EMPTY[name]
            for name in SLOT_NAMES}
    body["tool_body"] = textwrap.indent(body["tool_body"], "    ")
    source = _env().get_template(TEMPLATE_NAME).render(spec=spec, slots=body, signature=sig, call_args=call_args)
    lines = source.splitlines()
    slot_lines: dict[str, tuple[int, int]] = {}
    for name in SLOT_NAMES:
        start = next(i for i, line in enumerate(lines) if line.strip() == f"# ---- slot: {name}") + 2
        end = next(i for i, line in enumerate(lines) if line.strip() == f"# ---- end slot: {name}")
        slot_lines[name] = (start, max(start, end))  # content sits between the two markers
    return RenderedTool(source=source, signature=sig, slot_lines=slot_lines)


def _slot_of(line: int, rendered: RenderedTool) -> SlotName | None:
    for name, (first, last) in rendered.slot_lines.items():
        if first <= line <= last:
            return name  # type: ignore[return-value]
    return None


def _parse_slot(slot: SlotName, code: str) -> tuple[ast.Module | None, StaticFinding | None]:
    """Parse one slot alone; tool_body is parsed inside a function so `return` is legal."""
    wrapped, offset = (f"def _f():\n{textwrap.indent(code, '    ')}\n", 1) if slot == "tool_body" else (code, 0)
    try:
        return ast.parse(wrapped), None
    except SyntaxError as exc:
        line = (exc.lineno or 1) - offset
        return None, StaticFinding(rule="syntax", slot=slot, line=max(line, 1), message=f"{exc.msg} (line {max(line, 1)})")


def _defined_names(tree: ast.Module) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            out.append((node.name, node.lineno))
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for n in ast.walk(target):
                    if isinstance(n, ast.Name):
                        out.append((n.id, node.lineno))
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for alias in node.names:
                out.append(((alias.asname or alias.name).split(".")[0], node.lineno))
    return out


def check(spec: ToolSpec, slots: Mapping[str, str], checker: Checker | None = None) -> tuple[RenderedTool, list[StaticFinding]]:
    """Render and re-check after a slot write. An empty findings list means the file is well-formed."""
    findings: list[StaticFinding] = []
    try:
        rendered = render(spec, slots)
    except TemplateError as exc:
        return RenderedTool(source="", signature="", slot_lines={}), [StaticFinding(rule="spec", message=str(exc))]

    reserved = RESERVED | {spec.tool_name}
    for slot in SLOT_NAMES:
        if not slots.get(slot):
            continue
        code = _slot_code(slot, slots[slot], spec.tool_name)
        tree, error = _parse_slot(slot, code)
        if error:
            findings.append(error)
            continue
        assert tree is not None
        if slot == "imports_extra":
            for node in tree.body:
                if not isinstance(node, ast.Import | ast.ImportFrom):
                    findings.append(StaticFinding(rule="slot_structure", slot=slot, line=node.lineno,
                                                  message="imports_extra may contain only import statements"))
        elif slot == "tool_body":
            body = tree.body[0].body  # type: ignore[attr-defined]
            if not any(isinstance(n, ast.Return | ast.Raise) for n in ast.walk(ast.Module(body=body, type_ignores=[]))):
                findings.append(StaticFinding(rule="no_return", slot=slot, line=1,
                                              message="tool_body must return a dict (or raise ToolError)"))
        if slot != "tool_body":
            for name, line in _defined_names(tree):
                if name in reserved:
                    findings.append(StaticFinding(rule="reserved_name", slot=slot, line=line,
                                                  message=f"'{name}' is defined by the template; use another name"))
        if checker is not None:
            findings.extend(checker(spec.tool_name, slot, code))

    if not any(f.rule == "syntax" for f in findings):
        try:
            ast.parse(rendered.source)
        except SyntaxError as exc:
            slot = _slot_of(exc.lineno or 0, rendered)
            line = (exc.lineno or 0) - rendered.slot_lines[slot][0] + 1 if slot else exc.lineno
            findings.append(StaticFinding(rule="syntax", slot=slot, line=line, message=f"rendered file: {exc.msg}"))
        else:
            if checker is not None and slots.get("tool_body"):  # a complete tool, in the static-check pass
                from agentos.builder.static_checks import cross_slot_findings

                for row, code, message in cross_slot_findings(rendered.source):
                    slot = _slot_of(row, rendered)
                    line = row - rendered.slot_lines[slot][0] + 1 if slot else row
                    if code == "F811":
                        found = re.search(r"`(\w+)` from line (\d+)", message)
                        name, first = (found.group(1), int(found.group(2))) if found else ("", 0)
                        first_slot = _slot_of(first, rendered)
                        owner = _CONTRACT_OWNER.get(name)
                        if owner and slot == owner and first_slot and first_slot != owner:
                            # the stray copy is the earlier one (say get_token in helpers): blame that slot
                            slot, line = first_slot, first - rendered.slot_lines[first_slot][0] + 1
                        where = f"{owner} defines it" if owner else "another slot already defines it"
                        findings.append(StaticFinding(rule="redefined_name", slot=slot, line=line, message=(
                            f"`{name}` is defined twice: {where}, so remove it here and call it instead")))
                    else:
                        findings.append(StaticFinding(rule="undefined_name", slot=slot, line=line,
                                                      message=f"{message} (define it or use the name you assigned)"))
    return rendered, findings
