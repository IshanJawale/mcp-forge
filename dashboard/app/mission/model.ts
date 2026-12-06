// Pure derivations from the real session event stream. Nothing here invents events: every node, packet,
// forge stage and verdict is computed from what the harness emitted (PLAN §16).
import type { SessionEvent } from "../factory-types";

export type NodeId =
  | "operator" | "lead" | "decider" | "rag" | "probe" | "plant"
  | "forge" | "sandbox" | "registry" | "verifier" | "judge";

/** Directed edges a packet can travel; `agent:<id>` nodes are subagents spawned at run time. */
export type Hop = { from: string; to: string; delay?: number };

const rec = (v: unknown): Record<string, unknown> => (v && typeof v === "object" ? (v as Record<string, unknown>) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const s = (v: unknown): string => (typeof v === "string" ? v : "");

/** Which hops an event lights up. Events with no entry (llm.call, action.*, note.*) are internal. */
export function hopsFor(ev: SessionEvent): Hop[] {
  const t = ev.type;
  switch (t) {
    case "session.started": return [{ from: "operator", to: "lead" }];
    case "docs.retrieved": return [{ from: "lead", to: "rag" }, { from: "rag", to: "lead", delay: 0.7 }];
    case "api.probe": return [{ from: "lead", to: "probe" }, { from: "probe", to: "plant", delay: 0.6 }];
    case "decision.made": return [{ from: "lead", to: "decider" }, { from: "decider", to: "lead", delay: 0.6 }];
    case "subagent.spawned": return [{ from: "lead", to: `agent:${ev.agent_id}` }];
    case "subagent.completed": return [{ from: `agent:${ev.agent_id}`, to: "lead" }];
    case "tool.spec_written": case "tool.code_written": case "tool.tests_written": case "tool.static_check":
      return [{ from: "lead", to: "forge" }];
    case "tool.test_run": return [{ from: "forge", to: "sandbox" }, { from: "sandbox", to: "forge", delay: 0.8 }];
    case "tool.diagnosis": case "tool.repair": return [{ from: "sandbox", to: "forge" }];
    case "tool.registered": return [{ from: "forge", to: "registry" }];
    case "tool.called": return [{ from: "lead", to: "registry" }, { from: "registry", to: "plant", delay: 0.7 }];
    case "tool.result": return [{ from: "plant", to: "registry" }, { from: "registry", to: "lead", delay: 0.7 }];
    case "verifier.result": return [{ from: "plant", to: "verifier" }];
    case "run.submitted": return [{ from: "lead", to: "operator" }];
    default: return [];
  }
}

export type AgentInfo = { id: string; archetype: string; scope: string; state: "working" | "done" | "partial" };
export type ToolBadge = { name: string; version: string; called: boolean; ok: boolean | null };
export type Verdict = { success: boolean; score: number | null; checks: { name: string; passed: boolean; detail: string }[] };

export type Intel = {
  phase: string;
  counts: Partial<Record<NodeId, number>>;
  agents: AgentInfo[];
  docs: string[];
  probes: { path: string; status: string }[];
  decisions: { id: string; choice: string; source: string }[];
  tools: ToolBadge[];
  verdict: Verdict | null;
  submitted: boolean;
  gaveUp: string | null;
};

export function deriveIntel(events: SessionEvent[]): Intel {
  const out: Intel = { phase: "", counts: {}, agents: [], docs: [], probes: [], decisions: [], tools: [], verdict: null, submitted: false, gaveUp: null };
  const bump = (n: NodeId) => { out.counts[n] = (out.counts[n] ?? 0) + 1; };
  for (const ev of events) {
    const p = rec(ev.payload);
    if (ev.phase && ev.agent_id === "lead") out.phase = ev.phase;
    switch (ev.type) {
      case "session.started": bump("operator"); bump("lead"); break;
      case "phase.changed": out.phase = s(p.next) || out.phase; break;
      case "docs.retrieved":
        bump("rag");
        for (const c of arr(p.chunk_ids)) if (typeof c === "string" && !out.docs.includes(c)) out.docs.unshift(c);
        break;
      case "api.probe": {
        bump("probe"); bump("plant");
        out.probes.push({ path: s(p.path), status: String(rec(p.observation).status ?? "") });
        break;
      }
      case "decision.made": bump("decider"); out.decisions.push({ id: s(p.decision_id) || s(p.decision), choice: s(p.choice), source: s(p.source) }); break;
      case "subagent.spawned": out.agents.push({ id: ev.agent_id, archetype: s(p.archetype), scope: s(p.scope), state: "working" }); break;
      case "subagent.completed": {
        const a = out.agents.find((x) => x.id === ev.agent_id);
        if (a) a.state = p.partial ? "partial" : "done";
        break;
      }
      case "tool.spec_written": case "tool.code_written": case "tool.tests_written": case "tool.static_check": bump("forge"); break;
      case "tool.test_run": bump("sandbox"); bump("forge"); break;
      case "tool.diagnosis": case "tool.repair": bump("forge"); break;
      case "tool.registered": {
        bump("registry");
        const name = s(p.tool), version = s(p.version);
        if (name && !out.tools.some((t) => t.name === name && t.version === version)) out.tools.push({ name, version, called: false, ok: null });
        break;
      }
      case "tool.called": {
        bump("registry"); bump("plant");
        const t = out.tools.find((x) => x.name === s(p.tool));
        if (t) t.called = true;
        break;
      }
      case "tool.result": {
        const t = out.tools.find((x) => x.name === s(p.tool));
        if (t) t.ok = Boolean(p.ok);
        break;
      }
      case "verifier.result":
        bump("verifier");
        out.verdict = {
          success: Boolean(p.success),
          score: typeof p.score === "number" ? p.score : null,
          checks: arr(p.checks).map((c) => ({ name: s(rec(c).name), passed: Boolean(rec(c).passed), detail: s(rec(c).detail) })),
        };
        break;
      case "run.submitted": out.submitted = true; break;
      case "run.gave_up": out.gaveUp = s(p.reason) || s(p.status) || "gave up"; break;
    }
  }
  return out;
}

// ---------------------------------------------------------------- Tool Forge

export type ForgeStage = "docs" | "spec" | "code" | "test" | "repair" | "register" | "execute";
export const FORGE_STAGES: { id: ForgeStage; label: string }[] = [
  { id: "docs", label: "Documentation" },
  { id: "spec", label: "Specification" },
  { id: "code", label: "Code generation" },
  { id: "test", label: "Testing" },
  { id: "repair", label: "Repair" },
  { id: "register", label: "Registration" },
  { id: "execute", label: "Execution" },
];

export type TestResult = { name: string; source: string; passed: boolean; message: string };
export type TestRun = { version: string; passed: boolean; passedCount: number; total: number; results: TestResult[]; staticOk: boolean; seq: number };
export type CodeVersion = { version: string; slots: Record<string, string>; order: string[]; findings: { slot: string; ok: boolean; messages: string[] }[] };

export type ForgeTool = {
  name: string;
  stage: ForgeStage;
  /** Stages that have been reached at least once (for the progress rail). */
  reached: ForgeStage[];
  docs: string[];
  spec: Record<string, unknown> | null;
  versions: CodeVersion[];
  testCases: unknown[];
  runs: TestRun[];
  diagnoses: string[];
  repairs: { from: string; to: string; slot: string }[];
  registered: string | null;
  call: { args: unknown; target: string } | null;
  result: { ok: boolean; data: unknown } | null;
  lastSeq: number;
};

export function deriveForge(events: SessionEvent[]): ForgeTool[] {
  const tools = new Map<string, ForgeTool>();
  const docs: string[] = [];
  const get = (name: string): ForgeTool => {
    let t = tools.get(name);
    if (!t) {
      t = { name, stage: "spec", reached: [], docs: [...docs], spec: null, versions: [], testCases: [], runs: [], diagnoses: [], repairs: [], registered: null, call: null, result: null, lastSeq: 0 };
      tools.set(name, t);
    }
    return t;
  };
  const reach = (t: ForgeTool, st: ForgeStage, seq: number) => {
    t.stage = st;
    t.lastSeq = seq;
    if (!t.reached.includes(st)) t.reached.push(st);
  };
  const version = (t: ForgeTool, v: string): CodeVersion => {
    let cv = t.versions.find((x) => x.version === v);
    if (!cv) {
      // a repaired version starts from the previous one's slots; only rewritten slots change
      const prev = t.versions[t.versions.length - 1];
      cv = { version: v, slots: { ...(prev?.slots ?? {}) }, order: [...(prev?.order ?? [])], findings: [] };
      t.versions.push(cv);
    }
    return cv;
  };
  let last: ForgeTool | null = null;
  for (const ev of events) {
    const p = rec(ev.payload);
    const name = s(p.tool);
    switch (ev.type) {
      case "docs.retrieved":
        for (const c of arr(p.chunk_ids)) if (typeof c === "string" && !docs.includes(c)) docs.push(c);
        break;
      case "tool.spec_written": { const t = get(name); t.spec = rec(p.spec); reach(t, "docs", ev.seq); reach(t, "spec", ev.seq); last = t; break; }
      case "tool.code_written": {
        const t = get(name);
        const cv = version(t, s(p.version));
        const slot = s(p.slot);
        cv.slots[slot] = s(p.content);
        if (!cv.order.includes(slot)) cv.order.push(slot);
        const failed = t.runs.length > 0 && !t.runs[t.runs.length - 1].passed;
        reach(t, failed ? "repair" : "code", ev.seq);
        last = t;
        break;
      }
      case "tool.static_check": {
        const t = get(name);
        const cv = version(t, s(p.version));
        cv.findings.push({ slot: s(p.slot), ok: Boolean(p.ok), messages: arr(p.findings).map((f) => s(rec(f).message)) });
        t.lastSeq = ev.seq;
        break;
      }
      case "tool.tests_written": { const t = get(name); t.testCases = arr(p.cases); reach(t, "code", ev.seq); break; }
      case "tool.test_run": {
        const t = get(name);
        const results = arr(p.results).map((r) => ({ name: s(rec(r).name), source: s(rec(r).source), passed: Boolean(rec(r).passed), message: s(rec(r).message) }));
        const passedCount = typeof p.passed_count === "number" ? p.passed_count : results.filter((r) => r.passed).length;
        const total = typeof p.total === "number" ? p.total : results.length;
        const passed = Boolean(p.all_passed ?? p.passed);
        t.runs.push({ version: s(p.version), passed, passedCount, total, results, staticOk: Boolean(p.static_ok), seq: ev.seq });
        reach(t, "test", ev.seq);
        if (!passed) reach(t, "repair", ev.seq);
        last = t;
        break;
      }
      case "tool.diagnosis": {
        const t = last ?? get(name);
        const text = s(p.diagnosis) || s(p.root_cause) || s(p.summary) || JSON.stringify(p);
        t.diagnoses.push(text);
        reach(t, "repair", ev.seq);
        break;
      }
      case "tool.repair": { const t = get(name); t.repairs.push({ from: s(p.previous_version), to: s(p.version), slot: s(p.slot) }); reach(t, "repair", ev.seq); break; }
      case "tool.registered": { const t = get(name); t.registered = s(p.version); reach(t, "register", ev.seq); last = t; break; }
      case "tool.called": { const t = get(name); t.call = { args: p.args, target: s(p.target) }; reach(t, "execute", ev.seq); break; }
      case "tool.result": {
        const t = tools.get(name) ?? last;
        if (t) { t.result = { ok: Boolean(p.ok), data: p.data }; t.lastSeq = ev.seq; }
        break;
      }
    }
  }
  return [...tools.values()];
}

export type DiffLine = { kind: "same" | "add" | "del"; text: string };

/** Line diff by LCS; slots are short, so O(n*m) is fine. */
export function lineDiff(before: string, after: string): DiffLine[] {
  const a = before.split("\n"), b = after.split("\n");
  const dp = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--) dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const out: DiffLine[] = [];
  let i = 0, j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { out.push({ kind: "same", text: a[i] }); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) out.push({ kind: "del", text: a[i++] });
    else out.push({ kind: "add", text: b[j++] });
  }
  while (i < a.length) out.push({ kind: "del", text: a[i++] });
  while (j < b.length) out.push({ kind: "add", text: b[j++] });
  return out;
}

