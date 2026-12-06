import { str } from "../lib/api";
import type { SessionEvent } from "../factory-types";

/** One plain-language line per event, for the activity feed and node details. */
export function describeEvent(ev: SessionEvent): { title: string; detail: string } {
  const p = ev.payload || {};
  switch (ev.type) {
    case "session.started": return { title: "Session started", detail: str(p.objective_id) };
    case "phase.changed": return { title: `Phase: ${str(p.next, ev.phase ?? "")}`, detail: str(p.reason) };
    case "api.probe": return { title: "Read the plant API (GET)", detail: `${str(p.path)} → ${str((p.observation as Record<string, unknown> | undefined)?.status)}` };
    case "docs.retrieved": {
      const ids = Array.isArray(p.chunk_ids) ? (p.chunk_ids as string[]) : [];
      return { title: `Retrieved ${ids.length} doc chunk${ids.length === 1 ? "" : "s"}`, detail: ids.join(", ") };
    }
    case "decision.made": return { title: `Decision ${str(p.decision_id)}: ${str(p.choice)}`, detail: `source: ${str(p.source)}` };
    case "subagent.spawned": return { title: `Subagent spawned: ${ev.agent_id}`, detail: `${str(p.archetype)} · ${str(p.scope)}` };
    case "subagent.completed": return { title: `Subagent finished: ${ev.agent_id}`, detail: p.partial ? "partial" : "completed" };
    case "tool.spec_written": return { title: "Tool specification written", detail: str(p.tool) };
    case "tool.code_written": return { title: `Code written: ${str(p.slot)}`, detail: `${str(p.tool)}@${str(p.version)}` };
    case "tool.static_check": return { title: "Static check", detail: p.ok ? "passed" : `${Array.isArray(p.findings) ? p.findings.length : 0} finding(s)` };
    case "tool.tests_written": return { title: "Tests written", detail: `${Array.isArray(p.cases) ? p.cases.length : 0} cases` };
    case "tool.test_run": return { title: "Sandbox tests on staging", detail: `${str(p.passed_count, "0")}/${str(p.total, "0")} passed · v${str(p.version)}` };
    case "tool.diagnosis": return { title: "Failure diagnosed", detail: str(p.diagnosis ?? p.summary) };
    case "tool.repair": return { title: "Repair", detail: `${str(p.previous_version)} → ${str(p.version)} (${str(p.slot)})` };
    case "tool.registered": return { title: "Tool registered", detail: `${str(p.tool)}@${str(p.version)}` };
    case "tool.called": return { title: "Executing on the live plant", detail: `${str(p.tool)}@${str(p.version)}` };
    case "tool.result": return { title: "Tool result", detail: p.ok ? "ok" : `error ${str((p.error as Record<string, unknown> | undefined)?.code)}` };
    case "run.submitted": return { title: "Run submitted", detail: "" };
    case "run.gave_up": return { title: "Run gave up", detail: str(p.reason) };
    case "verifier.result": return { title: "Hidden verifier", detail: p.success ? "PASS" : "FAIL" };
    default: return { title: ev.type, detail: ev.phase ?? "" };
  }
}

/** Events worth showing a human; internal model calls and action bookkeeping stay out of the feed. */
export const FEED_HIDDEN = new Set(["llm.call", "action.proposed", "action.rejected", "note.added", "env.twin", "budget.warning"]);
