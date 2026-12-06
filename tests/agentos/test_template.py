"""Tool template + per-slot re-check (TEAM.md I4, PLAN §13.3).

Unit tests only parse the rendered code. The `docker` test loads a rendered known-good tool in the
hardened sandbox image under the real MCP SDK (generated code never runs on the host).
"""

from __future__ import annotations

import os
import subprocess

import pytest

from agentos.builder.template import TEMPLATE_DIR, TemplateError, check, normalize_slot, render, signature
from agentos.schemas.tools import StaticFinding, ToolSpec
from hidden.shopsim.tools import KNOWN_GOOD  # tests may read hidden/; agentos never imports it

SPEC, SLOTS = KNOWN_GOOD["count_customers"]


def spec_with(props: dict, required: list[str] | None = None) -> ToolSpec:
    return SPEC.model_copy(update={"input_schema": {"type": "object", "properties": props, "required": required or []}})


def test_known_good_tool_renders_clean():
    rendered, findings = check(SPEC, SLOTS)
    assert findings == []
    assert "def count_customers(tier: str | None = None, state: str | None = None) -> dict:" in rendered.source
    assert "_run(tier=tier, state=state)" in rendered.source
    lines = rendered.source.splitlines()
    first, last = rendered.slot_lines["tool_body"]
    assert lines[first - 1].strip().startswith("params = ") and lines[last - 1].strip().startswith("return ")


def test_template_is_structure_only():
    """PLAN §13.3: no trap logic in the template, or the traps would be trivial."""
    text = (TEMPLATE_DIR / "server.py.j2").read_text(encoding="utf-8")
    for trap_logic in ("refresh", "429", "Retry-After", "cursor", "Idempotency", "page", "sleep("):
        assert trap_logic not in text, trap_logic


def test_rendering_is_deterministic():
    assert render(SPEC, SLOTS).source == render(SPEC, SLOTS).source


def test_signature_orders_required_first_and_maps_types():
    sig, call = signature({"properties": {"limit": {"type": "integer", "default": 50}, "order_id": {"type": "string"},
                                          "dry_run": {"type": "boolean"}, "ids": {"type": "array"}},
                           "required": ["order_id"]})
    assert sig == "order_id: str, limit: int | None = 50, dry_run: bool | None = None, ids: list | None = None"
    assert call == "order_id=order_id, limit=limit, dry_run=dry_run, ids=ids"
    assert signature({}) == ("", "")


@pytest.mark.parametrize("name", ["class", "client", "_hidden", "bad-name", "mcp"])
def test_bad_parameter_names_are_reported(name):
    with pytest.raises(TemplateError):
        signature({"properties": {name: {"type": "string"}}})
    _, findings = check(spec_with({name: {"type": "string"}}), SLOTS)
    assert [f.rule for f in findings] == ["spec"]


def test_slots_are_normalised_from_fences_and_indentation():
    fenced = "```python\n    def helper(x):\n        return x + 1\n```"
    assert normalize_slot(fenced) == "def helper(x):\n    return x + 1"
    _, findings = check(SPEC, {**SLOTS, "helpers": fenced})
    assert findings == []


def test_syntax_error_points_at_the_slot_and_its_own_line():
    _, findings = check(SPEC, {**SLOTS, "helpers": "def ok():\n    return 1\n\ndef broken(:\n    pass"})
    assert [(f.rule, f.slot, f.line) for f in findings] == [("syntax", "helpers", 4)]
    _, findings = check(SPEC, {**SLOTS, "tool_body": "x = 1\nreturn {'count': x\n"})
    assert findings[0].rule == "syntax" and findings[0].slot == "tool_body"


@pytest.mark.parametrize("slot,code,rule", [
    ("imports_extra", "import math\nx = 1", "slot_structure"),
    ("tool_body", "x = 1", "no_return"),
    ("helpers", "client = None", "reserved_name"),
    ("helpers", "def count_customers():\n    return 1", "reserved_name"),
    ("auth_logic", "class ToolError(Exception):\n    pass", "reserved_name"),
])
def test_structural_rules(slot, code, rule):
    _, findings = check(SPEC, {**SLOTS, slot: code})
    assert [f.rule for f in findings] == [rule] and findings[0].slot == slot


def test_tool_body_may_raise_instead_of_return_and_unwritten_slots_get_placeholders():
    _, findings = check(SPEC, {"tool_body": 'raise ToolError("not_supported", "no")'})
    assert findings == []
    rendered, findings = check(SPEC, {})
    assert findings == [] and 'raise ToolError("not_implemented"' in rendered.source


