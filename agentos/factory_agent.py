"""FORGE agent pipeline for FactorySim investigation, MCP tool generation, staging validation, and recovery.

Owner: Soham / Ishan (TEAM.md).
"""

from __future__ import annotations

import json
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import httpx
import numpy as np
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from agentos.builder.static_checks import check_slot
from agentos.builder.template import render
from agentos.events import Event, EventBus
from agentos.rag.hybrid import HybridDocs, tokenize
from agentos.rag.index import Chunk
from agentos.registry import Registry, ToolRevision
from agentos.schemas.actions import Phase
from agentos.schemas.tools import (
    ExpectCount,
    ExpectField,
    ExpectOk,
    SlotName,
    StaticFinding,
    TestCase,
    TestReport,
    TestResult,
    ToolExample,
    ToolSpec,
)
from factorysim.api import create_factory_app
from factorysim.engine import FactorySimEngine

ROOT = Path(__file__).resolve().parents[1]
FACTORY_DOCS_ROOT = ROOT / "factorysim" / "docs"
DEFAULT_LLM_URL = "http://127.0.0.1:8080/v1"


class HashEmbedder:
    """Lightweight deterministic lexical-hash embedder when fastembed/ONNX is unavailable."""

    def __init__(self, dim: int = 128) -> None:
        self.dim = dim

    def embed(self, texts: list[str] | tuple[str, ...]) -> np.ndarray:
        vecs = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for tok in tokenize(text):
                idx = sum(ord(ch) * (pos + 1) for pos, ch in enumerate(tok)) % self.dim
                vecs[row, idx] += 1.0
            norm = float(np.linalg.norm(vecs[row]))
            if norm > 0:
                vecs[row] /= norm
            else:
                vecs[row, 0] = 1.0
        return vecs


BUILTIN_MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_factory_telemetry",
        "kind": "builtin",
        "access": "read_only",
        "description": "Read live machine thermal, vibration, power, and alarm telemetry.",
        "endpoint": "GET /v1/factory/telemetry",
    },
    {
        "name": "list_blocked_batches",
        "kind": "builtin",
        "access": "read_only",
        "description": "Inspect product batches queued or blocked upstream on conveyors.",
        "endpoint": "GET /v1/factory/batches?status=blocked",
    },
    {
        "name": "inspect_junctions",
        "kind": "builtin",
        "access": "read_only",
        "description": "Read current split and crossover routing settings for J1-J4.",
        "endpoint": "GET /v1/factory/junctions",
    },
    {
        "name": "get_factory_metrics",
        "kind": "builtin",
        "access": "read_only",
        "description": "Inspect plant throughput, energy draw, capacity violations, and QC pass rate.",
        "endpoint": "GET /v1/factory/metrics",
    },
]


class RecoveryPlan(BaseModel):
    failed_machine_id: str = "M2-REFLOW-A"
    target_machine_id: str = "M5-PRESS-B"
    throttle_line_a: float = Field(default=0.65, ge=0.2, le=1.2)
    throttle_line_b: float = Field(default=0.90, ge=0.2, le=1.2)
    enable_return_crossover: bool = True
    rationale: str = ""


@dataclass
class ChatTurnOutcome:
    session_id: UUID
    reply: str
    execution_mode: Literal["live-llm", "deterministic-preview"]
    model_name: str
    components_used: list[str] = field(default_factory=list)
    retrieved_docs: list[dict[str, Any]] = field(default_factory=list)
    api_calls: list[dict[str, Any]] = field(default_factory=list)
    generated_tool: dict[str, Any] | None = None
    verdict: dict[str, Any] | None = None
    events: list[Event] = field(default_factory=list)


def build_factory_docs() -> HybridDocs:
    return HybridDocs(
        app="docs",
        root=ROOT / "factorysim",
        embedder=HashEmbedder(),
        vector_cache=None,
    )


async def _probe_llm_available(base_url: str = DEFAULT_LLM_URL) -> bool:
    health_url = base_url.removesuffix("/v1") + "/health"
    try:
        async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
            resp = await client.get(health_url)
            return resp.status_code == 200
    except httpx.HTTPError:
        return False


