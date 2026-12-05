"""MCP client for generated tools over streamable HTTP (PLAN §13.1 stages 5-7, §14.2; TEAM.md I6).

The harness talks to a tool only through its MCP URL (from the Sandbox Broker). Results come back
as the template's JSON text (PLAN §13.3) and are normalised into `ToolCallResult`:

- `{"error": {"code", "message", ...}}` → ok=False with that code (the tool's own error envelope);
- an MCP-level error (`is_error`, e.g. arguments that fail the input schema) → `invalid_call`;
- no answer within the per-call timeout (20 s) → `timeout`; unreachable → `unreachable`.

`check_listing` is the MCP smoke test: `list_tools` must match the ToolSpec.

Owner: Ishan (TEAM.md). Status: built.
"""

from __future__ import annotations

import json
import time
from typing import Any, Literal

from mcp import Client
from pydantic import BaseModel

from agentos.limits import sandbox_limits
from agentos.schemas.tools import ToolCallResult, ToolError, ToolSpec

CALL_TIMEOUT_S = sandbox_limits().call_timeout_s  # config/harness.yaml (PLAN §14.2)


class ToolListing(BaseModel):
    name: str
    description: str = ""
    params: list[str]
    required: list[str] = []


async def list_tools(url: str, *, timeout: float = CALL_TIMEOUT_S) -> list[ToolListing]:
    async with Client(url, read_timeout_seconds=timeout) as client:
        result = await client.list_tools()
    return [ToolListing(name=t.name, description=t.description or "", params=sorted(t.input_schema.get("properties", {})),
                        required=sorted(t.input_schema.get("required", [])))
            for t in result.tools]


def check_listing(spec: ToolSpec, tools: list[ToolListing]) -> list[str]:
    """MCP smoke test (PLAN §13.1 stage 7): problems found, empty if the listing matches the spec."""
    match = [t for t in tools if t.name == spec.tool_name]
    if not match:
        return [f"tool '{spec.tool_name}' is not listed (found: {', '.join(t.name for t in tools) or 'none'})"]
    tool = match[0]
    expected = sorted(spec.input_schema.get("properties", {}))
    problems = []
    if tool.params != expected:
        problems.append(f"parameters {tool.params} differ from the spec {expected}")
    if tool.required != sorted(spec.input_schema.get("required", [])):
        problems.append(f"required parameters {tool.required} differ from the spec")
    return problems


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


async def call_tool(url: str, spec: ToolSpec, args: dict[str, Any], *, target: Literal["live", "staging"] = "staging",
                    timeout: float = CALL_TIMEOUT_S) -> ToolCallResult:
    started = time.perf_counter()

    def result(ok: bool, data: Any = None, error: ToolError | None = None) -> ToolCallResult:
        return ToolCallResult(tool=spec.tool_name, version=spec.version, target=target, ok=ok, data=data, error=error,
                              duration_ms=round((time.perf_counter() - started) * 1000))

    try:
        async with Client(url, read_timeout_seconds=timeout) as client:
            response = await client.call_tool(spec.tool_name, args, read_timeout_seconds=timeout)
    except TimeoutError:
        return result(False, error=ToolError(code="timeout", message=f"no answer within {timeout:g}s"))
    except Exception as exc:  # transport failures surface in several exception types across SDK layers
        text = f"{type(exc).__name__}: {exc}"
        code = "timeout" if "timeout" in text.lower() or "timed out" in text.lower() else "unreachable"
        return result(False, error=ToolError(code=code, message=text[:300]))

    texts = [c.text for c in getattr(response, "content", []) if getattr(c, "type", None) == "text"]
    payload = _parse(texts[0]) if texts else None
    if getattr(response, "is_error", False):
        return result(False, error=ToolError(code="invalid_call", message=str(payload)[:300]))
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        return result(False, data=payload, error=ToolError(code=str(err.get("code", "error")),
                                                           message=str(err.get("message", ""))[:300],
                                                           hint=err.get("hint")))
    return result(True, data=payload)