def test_checker_hook_receives_each_written_slot():
    seen = []

    def checker(tool, slot, code):
        seen.append((tool, slot))
        return [StaticFinding(rule="banned_call", slot=slot, line=1, message="no eval")] if "eval(" in code else []

    _, findings = check(SPEC, {**SLOTS, "helpers": "def f(s):\n    return eval(s)"}, checker=checker)
    assert seen == [("count_customers", s) for s in ("helpers", "auth_logic", "request_logic", "tool_body")]
    assert [(f.rule, f.slot) for f in findings] == [("banned_call", "helpers")]


# ---------------------------------------------------------------------- sandbox (real MCP SDK)
docker = pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1", reason="set AGENTOS_RUN_DOCKER=1 (needs Docker)")
SANDBOX_IMAGE = os.getenv("AGENTOS_SANDBOX_IMAGE", "agentos/sandbox:dev")
PROBE = """
import asyncio, importlib.util, json
spec = importlib.util.spec_from_file_location("server", "/tool/server.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
tools = asyncio.run(m.mcp.list_tools())
print(json.dumps({"names": [t.name for t in tools], "params": sorted(tools[0].input_schema["properties"])}))
for args in ({"tier": "platinum"}, {"tier": "PLATINUM"}):
    print(json.dumps(json.loads(asyncio.run(m.mcp.call_tool("count_customers", args)).content[0].text)))
"""


@pytest.mark.docker
@docker
def test_rendered_tool_loads_under_the_real_sdk_in_the_sandbox(tmp_path):
    (tmp_path / "server.py").write_text(render(SPEC, SLOTS).source, encoding="utf-8")
    # The sandbox runs as uid 10001: on Linux the pytest tmp dir (0700) must be readable by it.
    tmp_path.chmod(0o755)
    (tmp_path / "server.py").chmod(0o644)
    out = subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                          "--security-opt", "no-new-privileges", "-e", "APP_BASE_URL=http://simapp-staging:8000",
                          "-e", "APP_API_KEY=x", "-v", f"{tmp_path}:/tool:ro", SANDBOX_IMAGE, "python", "-c", PROBE],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    listing, invalid, offline = out.stdout.strip().splitlines()
    assert listing == '{"names": ["count_customers"], "params": ["state", "tier"]}'
    assert '"invalid_input"' in invalid           # the slot's own ToolError → error envelope
    assert '"network_error"' in offline           # no network: an envelope, not a crashed server


def test_a_tool_body_written_as_the_whole_function_is_unwrapped():
    from agentos.builder.template import unwrap_tool_body

    whole = 'def count_customers(tier: str | None = None) -> dict:\n    """Count."""\n    n = 1\n    return {"count": n}'
    assert unwrap_tool_body(whole, "count_customers") == '"""Count."""\nn = 1\nreturn {"count": n}'
    assert unwrap_tool_body(whole.replace("count_customers", "_run"), "count_customers").endswith('return {"count": n}')
    other = 'def helper():\n    return 1\nreturn {"count": helper()}'
    assert unwrap_tool_body(other, "count_customers") == other  # not a lone def of the tool: left for the checks
    assert unwrap_tool_body("def broken(:", "count_customers") == "def broken(:"


def test_re_imports_of_template_modules_are_dropped_and_rebinding_is_still_reported():
    from agentos.builder.template import drop_template_imports

    assert drop_template_imports("import json\nimport time, uuid\nimport re\ndef f():\n    import os\n    return 1") == \
        "import re\ndef f():\n    import os\n    return 1"  # only top-level lines; `import re` is not the template's
    spec, slots = KNOWN_GOOD["count_customers"]
    _, findings = check(spec, {**slots, "request_logic": "import json\nimport uuid\n" + slots["request_logic"]})
    assert findings == []
    _, findings = check(spec, {**slots, "helpers": "import json as time\n"})
    assert any(f.rule == "reserved_name" for f in findings)


def test_check_accepts_an_unwrapped_tool_body():
    spec, slots = KNOWN_GOOD["count_customers"]
    body = "def count_customers(tier: str | None = None, state: str | None = None) -> dict:\n" + \
        "\n".join("    " + line for line in slots["tool_body"].splitlines())
    _, findings = check(spec, {**slots, "tool_body": body})
    assert findings == []
