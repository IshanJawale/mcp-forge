import type { SessionEvent } from "../factory-types";

/** One line in the agent's step stream. Pure data, derived only from the session's events. */
export type StepTone = "info" | "ok" | "warn" | "bad" | "muted" | "phase";
export type StepKind =
  | "start" | "phase" | "probe" | "docs" | "subagent" | "finding" | "note" | "decision" | "spec" | "code" | "tests"
  | "test-run" | "diagnosis" | "repair" | "register" | "execute" | "result" | "rejected" | "budget" | "submit" | "gave-up"
  | "verifier";
export type Step = {
  key: string;
  seq: number;
  ts: string;
  phase: string | null;
  agent: string;
  kind: StepKind;
  tone: StepTone;
  title: string; // the one line
  detail: string; // shown when the line is opened
  count: number; // identical consecutive steps collapse into one line with a counter
};

export const PHASES = ["RESEARCH", "SPEC", "BUILD", "TEST", "REPAIR", "REGISTER", "EXECUTE", "SUBMIT"] as const;

const s = (v: unknown, fallback = ""): string =>
  v === undefined || v === null ? fallback : typeof v === "string" ? v : typeof v === "number" || typeof v === "boolean" ? String(v) : JSON.stringify(v);
const clip = (v: string, n: number) => (v.length > n ? `${v.slice(0, n - 1)}…` : v);
const rec = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const docName = (id: string) => id.replace(/^doc:/, "");

type Draft = Omit<Step, "key" | "seq" | "ts" | "phase" | "agent" | "count"> & { group?: string };

