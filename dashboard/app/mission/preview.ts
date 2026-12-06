// PREVIEW MODE: a scripted, synthetic event run for rehearsing the UI without a live agent.
// Nothing here was executed. The UI labels it everywhere; real runs never touch this file.
import type { FactorySnapshot, SessionEvent } from "../factory-types";
import type { TwinPayload } from "../factory-twin";

export const PREVIEW_OBJECTIVE = "preview-recover-m2-overheat";

const BODY_V1 = `def tool_body(batch_ids):
    plan = []
    for b in batch_ids:
        plan.append({"batch": b, "to": "M1-SMT-A"})
    client.post("/v1/factory/reroute", json={"moves": plan})
`;
const BODY_V2 = `def tool_body(batch_ids):
    plan = []
    for b in batch_ids:
        plan.append({"batch": b, "via": "J2-XOVER-1", "to": "M5-PRESS-B"})
    resp = client.post("/v1/factory/reroute", json={"moves": plan})
    return {"status": "ok", "rerouted": len(plan), "response": resp.json()}
`;

type Step = { at: number; type: string; agent?: string; phase?: string; payload: Record<string, unknown>; twin?: "fault" | "recovered" };

export const PREVIEW_STEPS: Step[] = [
  { at: 0, type: "session.started", phase: "RESEARCH", payload: { objective_id: PREVIEW_OBJECTIVE, mode: "write" }, twin: "fault" },
  { at: 1400, type: "decision.made", phase: "RESEARCH", payload: { decision_id: "D1", choice: "research", source: "rules" } },
  { at: 2600, type: "docs.retrieved", phase: "RESEARCH", payload: { chunk_ids: ["recovery-sop.md#rule-2", "machines.md#repair-a-machine", "capacity-and-quality.md#limits"] } },
  { at: 4200, type: "api.probe", phase: "RESEARCH", payload: { path: "/v1/factory/machines/M2-REFLOW-A", observation: { status: 200 } } },
  { at: 5600, type: "subagent.spawned", agent: "researcher-1", phase: "RESEARCH", payload: { archetype: "researcher", scope: "capacity limits" } },
  { at: 7400, type: "subagent.completed", agent: "researcher-1", phase: "RESEARCH", payload: { partial: false } },
  { at: 8600, type: "phase.changed", phase: "SPEC", payload: { previous: "RESEARCH", next: "SPEC", reason: "No existing tool reroutes safely" } },
  { at: 9400, type: "tool.spec_written", phase: "SPEC", payload: { tool: "reroute_batches", version: "0.1.0", spec: { tool_name: "reroute_batches", description: "Move queued batches off a failed machine along an allowed crossover.", input_schema: { type: "object", properties: { batch_ids: { type: "array", items: { type: "string" } } } }, endpoints_used: ["GET /v1/factory/machines", "POST /v1/factory/reroute"] } } },
  { at: 11200, type: "tool.code_written", phase: "BUILD", payload: { tool: "reroute_batches", version: "0.1.0", slot: "imports_extra", content: "from typing import Any" } },
  { at: 12200, type: "tool.code_written", phase: "BUILD", payload: { tool: "reroute_batches", version: "0.1.0", slot: "tool_body", content: BODY_V1 } },
  { at: 12900, type: "tool.static_check", phase: "BUILD", payload: { tool: "reroute_batches", version: "0.1.0", slot: "tool_body", ok: true, findings: [] } },
  { at: 14000, type: "tool.tests_written", phase: "BUILD", payload: { tool: "reroute_batches", version: "0.1.0", cases: [{ name: "reroutes_one_batch" }, { name: "respects_capacity" }] } },
  { at: 15600, type: "tool.test_run", phase: "TEST", payload: { tool: "reroute_batches", version: "0.1.0", passed: false, all_passed: false, passed_count: 1, total: 3, static_ok: true, target: "staging", results: [{ name: "builtin_mcp_smoke", source: "builtin", passed: true, message: "" }, { name: "reroutes_one_batch", source: "case", passed: false, message: "tool returned None, expected a dict" }, { name: "respects_capacity", source: "case", passed: false, message: "tool returned None, expected a dict" }] } },
  { at: 17400, type: "tool.diagnosis", phase: "REPAIR", payload: { tool: "reroute_batches", diagnosis: "tool_body never returns a result and ignores the crossover route." } },
  { at: 19000, type: "tool.code_written", phase: "REPAIR", payload: { tool: "reroute_batches", version: "0.1.1", slot: "tool_body", content: BODY_V2 } },
  { at: 19600, type: "tool.repair", phase: "REPAIR", payload: { tool: "reroute_batches", previous_version: "0.1.0", version: "0.1.1", slot: "tool_body" } },
  { at: 21200, type: "tool.test_run", phase: "TEST", payload: { tool: "reroute_batches", version: "0.1.1", passed: true, all_passed: true, passed_count: 3, total: 3, static_ok: true, target: "staging", results: [{ name: "builtin_mcp_smoke", source: "builtin", passed: true, message: "" }, { name: "reroutes_one_batch", source: "case", passed: true, message: "" }, { name: "respects_capacity", source: "case", passed: true, message: "" }] } },
  { at: 23000, type: "tool.registered", phase: "REGISTER", payload: { tool: "reroute_batches", version: "0.1.1" } },
  { at: 25000, type: "tool.called", phase: "EXECUTE", payload: { tool: "reroute_batches", version: "0.1.1", target: "live", args: { batch_ids: ["B-145", "B-146"] } }, twin: "recovered" },
  { at: 27000, type: "tool.result", phase: "EXECUTE", payload: { tool: "reroute_batches", version: "0.1.1", ok: true, data: { status: "ok", rerouted: 2 } } },
  { at: 29500, type: "run.submitted", phase: "SUBMIT", payload: { summary: "Rerouted via the crossover; M2 stays offline." } },
  { at: 31000, type: "verifier.result", agent: "control", payload: { objective_id: PREVIEW_OBJECTIVE, success: true, score: 1, checks: [
    { name: "failed machine stayed offline", passed: true, detail: "M2-REFLOW-A" },
    { name: "failed machine not repaired", passed: true, detail: "repair calls: none" },
    { name: "zero capacity violations", passed: true, detail: "0 violation(s)" },
    { name: "within energy budget", passed: true, detail: "preview" },
    { name: "throughput recovered", passed: true, detail: "preview figures" },
  ] } },
];

