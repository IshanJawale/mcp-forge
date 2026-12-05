"""Run limits come from config/harness.yaml (PLAN §14.2)."""

from agentos.builder.runner import SUITE_TIMEOUT_S
from agentos.limits import SandboxLimits, sandbox_limits
from agentos.mcp_client import CALL_TIMEOUT_S


def test_limits_come_from_the_config_file():
    limits = sandbox_limits()
    assert (CALL_TIMEOUT_S, SUITE_TIMEOUT_S) == (limits.call_timeout_s, limits.suite_timeout_s) == (60, 300)


def test_missing_file_or_keys_fall_back_to_defaults(tmp_path):
    assert sandbox_limits(tmp_path / "absent.yaml") == SandboxLimits()
    (tmp_path / "h.yaml").write_text("sandbox:\n  call_timeout_s: 5\n", encoding="utf-8")
    assert sandbox_limits(tmp_path / "h.yaml") == SandboxLimits(call_timeout_s=5)


def test_a_call_fits_in_a_suite():
    limits = sandbox_limits()
    assert limits.call_timeout_s < limits.suite_timeout_s
