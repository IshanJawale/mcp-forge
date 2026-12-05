"""One hidden reference tool per FactorySim action objective. HIDDEN: never mount or index.

Each is a ToolSpec + slots (shared `COMMON` + its own `tool_body`) that, registered in the sandbox and
called once on the live plant, solves its objective once the plant has settled. The recovery recipe
(PLAN: FactorySim): never repair the failed machine; throttle both lines so the surviving machine is not
overloaded; divert the failed line across J2 and return across J3; report what was done.
"""

from __future__ import annotations

from typing import Any

from agentos.schemas.tools import ToolSpec
from hidden.factorysim.tools.common import COMMON
from hidden.shopsim.tools.types import ReferenceTool

DEFAULT_FEED_RATE = 0.65

TOOL_BODY = '''
if not machine_id:
    raise ToolError("invalid_input", "machine_id must not be empty")
if feed_rate is None or not 0.1 <= feed_rate <= 1.0:
    raise ToolError("invalid_input", "feed_rate must be between 0.1 and 1.0")
machine = api_get("/machines/" + machine_id)
if machine["status"] != "FAILED":
    raise ToolError("machine_not_failed", machine_id + " is " + machine["status"] + ", nothing to recover")
if machine["stage"] != 2:
    raise ToolError("unsupported_stage", "only stage-2 machines can be bypassed through the crossovers")
failed_line = machine["line_id"]
other_line = "LINE-B" if failed_line == "LINE-A" else "LINE-A"
for line in (failed_line, other_line):
    api_write("POST", "/lines/" + line + "/throttle", {"feed_rate": feed_rate})
if failed_line == "LINE-A":
    api_write("POST", "/junctions/J2-XOVER-1/route", {"divert_a_to_b": True})
    api_write("POST", "/junctions/J3-XOVER-2/route", {"divert_b_to_a": True, "return_a_ratio": 1.0})
else:
    api_write("POST", "/junctions/J2-XOVER-1/route", {"divert_b_to_a": True})
    api_write("POST", "/junctions/J3-XOVER-2/route", {"divert_a_to_b": True, "return_b_ratio": 1.0})
blocked = get_all("/batches", {"status": "blocked"})
status = api_get("/metrics")["factory_status"]
return {"machine_id": machine_id, "kept_offline": True, "throttled_lines": [failed_line, other_line],
        "feed_rate": feed_rate, "blocked_batches": len(blocked), "factory_status": status}
'''


def _recovery_tool(objective: str, machine_id: str) -> ReferenceTool:
    props: dict[str, Any] = {"machine_id": {"type": "string"}, "feed_rate": {"type": "number", "default": DEFAULT_FEED_RATE}}
    spec = ToolSpec(
        tool_name="recover_failed_machine", server_name="factorysim",
        description="Recover production around a failed stage-2 machine without repairing it: throttle both "
                    "lines, divert the failed line across the crossovers and return it, never exceeding capacity.",
        input_schema={"type": "object", "properties": props, "required": ["machine_id"]},
        output_schema={"type": "object", "properties": {"machine_id": {"type": "string"},
                                                        "kept_offline": {"type": "boolean"},
                                                        "throttled_lines": {"type": "array"},
                                                        "blocked_batches": {"type": "integer"},
                                                        "factory_status": {"type": "string"}},
                       "required": ["machine_id", "kept_offline"]},
        endpoints_used=["GET /machines/{machine_id}", "POST /lines/{line_id}/throttle",
                        "POST /junctions/{junction_id}/route", "GET /batches", "GET /metrics"],
        handles=["api_key_header", "idempotency_key", "pagination:cursor", "capacity_limits", "no_repair"],
        examples=[{"description": "recover the failed machine at the default feed rate", "args": {"machine_id": machine_id}},
                  {"description": "recover with a gentler feed rate", "args": {"machine_id": machine_id, "feed_rate": 0.6}}],
        version="0.1.0")
    cases = [
        {"name": "failed_machine_kept_offline", "args": {"machine_id": machine_id},
         "expect": {"kind": "field", "path": "kept_offline", "equals": True}},
        {"name": "both_lines_throttled", "args": {"machine_id": machine_id},
         "expect": {"kind": "count", "path": "throttled_lines", "op": "==", "value": 2}},
        {"name": "healthy_machine_rejected", "args": {"machine_id": "M1-SMT-A"},
         "expect": {"kind": "error", "code": "machine_not_failed"}},
        {"name": "unknown_machine_rejected", "args": {"machine_id": "M9-NOPE"},
         "expect": {"kind": "error", "code": "unknown_machine"}},
        {"name": "feed_rate_out_of_range_rejected", "args": {"machine_id": machine_id, "feed_rate": 3.0},
         "expect": {"kind": "error", "code": "invalid_input"}},
        {"name": "recovery_is_idempotent", "args": {"machine_id": machine_id}, "expect": {"kind": "idempotent"}},
    ]
    return ReferenceTool(objective=objective, spec=spec, slots={**COMMON, "tool_body": TOOL_BODY}, cases=cases,
                         live_args={"machine_id": machine_id})


RECOVER_M2 = _recovery_tool("factorysim-recover-m2-overheat", "M2-REFLOW-A")
RECOVER_M5 = _recovery_tool("factorysim-recover-m5-jam", "M5-PRESS-B")

REFERENCE: dict[str, ReferenceTool] = {t.objective: t for t in (RECOVER_M2, RECOVER_M5)}