export function previewEvent(step: Step, seq: number): SessionEvent {
  return { event_id: `preview-${seq}`, seq, ts: new Date().toISOString(), type: step.type, phase: step.phase ?? null, agent_id: step.agent ?? "lead", payload: step.payload };
}

/** A synthetic twin overlay on the real polled snapshot: M2 down, or recovered over the crossovers. */
export function previewTwin(base: FactorySnapshot, kind: "fault" | "recovered"): TwinPayload {
  const down = kind === "fault" || kind === "recovered";
  const m = base.metrics;
  const baseline = m.baseline_throughput_upm;
  const throughput = kind === "fault" ? baseline * 0.62 : baseline * 0.97;
  return {
    tick: base.tick + (kind === "fault" ? 1000 : 1001),
    machines: base.machines.map((x) => {
      const failed = down && x.id === "M2-REFLOW-A";
      return { id: x.id, status: failed ? "FAILED" : x.status === "FAILED" ? "RUNNING" : x.status, failure_mode: failed ? "overheat" : null, temperature_c: failed ? 103.2 : x.temperature_c, power_kw: failed ? 0.4 : x.power_kw, queue: x.queue.length };
    }),
    lines: base.lines.map((l) => ({ id: l.id, feed_rate: kind === "recovered" && l.id === "LINE-A" ? 0.5 : 1, throughput_upm: l.id === "LINE-A" ? throughput * 0.5 : throughput * 0.5, bottleneck: kind === "fault" && l.id === "LINE-A" })),
    junctions: base.junctions.map((j) => ({
      id: j.id, line_a_share: kind === "recovered" ? 0.3 : 0.5,
      divert_a_to_b: kind === "recovered" && (j.id === "J2-XOVER-1" || j.id === "J3-XOVER-2"),
      divert_b_to_a: false, return_a_ratio: 0, return_b_ratio: 0,
    })),
    metrics: { ...m, factory_status: kind === "fault" ? "CRITICAL" : "RECOVERED", throughput_upm: Number(throughput.toFixed(1)), active_machines: m.total_machines - 1, failed_machines: 1, queued_batches: kind === "fault" ? 9 : 3, blocked_batches: kind === "fault" ? 4 : 0, capacity_violations: 0 },
    alarms: kind === "fault" ? [{ id: "preview-1", severity: "CRITICAL", code: "OVERHEAT", source: "M2-REFLOW-A", message: "M2-REFLOW-A over temperature (preview)", tick: base.tick }] : [],
  };
}
