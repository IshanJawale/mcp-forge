"""Contract tests for Ishan's week-1 interfaces (TEAM.md): tool schemas, Workbench, DocsIndex.

These rules hold for the fakes *and* the real implementations, so Soham can rely on them.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from agentos.builder import FakeWorkbench, Workbench, WorkbenchError, bump, fail_report, static_fail_report
from agentos.rag import Chunk, DocsError, DocsIndex, FakeDocs, chunk_markdown, load_docs
from agentos.schemas.tools import Diagnosis, Expectation, TestCase, TestReport, ToolSpec

run = asyncio.run


def spec(name: str = "refund_delayed") -> ToolSpec:
    return ToolSpec(
        tool_name=name, server_name="shopsim", description="Refund delayed orders.",
        input_schema={"type": "object", "properties": {"city": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"refunded": {"type": "integer"}}},
        endpoints_used=["GET /orders", "POST /refunds"], handles=["pagination:cursor", "auth_refresh"],
        examples=[{"description": "Pune", "args": {"city": "Pune"}}, {"description": "Mumbai", "args": {"city": "Mumbai"}}],
    )


def cases(n: int = 3) -> list[TestCase]:
    return [TestCase(name=f"case_{i}", args={"city": "Pune"}, expect={"kind": "ok"}) for i in range(1, n + 1)]


# ---------------------------------------------------------------------- schemas
def test_llm_style_json_parses_with_discriminated_expectations():
    raw = json.loads("""[
      {"name": "counts_all", "args": {"city": "Pune"}, "expect": {"kind": "count", "path": "refunded", "op": ">=", "value": 1}},
      {"name": "reason_is_delay", "args": {}, "expect": {"kind": "field", "path": "items[*].reason", "equals": "DELIVERY_DELAY"}},
      {"name": "bad_city", "args": {"city": ""}, "expect": {"kind": "error", "code": "invalid_input"}},
      {"name": "twice_same", "args": {"city": "Pune"}, "expect": {"kind": "idempotent"}}
    ]""")
    parsed = TypeAdapter(list[TestCase]).validate_python(raw)
    assert [type(c.expect).__name__ for c in parsed] == ["ExpectCount", "ExpectField", "ExpectError", "ExpectIdempotent"]


@pytest.mark.parametrize("bad", [
    {"name": "x1", "args": {}, "expect": {"kind": "magic"}},                       # unknown kind
    {"name": "Bad Name", "args": {}, "expect": {"kind": "ok"}},                    # not snake_case
    {"name": "x2", "args": {}, "expect": {"kind": "ok"}, "extra": 1},              # unknown field
    {"name": "x3", "args": {}, "expect": {"kind": "count", "path": "n", "op": "~", "value": 1}},
])
def test_invalid_test_cases_are_rejected(bad):
    with pytest.raises(ValidationError):
        TestCase.model_validate(bad)


def test_spec_requires_two_examples_and_endpoints():
    data = spec().model_dump()
    with pytest.raises(ValidationError):
        ToolSpec.model_validate({**data, "examples": data["examples"][:1]})
    with pytest.raises(ValidationError):
        ToolSpec.model_validate({**data, "endpoints_used": []})


def test_diagnosis_needs_a_fix_plan_on_a_real_slot():
    ok = Diagnosis(symptom="20 of 47", suspected_cause="no pagination", fix_plan=[{"slot": "request_logic",
                                                                                   "change": "follow next_cursor"}])
    assert ok.fix_plan[0].slot == "request_logic"
    with pytest.raises(ValidationError):
        Diagnosis(symptom="x", suspected_cause="y", fix_plan=[{"slot": "tests", "change": "loosen"}])
    with pytest.raises(ValidationError):
        Diagnosis(symptom="x", suspected_cause="y", fix_plan=[])


@pytest.mark.parametrize("model", [ToolSpec, TestCase, Diagnosis])
def test_model_facing_schemas_are_grammar_friendly(model):
    schema = json.dumps(model.model_json_schema())
    for unsupported in ("(?=", "(?!", "(?<", "\\b"):  # regex lookarounds / word boundaries break GBNF conversion
        assert unsupported not in schema
    assert TypeAdapter(Expectation).json_schema()  # the union compiles


def test_report_summary_matches_observation_format():
    r = fail_report("count_all_delayed", "expected refunded >= 47, got 20").model_copy(
        update={"tool": "refund_delayed", "version": "0.1.0"})
    assert r.summary() == ("[run_tests refund_delayed v0.1.0] 2/3 passed · "
                           "FAIL count_all_delayed: expected refunded >= 47, got 20")
    s = static_fail_report("banned_call", "subprocess is not allowed", "helpers").model_copy(
        update={"tool": "tool_t", "version": "0.1.0"})
    assert not s.passed and "banned_call" in s.summary()
    assert not TestReport(tool="tool_t", version="1", static_ok=True).passed  # zero tests never counts as passing


# ---------------------------------------------------------------------- Workbench rules
def test_fake_satisfies_the_protocol():
    assert isinstance(FakeWorkbench(), Workbench)
    assert bump("0.1.3", "patch") == "0.1.4" and bump("0.1.3", "minor") == "0.2.0" and bump("0.2.1", "major") == "1.0.0"


def test_happy_path_spec_build_test_register_call():
    wb = FakeWorkbench(call_results={"refund_delayed": [{"refunded": 47}]})

    async def flow():
        await wb.write_spec(spec())
        check = await wb.write_slot("refund_delayed", "tool_body", "return {'refunded': 0}")
        assert check.ok and check.version == "0.1.0"
        await wb.write_tests("refund_delayed", cases())
        report = await wb.run_tests("refund_delayed")
        assert report.passed and report.tool == "refund_delayed" and report.version == "0.1.0"
        reg = await wb.register("refund_delayed")
        res = await wb.call_tool("refund_delayed", {"city": "Pune"})
        return reg, res

    reg, res = run(flow())
    assert reg.version == "0.1.0" and res.ok and res.data == {"refunded": 47} and res.target == "live"
    assert wb.state("refund_delayed").lifecycle == "REGISTERED"


def test_failing_run_freezes_tests_and_next_slot_write_is_a_repair():
    wb = FakeWorkbench(test_reports={"refund_delayed": [fail_report("count_all", "expected >= 47, got 20")]})

    async def flow():
        await wb.write_spec(spec())
        await wb.write_slot("refund_delayed", "tool_body", "v1")
        await wb.write_tests("refund_delayed", cases())
        first = await wb.run_tests("refund_delayed")
        assert not first.passed
        with pytest.raises(WorkbenchError) as e:
            await wb.write_tests("refund_delayed", cases(4))
        assert e.value.code == "tests_frozen"
        with pytest.raises(WorkbenchError) as e:
            await wb.write_spec(spec())
        assert e.value.code == "spec_frozen"
        with pytest.raises(WorkbenchError) as e:
            await wb.register("refund_delayed")
        assert e.value.code == "tests_failing"
        check = await wb.write_slot("refund_delayed", "request_logic", "follow next_cursor")
        assert check.version == "0.1.1"  # one repair = one patch bump
        await wb.write_slot("refund_delayed", "tool_body", "v2")  # same repair, no second bump
        return wb.state("refund_delayed")

    st = run(flow())
    assert st.version == "0.1.1" and st.repairs == 1 and st.frozen


def test_register_requires_a_passing_run_on_the_current_version():
    from agentos.builder import pass_report

    wb = FakeWorkbench(test_reports={"tool_t": [fail_report("a", "x"), pass_report()]})

    async def flow():
        await wb.write_spec(spec("tool_t"))
        await wb.write_slot("tool_t", "tool_body", "v1")
        await wb.write_tests("tool_t", cases())
        await wb.run_tests("tool_t")                       # fails
        await wb.write_slot("tool_t", "tool_body", "v2")   # repair -> 0.1.1, untested
        with pytest.raises(WorkbenchError) as e:
            await wb.register("tool_t")
        assert e.value.code == "not_tested"
        assert (await wb.run_tests("tool_t")).passed
        return await wb.register("tool_t")

    assert run(flow()).version == "0.1.1"


@pytest.mark.parametrize("step,code", [
    ("slot_before_spec", "unknown_tool"),
    ("bad_slot", "invalid_slot"),
    ("too_few_tests", "too_few_tests"),
    ("run_without_body", "missing_slots"),
    ("run_without_tests", "no_tests"),
    ("live_call_unregistered", "not_registered"),
])
def test_rule_violations_raise_actionable_errors(step, code):
    wb = FakeWorkbench()

    async def flow():
        if step == "slot_before_spec":
            await wb.write_slot("nope", "tool_body", "x")
        await wb.write_spec(spec("tool_t"))
        if step == "bad_slot":
            await wb.write_slot("tool_t", "everything", "x")  # type: ignore[arg-type]
        if step == "too_few_tests":
            await wb.write_tests("tool_t", cases(2))
        if step == "run_without_body":
            await wb.write_tests("tool_t", cases())
            await wb.run_tests("tool_t")
        await wb.write_slot("tool_t", "tool_body", "x")
        if step == "run_without_tests":
            await wb.run_tests("tool_t")
        if step == "live_call_unregistered":
            await wb.call_tool("tool_t", {}, target="live")

    with pytest.raises(WorkbenchError) as e:
        run(flow())
    assert e.value.code == code and e.value.message


def test_staging_calls_allowed_before_registration_and_respec_bumps_minor():
    wb = FakeWorkbench()

    async def flow():
        await wb.write_spec(spec("tool_t"))
        await wb.write_slot("tool_t", "tool_body", "x")
        res = await wb.call_tool("tool_t", {}, target="staging")
        await wb.write_tests("tool_t", cases())
        await wb.run_tests("tool_t")
        st = await wb.write_spec(spec("tool_t"), respec=True)  # controller-approved respec
        return res, st

    res, st = run(flow())
    assert res.ok and res.target == "staging"
    assert st.version == "0.2.0" and not st.frozen and st.test_cases == 0 and "tool_body" in st.slots_filled


# ---------------------------------------------------------------------- DocsIndex
DOCS = FakeDocs()


def test_fake_docs_satisfies_the_protocol_and_covers_every_page():
    assert isinstance(DOCS, DocsIndex)
    pages = {c.page for c in DOCS.chunks}
    assert len(pages) == 32 and "guides/refund-policy.md" in pages
    assert all(c.chunk_id.startswith(c.page + "#") for c in DOCS.chunks)
    assert len({c.chunk_id for c in DOCS.chunks}) == len(DOCS.chunks)
    assert max(len(c.text.split()) for c in DOCS.chunks) * 1.3 <= 400


@pytest.mark.parametrize("query,page", [
    ("refund cash on delivery wallet", "guides/refund-policy.md"),
    ("token expired refresh", "authentication.md"),
    ("batch update tickets limit", "tickets.md"),
    ("idempotency key retry 503", "idempotency.md"),
])
def test_search_finds_the_right_page(query, page):
    assert page in {c.page for c in DOCS.search(query, k=4)}


def test_read_roundtrip_and_unknown_chunk():
    first = DOCS.search("pagination cursor", k=1)[0]
    assert DOCS.read(first.chunk_id).text == first.text
    with pytest.raises(DocsError) as e:
        DOCS.read("orders.md#does-not-exist")
    assert e.value.code == "unknown_chunk" and "search_docs" in e.value.message


def test_corrections_need_evidence_are_prioritised_and_reset():
    docs = FakeDocs()
    cid = "orders.md#list-orders"
    assert not docs.propose_correction(cid, "filter min_delay_days", "min_delivery_delay_days", []).accepted
    assert not docs.propose_correction("nope.md#x", "a", "b", ["event:1"]).accepted
    v = docs.propose_correction(cid, "filter min_delay_days", "API wants min_delivery_delay_days", ["event:42"])
    assert v.accepted
    hit = next(c for c in docs.search("orders filter", k=4) if c.chunk_id == cid)
    assert "min_delivery_delay_days" in (hit.correction or "")
    assert docs.read(cid).correction
    docs.reset_corrections()
    assert docs.read(cid).correction is None


def test_chunker_ignores_headings_in_code_fences_and_dedupes_ids():
    md = "# Page\nintro\n## Usage\ntext\n```\n# not a heading\n```\n## Usage\nagain\n"
    chunks = chunk_markdown("x.md", md)
    assert [c.chunk_id for c in chunks] == ["x.md#page", "x.md#usage", "x.md#usage-2"]
    assert "# not a heading" in chunks[1].text
    assert isinstance(chunks[0], Chunk)


def test_never_indexes_hidden():
    with pytest.raises(ValueError):
        load_docs(Path(__file__).resolve().parents[2] / "hidden" / "shopsim")
