import assert from "node:assert/strict";
import { test } from "node:test";
import { changedSlots, deriveBeat, deriveForge, deriveIntel, hopsFor, lineDiff } from "../app/mission/model.ts";
import type { SessionEvent } from "../app/factory-types.ts";

let n = 0;
const ev = (type: string, payload: Record<string, unknown> = {}, extra: Partial<SessionEvent> = {}): SessionEvent => ({
  event_id: String(++n), seq: n, ts: "", type, phase: null, agent_id: "lead", payload, ...extra,
});

const run = [
  ev("session.started", { objective_id: "x" }),
  ev("docs.retrieved", { chunk_ids: ["a.md#x", "b.md#y"] }),
  ev("api.probe", { path: "/v1/factory/machines", observation: { status: 200 } }),
  ev("subagent.spawned", { archetype: "builder", scope: "tool_body" }, { agent_id: "builder-1" }),
  ev("tool.spec_written", { tool: "reroute", version: "0.1.0", spec: { description: "d" } }),
  ev("tool.code_written", { tool: "reroute", version: "0.1.0", slot: "tool_body", content: "a\nb\nc" }),
  ev("tool.static_check", { tool: "reroute", version: "0.1.0", slot: "tool_body", ok: true, findings: [] }),
  ev("tool.tests_written", { tool: "reroute", version: "0.1.0", cases: [{ name: "t1" }] }),
  ev("tool.test_run", { tool: "reroute", version: "0.1.0", passed: false, passed_count: 1, total: 2, results: [{ name: "t1", source: "case", passed: false, message: "bad" }] }),
  ev("tool.code_written", { tool: "reroute", version: "0.1.1", slot: "tool_body", content: "a\nB\nc" }),
  ev("tool.repair", { tool: "reroute", previous_version: "0.1.0", version: "0.1.1", slot: "tool_body" }),
  ev("tool.test_run", { tool: "reroute", version: "0.1.1", passed: true, passed_count: 2, total: 2, results: [] }),
  ev("tool.registered", { tool: "reroute", version: "0.1.1" }),
  ev("tool.called", { tool: "reroute", version: "0.1.1", target: "live", args: {} }),
  ev("tool.result", { tool: "reroute", ok: true, data: { rerouted: 2 } }),
  ev("verifier.result", { success: true, score: 1, checks: [{ name: "c", passed: true, detail: "" }] }),
];

test("deriveIntel summarises what actually happened", () => {
  const i = deriveIntel(run);
  assert.deepEqual(i.docs, ["b.md#y", "a.md#x"]);
  assert.equal(i.agents[0].state, "working");
  assert.equal(i.tools[0].name, "reroute");
  assert.equal(i.tools[0].ok, true);
  assert.equal(i.verdict?.success, true);
  assert.equal(i.counts.sandbox, 2);
});

test("deriveForge walks spec, code, failed test, repair, pass, register, execute", () => {
  const [t] = deriveForge(run);
  assert.equal(t.runs.length, 2);
  assert.equal(t.runs[0].passed, false);
  assert.deepEqual(t.repairs, [{ from: "0.1.0", to: "0.1.1", slot: "tool_body" }]);
  assert.equal(t.registered, "0.1.1");
  assert.equal(t.stage, "execute");
  assert.ok(t.reached.includes("repair"));
  assert.deepEqual(changedSlots(t, "0.1.0", "0.1.1"), ["tool_body"]);
});

test("a failed run leaves the forge in repair, not register", () => {
  const [t] = deriveForge(run.slice(0, 9));
  assert.equal(t.stage, "repair");
  assert.equal(t.registered, null);
});

test("lineDiff marks changed lines", () => {
  assert.deepEqual(lineDiff("a\nb", "a\nc").map((d) => d.kind), ["same", "del", "add"]);
});

test("hopsFor only lights real events", () => {
  assert.equal(hopsFor(ev("llm.call")).length, 0);
  assert.equal(hopsFor(ev("subagent.spawned", {}, { agent_id: "x" }))[0].to, "agent:x");
});

test("deriveBeat follows the run", () => {
  const base = { failedMachines: 1, sessionStarted: false, sessionRunning: false, events: [] as SessionEvent[] };
  assert.equal(deriveBeat({ ...base, failedMachines: 0 }), "nominal");
  assert.equal(deriveBeat(base), "incident");
  assert.equal(deriveBeat({ ...base, sessionStarted: true, sessionRunning: true, events: run.slice(0, 3) }), "investigating");
  assert.equal(deriveBeat({ ...base, sessionStarted: true, sessionRunning: true, events: run.slice(0, 6) }), "forging");
  assert.equal(deriveBeat({ ...base, sessionStarted: true, sessionRunning: true, events: run.slice(0, 14) }), "recovering");
  assert.equal(deriveBeat({ ...base, sessionStarted: true, sessionRunning: false, events: run }), "resolved");
});