/** Slots whose content differs between the two versions of a tool. */
export function changedSlots(tool: ForgeTool, from: string, to: string): string[] {
  const a = tool.versions.find((v) => v.version === from), b = tool.versions.find((v) => v.version === to);
  if (!a || !b) return [];
  return b.order.filter((slot) => (a.slots[slot] ?? "") !== (b.slots[slot] ?? ""));
}

// ---------------------------------------------------------------- Incident director (presentation)

export type Beat = "nominal" | "incident" | "investigating" | "forging" | "recovering" | "resolved";

export function deriveBeat(input: { failedMachines: number; sessionStarted: boolean; sessionRunning: boolean; events: SessionEvent[] }): Beat {
  const types = new Set(input.events.map((e) => e.type));
  if (types.has("verifier.result") || (input.sessionStarted && !input.sessionRunning && (types.has("run.submitted") || types.has("run.gave_up")))) return "resolved";
  if (types.has("tool.called")) return "recovering";
  if (types.has("tool.spec_written")) return "forging";
  if (input.sessionStarted) return "investigating";
  return input.failedMachines > 0 ? "incident" : "nominal";
}

export const BEAT_COPY: Record<Beat, { title: string; line: string }> = {
  nominal: { title: "Plant nominal", line: "Both lines are producing at baseline." },
  incident: { title: "Incident", line: "A machine has tripped offline and the line is backing up." },
  investigating: { title: "FORGE is investigating", line: "Reading the plant docs and probing the live API (read-only)." },
  forging: { title: "Missing capability: forging a tool", line: "No existing tool can reroute work safely. FORGE is building one." },
  recovering: { title: "Executing the recovery", line: "The registered tool runs on the live plant." },
  resolved: { title: "Run complete", line: "The hidden verifier has judged the plant." },
};
