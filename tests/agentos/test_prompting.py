"""Builder / test_writer / debugger prompts (AGENT.md §4, TEAM I10)."""

from __future__ import annotations

import pytest

from agentos.builder.workbench import Attempt
from agentos.schemas.results import EndpointNote, ResearchNotes
from agentos.schemas.tools import SLOT_NAMES, StaticFinding, TestReport, TestResult
from agentos.subagents.prompting import (
    SLOT_MAX_TOKENS,
    PromptError,
    builder_prompt,
    builder_step,
    debugger_prompt,
    defined_functions,
    fill,
    load_prompt,
    placeholders,
    slot_guides,
    slots_block,
)
from agentos.subagents.prompting import test_writer_prompt as writer_prompt  # not a test function
from hidden.shopsim.tools import BROKEN, KNOWN_GOOD

SPEC, SLOTS = KNOWN_GOOD["count_customers"]
NOTES = ResearchNotes(endpoints=[EndpointNote(method="GET", path="/v1/customers", params=["tier", "cursor"],
                                              response_fields=["data", "has_more", "next_cursor"])],
                      auth="Bearer token", pagination="cursor", limits="", conventions="", gotchas=["20 per page"],
                      contradictions=[], sources=["doc:customers"])


def test_fill_replaces_only_identifiers_and_is_strict():
    assert fill('{a} {"kind": "ok"} {b c}', {"a": "x"}) == 'x {"kind": "ok"} {b c}'
    with pytest.raises(PromptError, match="missing"):
        fill("{a} {b}", {"a": "x"})
    with pytest.raises(PromptError, match="unknown"):
        fill("{a}", {"a": "x", "z": "y"})


@pytest.mark.parametrize("name", ["builder", "test_writer", "debugger"])
def test_prompt_files_exist_and_stay_short(name):
    text = load_prompt(name)
    assert placeholders(text) and len(text.split()) < 350  # small-model budget (CLAUDE.md)


def test_builder_prompt_renders_with_no_leftover_placeholders():
    text = builder_prompt(SPEC, NOTES, {"helpers": ""}, last_check=[
        StaticFinding(rule="syntax", message="invalid syntax", slot="auth_logic", line=3)])
    assert "{" + "spec}" not in text and SPEC.tool_name in text and "GET /v1/customers" in text
    assert "auth_logic line 3 syntax: invalid syntax" in text
    assert "gotcha: 20 per page" in text


def test_every_slot_has_a_guide_and_a_budget():
    assert set(slot_guides()) == set(SLOT_NAMES) == set(SLOT_MAX_TOKENS)
    step = builder_step(SPEC, "tool_body")
    assert "def count_customers(tier: str | None = None, state: str | None = None) -> dict:" in step



def test_imports_are_a_menu_choice_made_after_the_code():
    from agentos.subagents.prompting import (
        BUILD_ORDER,
        IMPORT_CHOICES,
        imports_content,
        imports_schema,
        imports_step,
    )

    assert BUILD_ORDER[-1] == "imports_extra" and set(BUILD_ORDER) == set(SLOT_NAMES)
    step = imports_step({"helpers": "def f(ts):\n    return datetime.fromisoformat(ts)"})
    assert "datetime.fromisoformat" in step and all(c in step for c in IMPORT_CHOICES)
    assert imports_schema()["properties"]["imports"]["items"]["enum"] == list(IMPORT_CHOICES)
    assert imports_content('{"imports": ["from typing import Any", "import re"]}') == "import re\nfrom typing import Any"
    assert imports_content('{"imports": []}') == ""
    assert imports_content('{"imports": ["import os"]}') is None and imports_content("import re") is None


def test_slots_block_lists_the_functions_later_slots_can_call():
    block = slots_block({"auth_logic": SLOTS["auth_logic"], "request_logic": SLOTS["request_logic"]})
    assert "still to write: helpers, tool_body, imports_extra" in block
    for name in defined_functions(SLOTS["request_logic"]):
        assert name in block
    assert defined_functions("def f(a, b=1):\n    return a") == ["f(a, b=1)"]
    assert defined_functions("def broken(:") == []


def test_test_writer_never_sees_code():
    text = writer_prompt(SPEC, NOTES)
    assert SLOTS["request_logic"].strip().splitlines()[0] not in text
    assert '{"kind": "idempotent"}' in text


def test_debugger_prompt_shows_code_failures_and_history():
    broken, _ = BROKEN["no_pagination"]
    report = TestReport(tool="count_customers", version="0.1.1", static_ok=True, results=[
        TestResult(name="platinum_maharashtra", source="case", passed=True),
        TestResult(name="all_customers_paginated", source="case", passed=False, message="expected count == 520, got 50")])
    history = [Attempt(version="0.1.0", kind="build", slots_changed=["request_logic"], passed=False,
                       summary="1/2 passed", failing=["all_customers_paginated"])]
    text = debugger_prompt(SPEC, {**SLOTS, **broken}, report, observations=["[api_probe GET /v1/customers] 200"],
                           history=history)
    assert "1/2 passed\nFAIL all_customers_paginated: expected count == 520, got 50" in text
    assert "--- request_logic" in text and "v0.1.0 build: failed" in text and "[api_probe" in text


def test_extract_code_takes_the_first_block_even_if_cut_off():
    from agentos.subagents.prompting import extract_code

    assert extract_code("Sure:\n```python\nx = 1\n```\nDone.") == "x = 1"
    assert extract_code("```\nx = 1\ny = 2") == "x = 1\ny = 2"  # token cap hit before the closing fence
    assert extract_code("x = 1") == "x = 1"


def test_test_writer_sees_the_exact_parameter_list():
    from agentos.subagents.prompting import params_block

    assert params_block(SPEC) == "tier (string), state (string)"
    assert "ARGS: use only these parameters, with these types: tier (string), state (string)." in writer_prompt(SPEC, NOTES)


def test_contract_findings_catch_wrapped_missing_and_redefined_functions():
    from agentos.subagents.prompting import contract_findings

    auth = "def get_token():\n    return 't'\ndef renew_token():\n    return 't'"
    assert contract_findings("auth_logic", auth, {}) == []
    wrapped = "def auth_logic():\n    def get_token():\n        return 't'"
    msgs = [f.message for f in contract_findings("auth_logic", wrapped, {})]
    assert any("do not wrap" in m for m in msgs) and any("get_token(), renew_token()" in m for m in msgs)
    req = "def get_token():\n    return 'x'\ndef api_get(path, params):\n    return {}\ndef get_all(path, params):\n    return []"
    msgs = [f.message for f in contract_findings("request_logic", req, {"auth_logic": auth})]
    assert msgs == ["get_token already defined in auth_logic: call it, do not define it again"]
    assert contract_findings("tool_body", "return {'count': 1}", {"auth_logic": auth}) == []
    assert [f.rule for f in contract_findings("helpers", "def helpers(x):\n    return x", {})] == ["slot_contract"]


def test_builder_prompt_carries_the_code_rules():
    text = builder_prompt(SPEC, NOTES, {})
    assert "CODE RULES" in text
    assert "Use the names you assigned" in text
    assert "When editing, change only what LAST CHECK" in text