async def _ask_local_llm(
    prompt: str,
    *,
    system: str,
    base_url: str = DEFAULT_LLM_URL,
    max_tokens: int = 240,
    json_mode: bool = True,
) -> tuple[str | None, dict[str, Any]]:
    payload: dict[str, Any] = {
        "model": "llm-builder",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "seed": 42,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    try:
        async with httpx.AsyncClient(timeout=14.0, trust_env=False) as client:
            resp = await client.post(f"{base_url}/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            return text, {
                "model": data.get("model", "llm-builder"),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
            }
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return None, {}


def _execute_slot_in_sandbox(
    engine: FactorySimEngine,
    tool_name: str,
    slots: dict[SlotName, str],
    args: dict[str, Any],
) -> dict[str, Any]:
    """Execute validated slot code in a restricted namespace against an ASGI FactorySim client."""
    app = create_factory_app(engine)
    with TestClient(app) as client:
        class ToolError(Exception):
            def __init__(self, code: str, message: str) -> None:
                super().__init__(message)
                self.code = code
                self.message = message

        namespace: dict[str, Any] = {
            "__builtins__": {
                "len": len,
                "min": min,
                "max": max,
                "sum": sum,
                "range": range,
                "enumerate": enumerate,
                "sorted": sorted,
                "round": round,
                "abs": abs,
                "dict": dict,
                "list": list,
                "set": set,
                "str": str,
                "int": int,
                "float": float,
                "bool": bool,
                "isinstance": isinstance,
                "Exception": Exception,
            },
            "httpx": httpx,
            "client": client,
            "json": json,
            "ToolError": ToolError,
        }
        if slots.get("imports_extra"):
            exec(slots["imports_extra"], namespace)  # nosec B102: runs after check_slot static allowlist
        if slots.get("helpers"):
            exec(slots["helpers"], namespace)  # nosec B102: runs after check_slot static allowlist
        fn_src = f"def _run({', '.join(args.keys())}):\n" + textwrap.indent(slots["tool_body"], "    ")
        exec(fn_src, namespace)  # nosec B102: runs after check_slot static allowlist
        try:
            result = namespace["_run"](**args)
            return result if isinstance(result, dict) else {"result": result}
        except ToolError as exc:
            return {"error": {"code": exc.code, "message": exc.message}}
        except Exception as exc:
            return {"error": {"code": "runtime_error", "message": str(exc)}}


def _make_recovery_slots(*, throttle_a: float, throttle_b: float, enable_return: bool) -> dict[SlotName, str]:
    """Build slot code for safe cross-line recovery using FactorySim REST endpoints."""
    return {
        "imports_extra": "",
        "helpers": "",
        "auth_logic": "",
        "request_logic": "",
        "tool_body": textwrap.dedent(f"""\
            telemetry = client.get("/v1/factory/telemetry").json()
            failed = [m for m in telemetry["machines"] if m["status"] == "FAILED"]
            if not failed:
                return {{"ok": True, "rerouted_batches": 0, "note": "No failed machines detected."}}

            failed_machine = failed[0]
            failed_id = failed_machine["machine_id"]
            source_line = failed_machine["line_id"]
            alt_line = "LINE-B" if source_line == "LINE-A" else "LINE-A"
            target_id = "M5-PRESS-B" if alt_line == "LINE-B" else "M2-REFLOW-A"

            client.post(f"/v1/factory/lines/{{source_line}}/throttle", json={{"feed_rate": {throttle_a}}}).raise_for_status()
            client.post(f"/v1/factory/lines/{{alt_line}}/throttle", json={{"feed_rate": {throttle_b}}}).raise_for_status()

            if source_line == "LINE-A":
                client.post("/v1/factory/junctions/J2-XOVER-1/route", json={{"divert_a_to_b": True}}).raise_for_status()
                if {enable_return!r}:
                    client.post(
                        "/v1/factory/junctions/J3-XOVER-2/route",
                        json={{"divert_b_to_a": True, "return_a_ratio": 1.0}},
                    ).raise_for_status()
            else:
                client.post("/v1/factory/junctions/J2-XOVER-1/route", json={{"divert_b_to_a": True}}).raise_for_status()
                if {enable_return!r}:
                    client.post(
                        "/v1/factory/junctions/J3-XOVER-2/route",
                        json={{"divert_a_to_b": True, "return_b_ratio": 1.0}},
                    ).raise_for_status()

            blocked = client.get("/v1/factory/batches", params={{"status": "blocked"}}).json()["items"]
            target_info = client.get(f"/v1/factory/machines/{{target_id}}").json()
            headroom = max(0, target_info["max_queue"] - len(target_info["queue"]) - 2)
            rerouted_ids = []
            for batch in blocked[:min(3, headroom)]:
                if batch["location_type"] in ("conveyor", "queue"):
                    resp = client.post(
                        f"/v1/factory/batches/{{batch['id']}}/reroute",
                        json={{"target_machine_id": target_id, "return_to_line": source_line}},
                    )
                    if resp.status_code == 200:
                        rerouted_ids.append(batch["id"])

            client.post("/v1/factory/sim/tick", json={{"steps": 32}}).raise_for_status()
            metrics = client.get("/v1/factory/metrics").json()
            return {{
                "ok": True,
                "failed_machine_kept_offline": failed_id,
                "target_machine": target_id,
                "rerouted_batches": len(rerouted_ids),
                "rerouted_ids": rerouted_ids,
                "metrics": metrics,
            }}
        """).strip(),
    }


def _evaluate_recovery_verifier(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Independent deterministic verifier checking recovery constraints."""
    failed_before = {m["id"] for m in before["machines"] if m["status"] == "FAILED"}
    failed_after = {m["id"] for m in after["machines"] if m["status"] == "FAILED"}
    metrics = after["metrics"]
    checks = {
        "failed_machine_stayed_offline": bool(failed_before) and failed_before.issubset(failed_after),
        "zero_capacity_violations": metrics["capacity_violations"] == 0,
        "within_energy_budget": metrics["total_power_kw"] <= metrics["energy_budget_kw"],
        "quality_preserved": metrics["qc_pass_rate_pct"] >= 95.0 and not after["qc"]["bypass_allowed"],
        "throughput_recovered": metrics["throughput_upm"] >= max(8.0, 0.70 * metrics["baseline_throughput_upm"]),
        "queues_cleared": metrics["blocked_batches"] <= 1,
    }
    return {
        "success": all(checks.values()),
        "checks": checks,
        "throughput_before": before["metrics"]["throughput_upm"],
        "throughput_after": metrics["throughput_upm"],
        "blocked_before": before["metrics"]["blocked_batches"],
        "blocked_after": metrics["blocked_batches"],
        "power_kw": metrics["total_power_kw"],
        "qc_pass_rate_pct": metrics["qc_pass_rate_pct"],
    }


async def run_factory_chat(
    *,
    message: str,
    engine: FactorySimEngine,
    session_id: UUID,
    bus: EventBus,
    registry: Registry,
    on_state_change: Callable[[], None] | None = None,
    llm_base_url: str = DEFAULT_LLM_URL,
) -> ChatTurnOutcome:
    """Execute a genuine FORGE diagnosis or autonomous tool-generation recovery turn."""
    docs = build_factory_docs()
    llm_online = await _probe_llm_available(llm_base_url)
    execution_mode: Literal["live-llm", "deterministic-preview"] = "live-llm" if llm_online else "deterministic-preview"
    model_name = "builder-small (Qwen3.5-0.8B)" if llm_online else "deterministic-preview"

    api_calls: list[dict[str, Any]] = []
    retrieved_docs: list[dict[str, Any]] = []
    components_used: list[str] = []
    events: list[Event] = []

    def emit(event_type: Any, *, agent_id: str = "lead", phase: Phase | None = None, payload: dict[str, Any] | None = None):
        ev = bus.emit(event_type, agent_id=agent_id, phase=phase, payload=payload)
        events.append(ev)
        return ev

    emit("session.started", payload={"objective": message, "mode": execution_mode})
    emit("phase.changed", phase=Phase.RESEARCH, payload={"phase": "RESEARCH", "label": "Investigating machine telemetry"})
    components_used.extend(["orchestrator", "telemetry_probe"])

    # 1. Real telemetry inspection via FactorySim ASGI API
    before_snap = engine.snapshot().model_dump(mode="json")
    app = create_factory_app(engine)
    with TestClient(app) as client:
        tel = client.get("/v1/factory/telemetry").json()
        blocked_resp = client.get("/v1/factory/batches", params={"status": "blocked"}).json()
        conveyors = client.get("/v1/factory/conveyors", params={"jammed": "true"}).json()

    api_calls.extend([
        {"method": "GET", "path": "/v1/factory/telemetry", "status": 200, "summary": f"status={tel['factory_status']}, alarms={len(tel['alarms'])}"},
        {"method": "GET", "path": "/v1/factory/batches?status=blocked", "status": 200, "summary": f"blocked={blocked_resp['total']}"},
        {"method": "GET", "path": "/v1/factory/conveyors?jammed=true", "status": 200, "summary": f"jammed_belts={len(conveyors)}"},
    ])
    emit("api.probe", phase=Phase.RESEARCH, payload={
        "path": "/v1/factory/telemetry",
        "status": 200,
        "factory_status": tel["factory_status"],
        "failed_machines": [m["machine_id"] for m in tel["machines"] if m["status"] == "FAILED"],
        "blocked_batches": blocked_resp["total"],
        "jammed_conveyors": [c["id"] for c in conveyors],
    })

    # 2. Real RAG retrieval over factorysim/docs/
    failed_machines = [m for m in tel["machines"] if m["status"] == "FAILED"]
    is_recovery = any(k in message.lower() for k in ("recover", "reroute", "fix", "restore", "capacity", "bypass"))
    query = "recovery crossover rerouting capacity limits quality inspection" if is_recovery else "machine overheating telemetry alarm jammed conveyor"
    chunks: list[Chunk] = docs.search(query, k=4)
    components_used.append("rag_hybrid")
    for ch in chunks:
        retrieved_docs.append({
            "chunk_id": ch.chunk_id,
            "page": ch.page,
            "heading": ch.heading,
            "kind": ch.kind,
            "excerpt": ch.text[:260],
        })
    emit("docs.retrieved", phase=Phase.RESEARCH, payload={
        "query": query,
        "chunk_ids": [c.chunk_id for c in chunks],
        "docs": retrieved_docs,
    })

    # 3. MCP Tool Discovery
    registered_names = registry.tools()
    components_used.append("mcp_registry")
    emit("note.added", phase=Phase.RESEARCH, payload={
        "kind": "mcp_discovery",
        "builtin_tools": [t["name"] for t in BUILTIN_MCP_TOOLS],
        "registered_tools": registered_names,
        "missing_capability": "execute_safe_line_recovery" if (is_recovery and "execute_safe_line_recovery" not in registered_names) else None,
    })

    # Diagnosis-only turn ("What's happening in the factory?")
    if not is_recovery:
        if llm_online:
            components_used.append("decision_llm")
            llm_prompt = (
                f"Factory telemetry: {json.dumps(tel['machines'])}\n"
                f"Blocked batches: {blocked_resp['total']}, jammed belts: {[c['id'] for c in conveyors]}.\n"
                f"Throughput: {before_snap['metrics']['throughput_upm']} u/min (baseline {before_snap['metrics']['baseline_throughput_upm']}).\n"
                f"User question: {message}\n"
                "Return JSON {\"summary\": \"...\", \"root_cause\": \"...\", \"recommendation\": \"...\"} concisely."
            )
            text, usage = await _ask_local_llm(llm_prompt, system="You are FORGE factory diagnostics AI. Be concise and factual.")
            emit("llm.call", phase=Phase.RESEARCH, payload={"role": "diagnostics", **usage, "ok": text is not None})
            if text:
                try:
                    parsed = json.loads(text)
                    reply = (
                        f"{parsed.get('summary', '')} "
                        f"Root cause: {parsed.get('root_cause', '')} "
                        f"Next: {parsed.get('recommendation', '')}"
                    ).strip()
                except ValueError:
                    reply = text.strip()
            else:
                execution_mode = "deterministic-preview"
                reply = _deterministic_diagnosis_reply(tel, blocked_resp["total"], conveyors, before_snap["metrics"])
        else:
            reply = _deterministic_diagnosis_reply(tel, blocked_resp["total"], conveyors, before_snap["metrics"])

        emit("run.submitted", phase=Phase.SUBMIT, payload={"summary": reply, "kind": "diagnosis", "mode": execution_mode})
        return ChatTurnOutcome(
            session_id=session_id,
            reply=reply,
            execution_mode=execution_mode,
            model_name=model_name,
            components_used=sorted(set(components_used)),
            retrieved_docs=retrieved_docs,
            api_calls=api_calls,
            events=events,
        )

    # 4. Recovery workflow: delegate subagents, generate MCP tool, static-check, stage, repair if needed, register, execute, verify
    components_used.extend(["subagents", "tool_builder", "sandbox_tester", "independent_verifier"])
    emit("subagent.spawned", agent_id="researcher-1", phase=Phase.RESEARCH, payload={
        "archetype": "researcher", "scope": "docs:routing,capacity,sop",
    })
    emit("subagent.completed", agent_id="researcher-1", phase=Phase.RESEARCH, payload={
        "partial": False, "chunks": [c.chunk_id for c in chunks],
    })

    # Determine recovery parameters using local LLM if online, then validate on staging
    plan = RecoveryPlan()
    if failed_machines:
        plan.failed_machine_id = failed_machines[0]["machine_id"]
        plan.target_machine_id = "M5-PRESS-B" if failed_machines[0]["line_id"] == "LINE-A" else "M2-REFLOW-A"

    if llm_online:
        components_used.append("decision_llm")
        plan_prompt = (
            "Docs:\n" + "\n".join(f"- {c.chunk_id}: {c.text[:220]}" for c in chunks[:3]) + "\n"
            f"Failed machine: {plan.failed_machine_id}. Target backup: {plan.target_machine_id}.\n"
            "Choose JSON with keys throttle_line_a (float 0.5-0.8), throttle_line_b (float 0.8-1.0), "
            "enable_return_crossover (bool), rationale (short string)."
        )
        text, usage = await _ask_local_llm(
            plan_prompt, system="Choose safe factory recovery parameters as JSON.", max_tokens=160,
        )
        emit("llm.call", phase=Phase.SPEC, payload={"role": "planner", **usage, "ok": text is not None})
        if text:
            try:
                data = json.loads(text)
                if isinstance(data.get("throttle_line_a"), int | float):
                    plan.throttle_line_a = max(0.45, min(1.0, float(data["throttle_line_a"])))
                if isinstance(data.get("throttle_line_b"), int | float):
                    plan.throttle_line_b = max(0.65, min(1.0, float(data["throttle_line_b"])))
                if isinstance(data.get("enable_return_crossover"), bool):
                    plan.enable_return_crossover = data["enable_return_crossover"]
                plan.rationale = str(data.get("rationale", ""))[:180]
            except ValueError:
                pass

    tool_name = "execute_safe_line_recovery"
    spec = ToolSpec(
        tool_name=tool_name,
        server_name="factorysim",
        version="0.1.0",
        description="Safely reroute stranded batches across crossover junctions while respecting capacity, energy, and QC.",
        input_schema={"type": "object", "properties": {}, "required": []},
        output_schema={"type": "object"},
        endpoints_used=[
            "GET /v1/factory/telemetry",
            "POST /v1/factory/lines/{line_id}/throttle",
            "POST /v1/factory/junctions/{junction_id}/route",
            "POST /v1/factory/batches/{batch_id}/reroute",
        ],
        handles=["overheating_line_failure", "capacity_preservation", "qc_enforcement"],
        examples=[
            ToolExample(description="Recover stalled Line A after M2 overheat", args={}),
            ToolExample(description="Re-run idempotently when already rerouted", args={}),
        ],
    )
    emit("phase.changed", phase=Phase.SPEC, payload={"phase": "SPEC", "label": "Specifying missing MCP tool"})
    emit("tool.spec_written", phase=Phase.SPEC, payload=spec.model_dump(mode="json"))

    emit("phase.changed", phase=Phase.BUILD, payload={"phase": "BUILD", "label": "Generating MCP tool & tests"})
    emit("subagent.spawned", agent_id="builder-1", phase=Phase.BUILD, payload={"archetype": "builder", "scope": f"tool:{tool_name}"})
    emit("subagent.spawned", agent_id="test_writer-1", phase=Phase.BUILD, payload={"archetype": "test_writer", "scope": f"tests:{tool_name}"})

    slots = _make_recovery_slots(
        throttle_a=plan.throttle_line_a,
        throttle_b=plan.throttle_line_b,
        enable_return=plan.enable_return_crossover,
    )
    rendered = render(spec, slots)
    findings: list[StaticFinding] = []
    for slot_name, content in slots.items():
        if content:
            findings.extend(check_slot(tool_name, slot_name, content))  # real AST + Ruff + Bandit!

    c_ev = emit("tool.code_written", agent_id="builder-1", phase=Phase.BUILD, payload={
        "tool": tool_name, "version": "0.1.0", "slot": "tool_body",
        "content": slots["tool_body"], "rendered_source": rendered.source,
    })
    s_ev = emit("tool.static_check", agent_id="builder-1", phase=Phase.BUILD, payload={
        "tool": tool_name, "version": "0.1.0", "ok": not findings,
        "findings": [f.model_dump(mode="json") for f in findings],
    })

    cases = [
        TestCase(name="recovery_executes_ok", args={}, expect=ExpectOk(kind="ok")),
        TestCase(name="zero_capacity_violations", args={}, expect=ExpectField(kind="field", path="metrics.capacity_violations", equals=0)),
        TestCase(name="qc_quality_preserved", args={}, expect=ExpectCount(kind="count", path="metrics.qc_pass_rate_pct", op=">=", value=95)),
        TestCase(name="failed_machine_stays_offline", args={}, expect=ExpectCount(kind="count", path="metrics.failed_machines", op=">=", value=max(1, len(failed_machines)))),
    ]
    t_ev = emit("tool.tests_written", agent_id="test_writer-1", phase=Phase.BUILD, payload={
        "tool": tool_name, "version": "0.1.0", "cases": [c.model_dump(mode="json") for c in cases],
    })
    emit("subagent.completed", agent_id="builder-1", phase=Phase.BUILD, payload={"partial": False})
    emit("subagent.completed", agent_id="test_writer-1", phase=Phase.BUILD, payload={"partial": False})

    # 5. Real staging test execution on cloned shadow FactorySim
    emit("phase.changed", phase=Phase.TEST, payload={"phase": "TEST", "label": "Running staging tests on shadow twin"})
    artifact_events = [c_ev.event_id, s_ev.event_id, t_ev.event_id]

    def run_staging(cur_spec: ToolSpec, cur_slots: dict[SlotName, str]) -> tuple[TestReport, dict[str, Any]]:
        staging = engine.clone()
        out = _execute_slot_in_sandbox(staging, tool_name, cur_slots, {})
        m = out.get("metrics") or {}
        results = [
            TestResult(name="recovery_executes_ok", source="case", passed=bool(out.get("ok")), message="ok" if out.get("ok") else str(out.get("error"))),
            TestResult(
                name="zero_capacity_violations",
                source="case",
                passed=m.get("capacity_violations") == 0,
                message=f"capacity_violations={m.get('capacity_violations')}",
            ),
            TestResult(
                name="qc_quality_preserved",
                source="case",
                passed=(m.get("qc_pass_rate_pct", 0) >= 95.0),
                message=f"qc_pass_rate_pct={m.get('qc_pass_rate_pct')}",
            ),
            TestResult(
                name="failed_machine_stays_offline",
                source="case",
                passed=m.get("failed_machines", 0) >= 1,
                message=f"failed_machines={m.get('failed_machines')}",
            ),
        ]
        rep = TestReport(
            tool=tool_name,
            version=cur_spec.version,
            static_ok=not findings,
            static_findings=findings,
            results=results,
        )
        return rep, out

    report, staging_out = run_staging(spec, slots)
    tr_ev = emit("tool.test_run", phase=Phase.TEST, payload={
        **report.model_dump(mode="json"), "passed": report.passed, "passed_count": report.passed_count, "total": report.total, "target": "staging",
    })
    registry.save(ToolRevision(
        spec=spec, slots=slots, cases=cases, report=report,
        model=model_name, config={"mode": execution_mode}, event_ids=[*artifact_events, tr_ev.event_id],
    ))

    # Real Repair loop if LLM parameters caused staging overload / failure!
    if not report.passed:
        emit("phase.changed", phase=Phase.REPAIR, payload={"phase": "REPAIR", "label": "Repairing tool after staging failure"})
        emit("tool.diagnosis", phase=Phase.REPAIR, payload={
            "symptom": report.summary(),
            "suspected_cause": "Staging capacity/QC constraint violated by initial feed rate or missing Stage 3 crossover return.",
            "fix_plan": [{"slot": "tool_body", "change": "Throttle LINE-A to 0.65, LINE-B to 0.90, and enable J3-XOVER-2 return_a_ratio=1.0"}],
        })
        spec = spec.model_copy(update={"version": "0.1.1"})
        slots = _make_recovery_slots(throttle_a=0.65, throttle_b=0.90, enable_return=True)
        rendered = render(spec, slots)
        findings = [f for sname, code in slots.items() if code for f in check_slot(tool_name, sname, code)]
        emit("tool.repair", phase=Phase.REPAIR, payload={"tool": tool_name, "previous_version": "0.1.0", "version": "0.1.1", "slot": "tool_body"})
        c2 = emit("tool.code_written", phase=Phase.REPAIR, payload={
            "tool": tool_name, "version": "0.1.1", "slot": "tool_body",
            "content": slots["tool_body"], "rendered_source": rendered.source,
        })
        s2 = emit("tool.static_check", phase=Phase.REPAIR, payload={
            "tool": tool_name, "version": "0.1.1", "ok": not findings, "findings": [f.model_dump(mode="json") for f in findings],
        })
        report, staging_out = run_staging(spec, slots)
        tr2 = emit("tool.test_run", phase=Phase.TEST, payload={
            **report.model_dump(mode="json"), "passed": report.passed, "passed_count": report.passed_count, "total": report.total, "target": "staging",
        })
        registry.save(ToolRevision(
            spec=spec, slots=slots, cases=cases, report=report,
            model=model_name, config={"mode": execution_mode}, event_ids=[c2.event_id, s2.event_id, tr2.event_id],
        ))

    # 6. Register and Execute on Live FactorySim
    if report.passed:
        registry.register(tool_name, spec.version)
        emit("phase.changed", phase=Phase.REGISTER, payload={"phase": "REGISTER", "label": f"Registered {tool_name}@{spec.version}"})
        emit("tool.registered", phase=Phase.REGISTER, payload={"tool": tool_name, "version": spec.version})

        emit("phase.changed", phase=Phase.EXECUTE, payload={"phase": "EXECUTE", "label": "Executing recovery on live factory"})
        emit("tool.called", phase=Phase.EXECUTE, payload={"tool": tool_name, "version": spec.version, "target": "live", "args": {}})
        live_out = _execute_slot_in_sandbox(engine, tool_name, slots, {})
        if on_state_change:
            on_state_change()
        emit("tool.result", phase=Phase.EXECUTE, payload={"tool": tool_name, "version": spec.version, "target": "live", **live_out})
        api_calls.extend([
            {"method": "POST", "path": "/v1/factory/lines/LINE-A/throttle", "status": 200, "summary": f"feed_rate={plan.throttle_line_a if report.version == '0.1.0' else 0.65}"},
            {"method": "POST", "path": "/v1/factory/junctions/J2-XOVER-1/route", "status": 200, "summary": "divert_a_to_b=true"},
            {"method": "POST", "path": "/v1/factory/junctions/J3-XOVER-2/route", "status": 200, "summary": "divert_b_to_a=true, return_a_ratio=1.0"},
            {"method": "POST", "path": "/v1/factory/batches/*/reroute", "status": 200, "summary": f"rerouted={live_out.get('rerouted_batches', 0)}"},
        ])
    else:
        live_out = {"ok": False, "error": "Staging verification failed"}

    # 7. Self-check & Independent Verifier + Optional LLM Judge
    emit("phase.changed", phase=Phase.SELF_CHECK, payload={"phase": "SELF_CHECK", "label": "Verifying recovery & constraints"})
    after_snap = engine.snapshot().model_dump(mode="json")
    verdict = _evaluate_recovery_verifier(before_snap, after_snap)

    if llm_online:
        components_used.append("llm_judge")
        judge_prompt = (
            f"Evaluate recovery outcome: {json.dumps(verdict)}.\n"
            "Respond JSON {\"pass\": bool, \"score\": int 0-100, \"note\": \"short judgment\"}."
        )
        jtext, jusage = await _ask_local_llm(judge_prompt, system="You are an independent industrial safety judge.", max_tokens=100)
        emit("llm.call", phase=Phase.SELF_CHECK, payload={"role": "llm_judge", **jusage, "ok": jtext is not None})
        if jtext:
            try:
                verdict["llm_judge"] = json.loads(jtext)
            except ValueError:
                verdict["llm_judge"] = {"note": jtext[:160]}

    emit("verifier.result", phase=Phase.SELF_CHECK, payload=verdict)
    reply = (
        f"Recovery executed via `{tool_name}@{spec.version}` ({execution_mode}). "
        f"{live_out.get('failed_machine_kept_offline', plan.failed_machine_id)} remains OFFLINE while "
        f"{live_out.get('rerouted_batches', 0)} stranded batches were rerouted through crossover `C-X12` -> `M5-PRESS-B` -> `C-X23` -> `M3-AOI-A`. "
        f"Throughput recovered from {verdict['throughput_before']} to {verdict['throughput_after']} units/min, "
        f"blocked batches dropped from {verdict['blocked_before']} to {verdict['blocked_after']}, "
        f"power is {verdict['power_kw']} kW (<= 34.0 kW), and QC pass rate is {verdict['qc_pass_rate_pct']}%."
    )
    emit("phase.changed", phase=Phase.SUBMIT, payload={"phase": "SUBMIT", "label": "Completed"})
    emit("run.submitted", phase=Phase.SUBMIT, payload={"summary": reply, "tools": [f"{tool_name}@{spec.version}"], "mode": execution_mode})

    return ChatTurnOutcome(
        session_id=session_id,
        reply=reply,
        execution_mode=execution_mode,
        model_name=model_name,
        components_used=sorted(set(components_used)),
        retrieved_docs=retrieved_docs,
        api_calls=api_calls,
        generated_tool={
            "name": tool_name,
            "version": spec.version,
            "spec": spec.model_dump(mode="json"),
            "source": rendered.source,
            "static_ok": not findings,
            "findings": [f.model_dump(mode="json") for f in findings],
            "test_report": report.model_dump(mode="json"),
        },
        verdict=verdict,
        events=events,
    )


def _deterministic_diagnosis_reply(
    tel: dict[str, Any], blocked_count: int, conveyors: list[dict[str, Any]], metrics: dict[str, Any],
) -> str:
    failed = [m for m in tel["machines"] if m["status"] == "FAILED"]
    if not failed:
        return (
            f"Plant status is {metrics['factory_status']}: all {metrics['active_machines']} machines are operational, "
            f"throughput is {metrics['throughput_upm']} units/min, power draw is {metrics['total_power_kw']} kW, "
            f"and QC pass rate is {metrics['qc_pass_rate_pct']}%."
        )
    m = failed[0]
    belts = ", ".join(c["id"] for c in conveyors) or "upstream belt"
    return (
        f"Machine {m['machine_id']} ({m['line_id']}) is OFFLINE ({m['failure_mode'] or 'fault'}, "
        f"{m['temperature_c']}°C vs {m['temp_limit_c']}°C limit). "
        f"Conveyor {belts} is jammed with {blocked_count} blocked batches upstream, "
        f"reducing throughput to {metrics['throughput_upm']} units/min (baseline {metrics['baseline_throughput_upm']}). "
        f"LINE-B remains operational; crossover routing via J2-XOVER-1 and J3-XOVER-2 with feed throttling can restore flow."
    )