function draft(ev: SessionEvent): Draft | null {
  const p = rec(ev.payload);
  switch (ev.type) {
    case "session.started": {
      const b = rec(p.budget);
      return { kind: "start", tone: "info", title: `Started ${s(p.objective_id)}`,
        detail: `mode ${s(p.mode, "?")} · budget ${s(b.steps, "?")} steps, ${s(b.generated_tokens, "?")} tokens, ${s(b.probes, "?")} API probes` };
    }
    case "phase.changed":
      return { kind: "phase", tone: "phase", title: `${s(p.next)}`, detail: s(p.reason) };
    case "api.probe": {
      const o = rec(p.observation);
      const n = o.items_on_page !== undefined ? ` · ${s(o.items_on_page)} items` : "";
      return { kind: "probe", tone: "info", title: `Probed the plant API: GET ${s(p.path)} → ${s(o.status, "?")}${n}`,
        detail: JSON.stringify(o).slice(0, 600) };
    }
    case "docs.retrieved": {
      const ids = list(p.chunk_ids).map((x) => docName(s(x)));
      return { kind: "docs", tone: "info", title: `Scanned ${ids.length} doc chunk${ids.length === 1 ? "" : "s"}: ${ids.join(", ")}`,
        detail: [p.query ? `query: ${s(p.query)}` : "", ...ids].filter(Boolean).join("\n") };
    }
    case "subagent.spawned":
      return { kind: "subagent", tone: "info", title: `Launched subagent ${ev.agent_id} (${s(p.archetype)}): ${s(p.brief || p.scope)}`,
        detail: [`scope: ${s(p.scope)}`, p.reason ? `why: ${s(p.reason)}` : "", `budget: ${JSON.stringify(p.budget ?? {})}`].filter(Boolean).join("\n") };
    case "subagent.completed": {
      const note = rec(p.note);
      const text = s(note.text);
      if (text && text !== "none")
        return { kind: "finding", tone: "ok", title: `${ev.agent_id} found: ${text}`,
          detail: [text, ...list(note.sources).map((x) => `source: ${docName(s(x))}`)].join("\n") };
      return { kind: "finding", tone: p.partial ? "warn" : "muted",
        title: `${ev.agent_id} returned no answer${p.reason ? `: ${s(p.reason)}` : ""}`, detail: s(p.reason) };
    }
    case "note.added": {
      if (ev.agent_id !== "lead") return null; // a subagent's note is shown with its result
      const text = s(p.text);
      if (!text || text === "none") return null;
      return { kind: "note", tone: "info", title: `Noted: ${text}`, detail: list(p.sources).map((x) => docName(s(x))).join("\n") };
    }
    case "decision.made": {
      const choice = s(p.choice);
      if (!choice || choice === "continue") return null; // routine "keep going" decisions are noise
      return { kind: "decision", tone: "muted", title: `Decision ${s(p.decision_id || p.decision)} → ${choice}`,
        detail: `source: ${s(p.source, "rules")}${p.reason ? `\n${s(p.reason)}` : ""}`, group: `decision:${choice}` };
    }
    case "tool.spec_written": {
      const spec = rec(p.spec);
      const params = Object.keys(rec(rec(spec.input_schema).properties));
      return { kind: "spec", tone: "info",
        title: `Designed MCP tool ${s(p.tool)}(${params.join(", ")}): ${s(spec.description)}`,
        detail: [`version ${s(p.version)}`, `endpoints: ${list(spec.endpoints_used).map((x) => s(x)).join(", ") || "?"}`, s(spec.description)].join("\n") };
    }
    case "tool.code_written":
      return { kind: "code", tone: "info", title: `Wrote ${s(p.slot)} for ${s(p.tool)} v${s(p.version)}`, detail: s(p.content),
        group: `code:${s(p.tool)}:${s(p.slot)}` };
    case "tool.tests_written": {
      const cases = list(p.cases).map((c) => s(rec(c).name));
      return { kind: "tests", tone: "info", title: `Wrote ${cases.length} staging test${cases.length === 1 ? "" : "s"}: ${cases.join(", ")}`,
        detail: list(p.cases).map((c) => JSON.stringify(c)).join("\n") };
    }
    case "tool.test_run": {
      const results = list(p.results).map(rec);
      const failed = results.filter((r) => !r.passed);
      const findings = list(p.static_findings).map(rec);
      if (p.static_ok === false)
        return { kind: "test-run", tone: "bad", title: `Static check failed before testing: ${findings.map((f) => s(f.message)).join("; ")}`,
          detail: findings.map((f) => `${s(f.rule)}: ${s(f.message)}`).join("\n") };
      const head = `Sandbox tests on staging: ${s(p.passed_count, "0")}/${s(p.total, "0")} passed (v${s(p.version)})`;
      return { kind: "test-run", tone: failed.length ? "bad" : "ok",
        title: failed.length ? `${head} · ${s(failed[0].name)}: ${s(failed[0].message)}` : head,
        detail: results.map((r) => `${r.passed ? "✓" : "✗"} ${s(r.name)}${r.message ? `: ${s(r.message)}` : ""}`).join("\n") };
    }
    case "tool.diagnosis":
      return { kind: "diagnosis", tone: "warn", title: `Diagnosed: ${s(p.diagnosis ?? p.summary)}`, detail: JSON.stringify(p, null, 1) };
    case "tool.repair":
      return { kind: "repair", tone: "warn", title: `Repairing ${s(p.tool)}: v${s(p.previous_version)} → v${s(p.version)} (${s(p.slot)})`, detail: "" };
    case "tool.registered":
      return { kind: "register", tone: "ok", title: `Registered ${s(p.tool)} v${s(p.version)} in the MCP registry`, detail: "" };
    case "tool.called":
      return { kind: "execute", tone: "info", title: `Called ${s(p.tool)} on the live plant${p.args ? ` with ${clip(JSON.stringify(p.args), 120)}` : ""}`,
        detail: JSON.stringify(p.args ?? {}, null, 1) };
    case "tool.result": {
      const err = rec(p.error);
      return p.ok
        ? { kind: "result", tone: "ok", title: `Live call succeeded: ${clip(JSON.stringify(p.data ?? {}), 160)}`, detail: JSON.stringify(p.data ?? {}, null, 1) }
        : { kind: "result", tone: "bad", title: `Live call failed: ${s(err.code)} ${s(err.message)}`, detail: JSON.stringify(err, null, 1) };
    }
    case "action.rejected":
      return { kind: "rejected", tone: "warn", title: `Action rejected: ${s(p.reason)}`, detail: s(p.reason), group: `rejected:${s(p.reason).slice(0, 60)}` };
    case "budget.warning":
      return { kind: "budget", tone: "warn", title: `Budget warning: ${s(p.message ?? p.reason ?? JSON.stringify(p))}`, detail: "" };
    case "run.submitted":
      return { kind: "submit", tone: "ok", title: `Submitted${p.answer !== undefined ? `: ${clip(s(p.answer), 160)}` : ""}`, detail: s(p.answer) };
    case "run.gave_up":
      return { kind: "gave-up", tone: "bad", title: `Gave up: ${s(p.reason)}`, detail: s(p.status) };
    case "verifier.result":
      return { kind: "verifier", tone: p.success ? "ok" : "bad", title: `Hidden verifier: ${p.success ? "PASS" : "FAIL"}`, detail: JSON.stringify(p, null, 1) };
    default:
      return null; // llm.call, action.proposed, env.twin, tool.static_check (folded into the code line) …
  }
}

