"""S13 checker contract and default Sandbox Broker path."""

import asyncio

import pytest

from agentos.builder.static_checks import check_slot
from agentos.sandbox import BrokerError, SandboxBroker, ToolBundle
from hidden.shopsim.tools import KNOWN_GOOD


def test_checker_reports_slot_relative_lines_and_ignores_source_suppressions():
    source = """import pathlib
if len([]) is 0:  # noqa: F632
    return {}
return {"answer": eval("42")}  # nosec
"""
    findings = check_slot("count_customers", "tool_body", source)
    by_rule = {finding.rule: finding for finding in findings}
    assert by_rule["import_not_allowed"].line == 1
    assert by_rule["ruff:F632"].line == 2
    assert by_rule["banned_call"].line == 4
    assert by_rule["bandit:B307"].line == 4
    assert {finding.slot for finding in findings} == {"tool_body"}


@pytest.mark.parametrize("call", ["open('out.txt', 'w')", "open('out.txt', mode=mode)",
                                  "open('out.txt', *args)", "open('out.txt', opener=opener)",
                                  "reader = open", "os.system('echo example')"])
def test_checker_rejects_banned_operations(call):
    assert any(finding.rule == "banned_call" for finding in check_slot("count_customers", "helpers", call))


def test_checker_allows_reference_tool():
    spec, slots = KNOWN_GOOD["count_customers"]
    assert all(not check_slot(spec.tool_name, slot, code.strip("\n")) for slot, code in slots.items())


def test_broker_default_checker_blocks_before_docker():
    async def docker(args, timeout=60):
        pytest.fail("Docker was called before the checker rejected the tool")

    spec, _ = KNOWN_GOOD["count_customers"]
    bundle = ToolBundle(spec=spec, slots={"tool_body": "return {'answer': eval('42')}"})
    with pytest.raises(BrokerError) as error:
        asyncio.run(SandboxBroker(docker=docker).start_tool("unit0001", bundle))
    assert error.value.code == "static_check_failed"
    assert any(finding.rule == "banned_call" for finding in error.value.findings)


def test_tool_body_must_return_at_its_top_level():
    wrapped = "def tool_body(x=None):\n    return {'a': 1}\n"  # the 4B's M2 recovery: the tool returned None
    assert [f.rule for f in check_slot("t", "tool_body", wrapped)] == ["no_return"]
    assert check_slot("t", "tool_body", "if args:\n    return {'a': 1}\nraise ToolError('x', 'y')\n") == []
    assert check_slot("t", "tool_body", "items = [1]\nreturn {'n': len(items)}\n") == []
    assert check_slot("t", "helpers", "def f():\n    pass\n") == []  # only tool_body is a function body


def test_undefined_names_are_found_across_the_whole_tool():
    from agentos.builder.template import check
    from hidden.factorysim.tools import REFERENCE

    ref = next(iter(REFERENCE.values()))
    slots = {**ref.slots, "auth_logic": "def get_token():\n    resp = 1\n    r.raise_for_status()\n    return resp\n"}
    _, findings = check(ref.spec, slots, check_slot)
    assert [(f.rule, f.slot, f.line) for f in findings] == [("undefined_name", "auth_logic", 3)]
    assert check(ref.spec, ref.slots, check_slot)[1] == []  # the reference tool is clean


def test_an_unused_local_is_not_a_finding():
    code = "def get_token():\n    resp = client.post('/x')\n    data = resp.json()\n    return API_KEY\n"
    assert check_slot("t", "auth_logic", code) == []


def test_style_rules_are_not_findings():
    code = 'path = f"/machines"\nif path == None:\n    pass\nfn = lambda: 1\nreturn {"path": path}\n'
    assert check_slot("t", "tool_body", code) == []


def test_a_slot_that_redefines_another_slots_function_is_flagged():
    """The 9B's run (TASK I19): request_logic defined get_token() again with a mock token, replacing auth_logic's."""
    from agentos.builder.template import check
    from hidden.factorysim.tools import REFERENCE

    ref = next(iter(REFERENCE.values()))
    request = "def get_token():\n    return 'mock_token'\n\n\n" + ref.slots["request_logic"]
    _, findings = check(ref.spec, {**ref.slots, "request_logic": request}, check_slot)
    assert [(f.rule, f.slot, f.line) for f in findings] == [("redefined_name", "request_logic", 1)]


def test_every_reference_tool_passes_the_whole_tool_checks():
    from agentos.builder.template import check
    from hidden.factorysim.tools import REFERENCE as FACTORY

    tools = [(ref.spec, ref.slots) for ref in FACTORY.values()] + list(KNOWN_GOOD.values())
    for spec, slots in tools:
        assert check(spec, slots, check_slot)[1] == [], spec.tool_name


def test_a_contract_function_written_in_an_earlier_slot_is_blamed_on_that_slot():
    """The guided 4B run (TASK I19): helpers defined a placeholder get_token, and the rejection was put on
    auth_logic, the slot that owns it, which then rewrote correct code 71 times."""
    from agentos.builder.template import check
    from hidden.factorysim.tools import REFERENCE

    ref = next(iter(REFERENCE.values()))
    helpers = ref.slots.get("helpers", "") + "\n\ndef get_token():\n    return 'placeholder'\n"
    _, findings = check(ref.spec, {**ref.slots, "helpers": helpers}, check_slot)
    assert [(f.rule, f.slot) for f in findings] == [("redefined_name", "helpers")]
    assert "auth_logic defines it" in findings[0].message


def test_the_slot_contract_names_the_owner_of_a_misplaced_function():
    from agentos.subagents.prompting import contract_findings

    findings = contract_findings("helpers", "def get_token():\n    return 'x'\n", {})
    assert [f.message for f in findings] == ["get_token belongs in auth_logic: do not define it in helpers"]
