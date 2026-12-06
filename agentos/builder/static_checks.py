"""Source-only checks for generated tool slots (PLAN §13.5)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import textwrap
from typing import Any

from agentos.schemas.tools import SlotName, StaticFinding

_ALLOWED_IMPORTS = frozenset({"collections", "httpx", "json", "time", "datetime", "re", "math", "typing", "pydantic", "mcp"})
_BANNED_NAMES = frozenset({"eval", "exec", "compile", "__import__", "__builtins__", "subprocess", "socket"})
_BANNED_ATTRIBUTES = frozenset({"__import__", "__builtins__", "write_bytes", "write_text"})
_OS_CALLS = frozenset({"system", "popen", "fork", "forkpty", "open"})
_READ_MODES = frozenset({"r", "rt", "tr", "rb", "br"})


def _writes_file(call: ast.Call) -> bool:
    if isinstance(call.func, ast.Name):
        position = 1
    else:
        position = 0  # Path.open(mode) and direct file-like methods
    mode = next((arg.value for arg in call.keywords if arg.arg == "mode"), None)
    if mode is None and len(call.args) > position:
        mode = call.args[position]
    if len(call.args) >= 8 or any(isinstance(arg, ast.Starred) for arg in call.args):
        return True
    if any(arg.arg in {None, "opener"} for arg in call.keywords):
        return True
    return mode is not None and not (
        isinstance(mode, ast.Constant) and isinstance(mode.value, str) and mode.value in _READ_MODES
    )


def _ast_findings(tree: ast.AST, slot: SlotName, offset: int) -> list[StaticFinding]:
    findings = []
    nodes = list(ast.walk(tree))
    called_directly = {node.func for node in nodes if isinstance(node, ast.Call)}

    def report(rule: str, message: str, line: int) -> None:
        findings.append(StaticFinding(rule=rule, message=message, slot=slot, line=max(1, line - offset)))

    for node in nodes:
        if isinstance(node, ast.Import | ast.ImportFrom):
            modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for module in modules:
                if (isinstance(node, ast.ImportFrom) and node.level) or module.split(".")[0] not in _ALLOWED_IMPORTS:
                    report("import_not_allowed", f"Import of {module or 'a relative module'} is not allowed", node.lineno)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in _BANNED_NAMES:
            report("banned_call", f"{node.id} is not allowed in tool slots", node.lineno)
        elif isinstance(node, ast.Name) and node.id == "open" and isinstance(node.ctx, ast.Load):
            if node not in called_directly:
                report("banned_call", "open must be called directly with a fixed read-only mode", node.lineno)
        elif isinstance(node, ast.Attribute):
            is_os_call = isinstance(node.value, ast.Name) and node.value.id == "os" and node.attr in _OS_CALLS
            if node.attr in _BANNED_ATTRIBUTES or is_os_call:
                report("banned_call", f"Access to {node.attr} is not allowed in tool slots", node.lineno)
        elif isinstance(node, ast.Call):
            func = node.func
            is_open = (isinstance(func, ast.Name) and func.id == "open") or (
                isinstance(func, ast.Attribute) and func.attr == "open"
            )
            if is_open and _writes_file(node):
                report("banned_call", "open requires a fixed read-only mode", node.lineno)
    return findings


def _analyze(module: str, args: list[str], source: str) -> Any:
    # Fixed commands and configuration. Generated code is supplied as analyzer input.
    result = subprocess.run(
        [sys.executable, "-m", module, *args], input=source, capture_output=True, text=True, encoding="utf-8",
        timeout=10, check=False,
    )
    if result.returncode not in (0, 1):
        raise ValueError(f"{module} exited with status {result.returncode}")
    return json.loads(result.stdout)


def cross_slot_findings(source: str) -> list[tuple[int, str, str]]:
    """(row, ruff code, message) for undefined names (F821) and redefinitions (F811) in a whole rendered tool,
    where every slot and template name is in scope. Per-slot checks cannot see these: an undefined name is
    only an opaque internal_error at runtime, and a slot that defines get_token() again (say with a mock
    token) silently replaces the correct one from auth_logic."""
    try:
        items = _analyze("ruff", ["check", "--isolated", "--no-cache", "--select", "F821,F811", "--output-format",
                                  "json", "--stdin-filename", "tool.py", "-"], source)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    return [(item["location"]["row"], item["code"], item["message"]) for item in items]


def _returns_at_top_level(func: ast.FunctionDef) -> bool:
    """True when the function body itself (not a nested def, lambda or class) has a return or raise."""
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Return, ast.Raise)):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        stack.extend(ast.iter_child_nodes(node))
    return False


def check_slot(tool: str, slot: SlotName, code: str) -> list[StaticFinding]:
    """Return source-only findings, with line numbers relative to the supplied slot."""
    if not code.strip():
        return []
    offset = int(slot == "tool_body")
    source = "def _tool_body():\n" + textwrap.indent(code, "    ") if offset else code
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [StaticFinding(rule="syntax", slot=slot, line=max(1, (exc.lineno or 1) - offset), message=exc.msg)]

    findings = _ast_findings(tree, slot, offset)
    if offset and not _returns_at_top_level(tree.body[0]):  # type: ignore[arg-type]
        findings.append(StaticFinding(rule="no_return", slot=slot, line=1, message=(
            "tool_body never returns: it is the body of the tool function, so end it with `return {...}` "
            "at its top level (do not define a function named tool_body inside it)")))
    try:
        # Only rules that mean the code is broken: syntax (E9), invalid comparisons (F63), misplaced
        # statements (F7), undefined-name variants (F82; plain F821 is checked on the whole tool, since
        # names cross slots), broken %-/.format strings (F50, F52). Style rules (unused locals, f-strings
        # without placeholders, `== None`, ...) are not findings: failing on them sent the 4B in circles.
        ruff = _analyze("ruff", [
            "check", "--isolated", "--no-cache", "--ignore-noqa", "--select", "E9,F63,F7,F82,F50,F52",
            "--ignore", "F821", "--output-format", "json", "--stdin-filename", "slot.py", "-",
        ], source)
        findings.extend(StaticFinding(
            rule=f"ruff:{item['code']}", slot=slot, line=max(1, item["location"]["row"] - offset),
            message=item["message"],
        ) for item in ruff)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        findings.append(StaticFinding(rule="ruff:unavailable", slot=slot, message=f"Ruff could not check {tool}"))
    try:
        bandit = _analyze("bandit", ["-q", "-ll", "--ignore-nosec", "-f", "json", "-"], source)
        if bandit["errors"]:
            raise ValueError("Bandit could not analyze the source")
        findings.extend(StaticFinding(
            rule=f"bandit:{item['test_id']}", slot=slot, line=max(1, item["line_number"] - offset),
            message=item["issue_text"],
        ) for item in bandit["results"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        findings.append(StaticFinding(rule="bandit:unavailable", slot=slot, message=f"Bandit could not check {tool}"))
    return sorted(findings, key=lambda finding: (finding.line or 0, finding.rule, finding.message))
