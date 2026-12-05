import assert from "node:assert/strict";
import { test } from "node:test";
import { appendEvent, summarizeEvents } from "../app/events.ts";
import type { RunEvent } from "../app/events.ts";

const event = (seq: number, type: string, payload: RunEvent["payload"] = {}, agent_id = "lead"): RunEvent =>
  ({ seq, type, phase: "RESEARCH", agent_id, payload });

test("event reducer deduplicates resumed events and gates the verdict", () => {
  const first = event(1, "session.started");
  let events = appendEvent([], first);
  assert.equal(appendEvent(events, first), events);
  events = appendEvent(events, event(2, "verifier.result", { success: true }));
  assert.equal(summarizeEvents(events).verdict, null);
  events = appendEvent(events, event(3, "run.submitted"));
  events = appendEvent(events, event(4, "verifier.result", { success: true }));
  assert.equal(summarizeEvents(events).verdict?.success, true);
});

test("the same events project agents, documents, and tool activity", () => {
  const summary = summarizeEvents([
    event(1, "subagent.spawned", {}, "researcher-1"),
    event(2, "docs.retrieved", { chunk_ids: ["orders.md#list"] }, "researcher-1"),
    event(3, "subagent.completed", { partial: true }, "researcher-1"),
    event(4, "tool.test_run", { version: "0.1.0", passed: true }),
  ]);
  assert.deepEqual(summary.agents, [["researcher-1", "Partial"]]);
  assert.deepEqual(summary.documents, ["orders.md#list"]);
  assert.equal(summary.tools[0].type, "tool.test_run");
});
