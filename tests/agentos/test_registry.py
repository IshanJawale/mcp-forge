"""S14 registry persistence, provenance, and registration rules."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from agentos.registry import Registry, RegistryError, ToolRevision
from agentos.schemas.tools import ExpectOk, TestCase, TestReport, TestResult
from hidden.shopsim.tools import KNOWN_GOOD


def revision(version="0.1.0", *, passed=True, body="return {'count': 1}"):
    spec, _ = KNOWN_GOOD["count_customers"]
    spec = spec.model_copy(update={"version": version})
    report = TestReport(
        tool=spec.tool_name, version=version, static_ok=True,
        results=[TestResult(name="count", source="case", passed=passed)],
    )
    case = TestCase(name="count", args={}, expect=ExpectOk(kind="ok"))
    return ToolRevision(spec=spec, slots={"tool_body": body}, cases=[case], report=report,
                        model="builder-small", config={"seed": 42}, event_ids=[uuid4()])


def test_registry_persists_tested_versions_and_registration(tmp_path):
    path = tmp_path / "session" / "tools.sqlite"
    registry = Registry(path)
    entry = revision()
    tool, version = entry.spec.tool_name, entry.spec.version
    assert registry.get(tool, version) is None
    registry.save(entry)
    assert registry.lifecycle(tool, version) == "TESTED"
    assert registry.register(tool, version).server_name == entry.spec.server_name

    reopened = Registry(path)
    reopened.save(entry)
    assert reopened.get(tool, version) == entry
    assert reopened.lifecycle(tool, version) == "REGISTERED"


def test_registry_rejects_conflicting_and_failing_versions(tmp_path):
    registry = Registry(tmp_path / "tools.sqlite")
    entry = revision(passed=False)
    tool, version = entry.spec.tool_name, entry.spec.version
    with pytest.raises(RegistryError, match="no saved test report"):
        registry.register(tool, version)
    registry.save(entry)
    with pytest.raises(RegistryError, match="different contents"):
        registry.save(revision())
    with pytest.raises(RegistryError, match="did not pass"):
        registry.register(tool, version)
    assert registry.get(tool, version) == entry
    assert registry.lifecycle(tool, version) == "TESTED"


def test_registry_orders_versions_numerically_and_diffs_changed_slots(tmp_path):
    registry = Registry(tmp_path / "tools.sqlite")
    old = revision("0.1.2")
    new = revision("0.1.10", body="return {'count': 2}")
    for entry in (new, old):
        registry.save(entry)
    tool = old.spec.tool_name
    assert registry.versions(tool) == ["0.1.2", "0.1.10"]
    assert set(patches := registry.diff(tool, "0.1.2", "0.1.10")) == {"tool_body"}
    assert "-return {'count': 1}" in patches["tool_body"]
    assert "+return {'count': 2}" in patches["tool_body"]
    with pytest.raises(RegistryError, match="missing"):
        registry.diff(tool, "0.1.2", "0.1.3")


def test_revision_rejects_a_report_for_another_version():
    original = revision()
    with pytest.raises(ValidationError, match="test report must match"):
        ToolRevision.model_validate({
            **original.model_dump(), "report": revision("0.1.1").report,
        })
