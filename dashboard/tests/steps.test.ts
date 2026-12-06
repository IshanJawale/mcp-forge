import assert from "node:assert/strict";
import { test } from "node:test";
import { currentPhase, deriveSteps, runCounts } from "../app/mission/steps.ts";
import type { SessionEvent } from "../app/factory-types.ts";

let seq = 0;
const ev = (type: string, payload: Record<string, unknown> = {}, agent_id = "lead", phase: string | null = "BUILD"): SessionEvent =>
  ({ event_id: `e${++seq}`, seq, ts: new Date(Date.UTC(2026, 11, 6, 10, 0, seq)).toISOString(), type, phase, agent_id, payload });

test("research steps read as one line each, with the subagent named", () => {
  seq = 0;
  const steps = deriveSteps([
    ev("session.started", { objective_id: "factorysim-recover-m2-overheat", budget: { steps: 120 } }, "lead", "RESEARCH"),
    ev("subagent.spawned", { archetype: "researcher", scope: "question:auth", brief: "How do requests authenticate?" }, "researcher-1"),
    ev("docs.retrieved", { chunk_ids: ["authentication.md#authentication", "doc:machines.md#repair-a-machine"] }, "researcher-1"),
    ev("subagent.completed", { note: { text: "Send X-API-Key on every request.", sources: ["doc:authentication.md#authentication"] } }, "researcher-1"),
    ev("subagent.completed", { partial: true, reason: "Invalid note: EOF" }, "researcher-2"),
    ev("llm.call", { text: "{}" }),
    ev("phase.changed", { next: "SPEC", reason: "Guided research done" }),
  ]);
  assert.deepEqual(steps.map((s) => s.kind), ["start", "subagent", "docs", "finding", "finding", "phase"]);
  assert.match(steps[1].title, /Launched subagent researcher-1 \(researcher\): How do requests authenticate\?/);
  assert.equal(steps[2].title, "Scanned 2 doc chunks: authentication.md#authentication, machines.md#repair-a-machine");
  assert.equal(steps[3].title, "researcher-1 found: Send X-API-Key on every request.");
  assert.equal(steps[4].tone, "warn");
  assert.equal(steps[1].agent, "researcher-1");
});

test("the MCP tool says what it is for, static checks fold into the code line, rewrites collapse", () => {
  seq = 0;
  const steps = deriveSteps([
    ev("tool.spec_written", { tool: "recover_line", version: "0.1.0", spec: { description: "Reroute LINE-A batches around a failed machine",
      input_schema: { properties: { machine_id: {}, throttle: {} } }, endpoints_used: ["POST /lines/{id}/batches/reroute"] } }),
    ev("tool.code_written", { tool: "recover_line", version: "0.1.0", slot: "tool_body", content: "x = 1" }),
    ev("tool.static_check", { tool: "recover_line", slot: "tool_body", version: "0.1.0", ok: false, findings: [{ rule: "undefined_name", message: "Undefined name `actions`" }] }),
    ev("tool.code_written", { tool: "recover_line", version: "0.1.0", slot: "tool_body", content: "x = 2" }),
    ev("tool.static_check", { tool: "recover_line", slot: "tool_body", version: "0.1.0", ok: true, findings: [] }),
    ev("tool.static_check", { tool: "recover_line", slot: "helpers", draft: true, ok: false, findings: [] }),
  ]);
  assert.equal(steps.length, 2);
  assert.equal(steps[0].title, "Designed MCP tool recover_line(machine_id, throttle): Reroute LINE-A batches around a failed machine");
  assert.equal(steps[1].count, 2);
  assert.equal(steps[1].title, "Wrote tool_body for recover_line v0.1.0 · static check passed");
  assert.equal(steps[1].detail, "x = 2");
});

test("a failing test run says which test failed and why; repeated rejections collapse", () => {
  seq = 0;
  const steps = deriveSteps([
    ev("tool.test_run", { version: "0.1.0", static_ok: true, passed_count: 5, total: 7, results: [
      { name: "builtin_mcp_smoke", passed: true, message: "" },
      { name: "non_failed_machine_error", passed: false, message: "expected error, got result {'plan': []}" }] }),
    ev("action.rejected", { reason: "This action has already been tried twice." }),
    ev("action.rejected", { reason: "This action has already been tried twice." }),
    ev("tool.repair", { tool: "recover_line", previous_version: "0.1.0", version: "0.1.1", slot: "tool_body" }),
    ev("run.gave_up", { reason: "Generated token budget exhausted" }),
  ]);
  assert.equal(steps[0].tone, "bad");
  assert.equal(steps[0].title, "Sandbox tests on staging: 5/7 passed (v0.1.0) · non_failed_machine_error: expected error, got result {'plan': []}");
  assert.match(steps[0].detail, /✗ non_failed_machine_error/);
  assert.equal(steps[1].count, 2);
  assert.equal(steps[2].title, "Repairing recover_line: v0.1.0 → v0.1.1 (tool_body)");
  assert.equal(steps[3].title, "Gave up: Generated token budget exhausted");
});

test("phase and counters", () => {
  seq = 0;
  const events = [
    ev("docs.retrieved", { chunk_ids: ["a", "b", "c"] }), ev("subagent.spawned", {}, "researcher-1"),
    ev("phase.changed", { next: "BUILD" }), ev("tool.spec_written", { tool: "t1", spec: {} }), ev("tool.test_run", { results: [] }),
    ev("tool.repair", {}), ev("phase.changed", { next: "REPAIR" }),
  ];
  assert.equal(currentPhase(events), "REPAIR");
  assert.deepEqual(runCounts(events), { docs: 3, subagents: 1, tests: 1, repairs: 1, tools: ["t1"] });
});