/** Turn a session's events into the step stream: one line per meaningful step, static checks folded into the
 *  code line they check, and runs of identical steps (the same slot rewritten, the same rejection) collapsed. */
export function deriveSteps(events: SessionEvent[]): Step[] {
  const out: (Step & { group?: string })[] = [];
  for (const ev of [...events].sort((a, b) => a.seq - b.seq)) {
    if (ev.type === "tool.static_check") {
      const p = rec(ev.payload);
      if (p.draft) continue; // a builder subagent's private draft check
      const target = [...out].reverse().find((x) => x.kind === "code" && x.group === `code:${s(p.tool)}:${s(p.slot)}`);
      if (target) {
        const findings = list(p.findings).map(rec);
        target.tone = p.ok ? "info" : "bad";
        target.title = target.title.replace(/ · static check.*$/, "") + (p.ok ? " · static check passed" : ` · static check failed: ${findings.map((f) => s(f.message)).join("; ")}`);
      }
      continue;
    }
    const d = draft(ev);
    if (!d) continue;
    const last = out[out.length - 1];
    if (d.group && last && last.group === d.group) {
      last.count += 1;
      last.seq = ev.seq;
      last.detail = d.kind === "note" ? `${last.detail}\n\n${d.detail}` : d.detail || last.detail; // every note stays readable
      if (d.kind === "note") last.title = d.title;
      if (d.kind === "code") { last.title = d.title; last.tone = "info"; } // the newest version is the one to show
      continue;
    }
    out.push({ ...d, key: `${ev.seq}`, seq: ev.seq, ts: ev.ts, phase: ev.phase, agent: ev.agent_id, count: 1 });
  }
  return out.map(({ group: _group, ...step }) => step);
}

/** The phase the run is in now, from the last phase change (RESEARCH before the first one). */
export function currentPhase(events: SessionEvent[]): string {
  let phase = "RESEARCH";
  for (const ev of events) if (ev.type === "phase.changed") phase = s(rec(ev.payload).next, phase);
  return phase;
}

/** Short counters for the run header. */
export function runCounts(events: SessionEvent[]) {
  let docs = 0, subagents = 0, tests = 0, repairs = 0;
  const tools = new Set<string>();
  for (const ev of events) {
    const p = rec(ev.payload);
    if (ev.type === "docs.retrieved") docs += list(p.chunk_ids).length;
    else if (ev.type === "subagent.spawned") subagents += 1;
    else if (ev.type === "tool.test_run") tests += 1;
    else if (ev.type === "tool.repair") repairs += 1;
    else if (ev.type === "tool.spec_written") tools.add(s(p.tool));
  }
  return { docs, subagents, tests, repairs, tools: [...tools] };
}
