"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { FEED_HIDDEN, describeEvent } from "./describe";
import { deriveForge, hopsFor } from "./model";
import type { Intel } from "./model";
import type { SessionEvent } from "../factory-types";

type Pt = [number, number];
type NodeDef = { id: string; label: string; sub: string; at: Pt; kind: "card" | "core" | "plant" | "ghost"; w?: number };

const NODES: NodeDef[] = [
  { id: "operator", label: "Operator", sub: "chat request", at: [80, 300], kind: "card" },
  { id: "lead", label: "FORGE lead", sub: "master orchestrator", at: [335, 300], kind: "core" },
  { id: "decider", label: "Decision controller", sub: "continue · repair · stop", at: [335, 92], kind: "card", w: 168 },
  { id: "rag", label: "Plant docs · RAG", sub: "BM25 + embeddings", at: [100, 110], kind: "card", w: 160 },
  { id: "probe", label: "API probe", sub: "GET only", at: [590, 92], kind: "card" },
  { id: "plant", label: "FactorySim plant", sub: "live application", at: [885, 200], kind: "plant" },
  { id: "forge", label: "Tool Forge", sub: "spec · code · tests", at: [585, 300], kind: "card" },
  { id: "sandbox", label: "Sandbox · staging", sub: "isolated test run", at: [585, 470], kind: "card" },
  { id: "registry", label: "MCP registry", sub: "versioned tools", at: [775, 330], kind: "card" },
  { id: "verifier", label: "Hidden verifier", sub: "deterministic, LLM-free", at: [885, 530], kind: "card", w: 168 },
  { id: "judge", label: "LLM judge", sub: "not in this build", at: [620, 560], kind: "ghost" },
];
const SUB_SLOTS: Pt[] = [[150, 440], [250, 520], [90, 530], [350, 450], [200, 585], [60, 440]];
const TOOL_SLOTS: Pt[] = [[925, 345], [925, 415], [925, 455]];

type Edge = { a: string; b: string; bend?: Pt; ghost?: boolean };
const EDGES: Edge[] = [
  { a: "operator", b: "lead" },
  { a: "rag", b: "lead" },
  { a: "lead", b: "decider" },
  { a: "lead", b: "probe", bend: [470, 150] },
  { a: "probe", b: "plant" },
  { a: "lead", b: "forge" },
  { a: "forge", b: "sandbox" },
  { a: "forge", b: "registry" },
  { a: "lead", b: "registry", bend: [560, 395] },
  { a: "registry", b: "plant" },
  { a: "plant", b: "verifier", ghost: true },
];

export const NODE_HELP: Record<string, string> = {
  operator: "The request arrives as ordinary chat. Nothing is pre-scripted.",
  lead: "Runs the phase machine: research, spec, build, test, repair, register, execute. Everything else is a tool it calls.",
  decider: "Chooses when to continue, repair or stop. Reports its source on every decision (rules or a small LLM).",
  rag: "The plant's documentation, searched by keyword and meaning. The agent only learns the application from these pages.",
  probe: "Read-only GET requests to the live plant. It cannot write.",
  plant: "The FactorySim application. Writes reach it only through tools the agent built and registered.",
  forge: "Where a missing capability becomes a tool: specification, code in slots, tests.",
  sandbox: "Generated code runs only here, in a locked container on the staging plant. Never on the host.",
  registry: "Tools that passed their tests, versioned. This is the agent's MCP server: each tool appears here as a capability.",
  verifier: "Judges the plant database after the run. Deterministic, never shown to the agent.",
  judge: "Planned: a model that reviews tool quality. Not wired into this build, so it never lights up.",
};

type Packet = { id: number; path: string; delay: number; hot: string };

function pathOf(a: Pt, b: Pt, bend?: Pt) {
  return bend ? `M${a[0]},${a[1]} Q${bend[0]},${bend[1]} ${b[0]},${b[1]}` : `M${a[0]},${a[1]} L${b[0]},${b[1]}`;
}

const PHASES = ["RESEARCH", "SPEC", "BUILD", "TEST", "REPAIR", "REGISTER", "EXECUTE", "SUBMIT"];

export default function IntelNetwork({
  intel, events, selected, onSelect, paused, onOpenForge, live,
}: {
  intel: Intel; events: SessionEvent[]; selected: string | null; onSelect: (id: string | null) => void;
  paused: boolean; onOpenForge: () => void; live: boolean;
}) {
  // ---- geometry: static nodes plus subagents and generated tools that appear as they are created
  const dyn = useMemo(() => {
    const pos = new Map<string, Pt>();
    for (const n of NODES) pos.set(n.id, n.at);
    intel.agents.forEach((a, i) => pos.set(`agent:${a.id}`, SUB_SLOTS[i % SUB_SLOTS.length]));
    intel.tools.forEach((t, i) => pos.set(`tool:${t.name}`, TOOL_SLOTS[i % TOOL_SLOTS.length]));
    return pos;
  }, [intel.agents, intel.tools]);

  const edges = useMemo(() => {
    const list: (Edge & { key: string })[] = EDGES.map((e) => ({ ...e, key: `${e.a}>${e.b}` }));
    for (const a of intel.agents) list.push({ a: "lead", b: `agent:${a.id}`, key: `lead>agent:${a.id}` });
    for (const t of intel.tools) {
      list.push({ a: "registry", b: `tool:${t.name}`, key: `registry>tool:${t.name}` });
      if (t.called) list.push({ a: `tool:${t.name}`, b: "plant", key: `tool:${t.name}>plant`, bend: [960, 270] });
    }
    return list;
  }, [intel.agents, intel.tools]);

  // ---- pulses: new events travel along their edges, throttled so each one is legible
  const [packets, setPackets] = useState<Packet[]>([]);
  const [lit, setLit] = useState<Record<string, number>>({});
  const [, tick] = useState(0);
  const cursor = useRef(events.length);
  const queue = useRef<SessionEvent[]>([]);
  const seq = useRef(0);

  useEffect(() => {
    if (events.length < cursor.current) cursor.current = 0; // a new run
    for (let i = cursor.current; i < events.length; i++) if (!FEED_HIDDEN.has(events[i].type)) queue.current.push(events[i]);
    cursor.current = events.length;
  }, [events]);

  useEffect(() => {
    if (paused) return;
    const timer = setInterval(() => {
      const ev = queue.current.shift();
      if (!ev) return;
      if (queue.current.length > 40) queue.current.splice(0, queue.current.length - 40);
      const now = Date.now();
      const fresh: Packet[] = [];
      const hits: Record<string, number> = {};
      for (const hop of hopsFor(ev)) {
        const pa = dyn.get(hop.from), pb = dyn.get(hop.to);
        if (!pa || !pb) continue;
        const edge = edges.find((e) => (e.a === hop.from && e.b === hop.to) || (e.a === hop.to && e.b === hop.from));
        // a quadratic curve keeps its shape when travelled the other way, so the same control point works
        fresh.push({ id: ++seq.current, path: pathOf(pa, pb, edge?.bend), delay: hop.delay ?? 0, hot: `${edge?.a}>${edge?.b}` });
        hits[hop.from] = now + (hop.delay ?? 0) * 1000 + 1800;
        hits[hop.to] = now + (hop.delay ?? 0) * 1000 + 1800 + 600;
      }
      if (!fresh.length) return;
      setPackets((prev) => [...prev.slice(-24), ...fresh]);
      setLit((prev) => ({ ...prev, ...hits }));
      setTimeout(() => setPackets((prev) => prev.filter((p) => !fresh.includes(p))), 2800);
    }, 260);
    const decay = setInterval(() => tick((n) => n + 1), 700);
    return () => { clearInterval(timer); clearInterval(decay); };
  }, [paused, dyn, edges]);

  const now = Date.now();
  const isLit = (id: string) => (lit[id] ?? 0) > now;
  const hotEdges = new Set(packets.map((p) => p.hot));
  const forgeTools = useMemo(() => deriveForge(events), [events]);
  const forgeNow = forgeTools[forgeTools.length - 1];

  const sel = selected;
  const recent = sel ? events.filter((e) => !FEED_HIDDEN.has(e.type) && relevant(sel, e)).slice(-6).reverse() : [];

  return (
    <div className="mc-intel">
      <div className="mc-phase-rail" aria-label="Run phase">
        {PHASES.map((p) => (
          <span key={p} className={intel.phase === p ? "on" : PHASES.indexOf(p) < PHASES.indexOf(intel.phase) ? "past" : ""}>{p.toLowerCase()}</span>
        ))}
      </div>
      <svg viewBox="0 0 1000 610" className="mc-intel-svg" role="img" aria-label="FORGE intelligence network" onClick={() => onSelect(null)}>
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" fill="currentColor" />
          </marker>
        </defs>

        {/* isolation boundary: the verifier reads the plant, never the agent */}
        <rect x="790" y="478" width="190" height="112" rx="10" className="mc-iso-wall" />
        <text x="885" y="598" textAnchor="middle" className="mc-wall-label">isolated from the agent</text>

        {edges.map((e) => {
          const pa = dyn.get(e.a), pb = dyn.get(e.b);
          if (!pa || !pb) return null;
          const hot = hotEdges.has(`${e.a}>${e.b}`);
          const live = ![e.a, e.b].some((id) => id === "judge") && (isLit(e.a) || isLit(e.b));
          return (
            <path key={e.key} d={pathOf(pa, pb, e.bend)} fill="none"
              className={`mc-edge${hot ? " hot" : ""}${live ? " live" : ""}${e.ghost ? " ghost" : ""}${paused ? " paused" : ""}`}
              markerEnd="url(#arrow)" />
          );
        })}

        {NODES.map((n) => {
          const [x, y] = n.at;
          const active = isLit(n.id);
          const engaged = (intel.counts[n.id as keyof typeof intel.counts] ?? 0) > 0;
          const w = n.w ?? 150;
          const cls = `mc-node ${n.kind}${active ? " lit" : engaged ? " engaged" : ""}${sel === n.id ? " sel" : ""}`;
          return (
            <g key={n.id} className={cls} transform={`translate(${x},${y})`} onClick={(e) => { e.stopPropagation(); onSelect(n.id); }} tabIndex={0}
              onKeyDown={(e) => { if (e.key === "Enter") onSelect(n.id); }} role="button" aria-label={`${n.label}: ${n.sub}`}>
              {n.kind === "core" ? (
                <>
                  <circle r={62} className="mc-core-ring" />
                  <circle r={50} className="mc-core" />
                  <text y={-4} textAnchor="middle" className="mc-node-title">{n.label}</text>
                  <text y={13} textAnchor="middle" className="mc-node-sub">{n.sub}</text>
                </>
              ) : n.kind === "plant" ? (
                <>
                  <polygon points="0,-46 52,-22 52,24 0,48 -52,24 -52,-22" className="mc-plant" />
                  <text y={-3} textAnchor="middle" className="mc-node-title">{n.label}</text>
                  <text y={13} textAnchor="middle" className="mc-node-sub">{n.sub}</text>
                </>
              ) : (
                <>
                  <rect x={-w / 2} y={-27} width={w} height={54} rx={8} className="mc-card" />
                  <text y={-4} textAnchor="middle" className="mc-node-title">{n.label}</text>
                  <text y={13} textAnchor="middle" className="mc-node-sub">{n.sub}</text>
                </>
              )}
              {n.id === "forge" && forgeNow && (
                <g transform="translate(0,40)" onClick={(e) => { e.stopPropagation(); onOpenForge(); }} className="mc-chip">
                  <rect x={-62} y={-9} width={124} height={18} rx={9} />
                  <text textAnchor="middle" y={4}>{forgeNow.name} · {forgeNow.stage}</text>
                </g>
              )}
              {n.id === "rag" && intel.docs.length > 0 && <text y={42} textAnchor="middle" className="mc-node-sub">{intel.docs.length} chunks read</text>}
              {n.id === "verifier" && intel.verdict && (
                <text y={42} textAnchor="middle" className={`mc-verdict ${intel.verdict.success ? "pass" : "fail"}`}>{intel.verdict.success ? "PASS" : "FAIL"}</text>
              )}
            </g>
          );
        })}

        {intel.agents.map((a) => {
          const [x, y] = dyn.get(`agent:${a.id}`)!;
          const id = `agent:${a.id}`;
          return (
            <g key={id} className={`mc-node card mc-appear${isLit(id) || a.state === "working" ? " lit" : " engaged"}${sel === id ? " sel" : ""}`} transform={`translate(${x},${y})`}
              onClick={(e) => { e.stopPropagation(); onSelect(id); }} tabIndex={0} role="button" aria-label={`Subagent ${a.id}`}>
              <circle r={26} className="mc-sub" />
              <text y={-2} textAnchor="middle" className="mc-node-title">{a.archetype || "agent"}</text>
              <text y={11} textAnchor="middle" className="mc-node-sub">{a.state}</text>
            </g>
          );
        })}

        {intel.tools.map((t) => {
          const [x, y] = dyn.get(`tool:${t.name}`)!;
          const id = `tool:${t.name}`;
          return (
            <g key={id} className={`mc-node card mc-appear tool${isLit(id) ? " lit" : " engaged"}${sel === id ? " sel" : ""}`} transform={`translate(${x},${y})`}
              onClick={(e) => { e.stopPropagation(); onSelect(id); }} tabIndex={0} role="button" aria-label={`Generated tool ${t.name}`}>
              <rect x={-56} y={-22} width={112} height={44} rx={6} className="mc-tool" />
              <text y={-3} textAnchor="middle" className="mc-node-title">{t.name.length > 16 ? t.name.slice(0, 15) + "…" : t.name}</text>
              <text y={12} textAnchor="middle" className="mc-node-sub">built by the agent · v{t.version}</text>
            </g>
          );
        })}

        {packets.map((p) => (
          <circle key={p.id} r={5} className="mc-packet" opacity={0}>
            <animateMotion dur="1.1s" begin={`${p.delay}s`} path={p.path} fill="freeze" calcMode="spline" keySplines="0.4 0 0.2 1" keyTimes="0;1" />
            <animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.12;0.85;1" dur="1.1s" begin={`${p.delay}s`} fill="freeze" />
          </circle>
        ))}
      </svg>

      {sel && (
        <aside className="mc-node-detail" aria-live="polite">
          <button className="mc-x" onClick={() => onSelect(null)} aria-label="Close details">×</button>
          <NodeDetail id={sel} intel={intel} recent={recent} />
        </aside>
      )}
      {!live && events.length === 0 && <p className="mc-intel-empty">Idle. Ask FORGE something and the network lights up as the agent works.</p>}
    </div>
  );
}

function relevant(node: string, e: SessionEvent): boolean {
  const hops = hopsFor(e);
  return hops.some((h) => h.from === node || h.to === node) || (node.startsWith("agent:") && e.agent_id === node.slice(6)) || (node.startsWith("tool:") && String((e.payload as Record<string, unknown>).tool) === node.slice(5));
}

function NodeDetail({ id, intel, recent }: { id: string; intel: Intel; recent: SessionEvent[] }) {
  let title = id, help = NODE_HELP[id] ?? "";
  const rows: string[] = [];
  if (id.startsWith("agent:")) {
    const a = intel.agents.find((x) => x.id === id.slice(6));
    title = `Subagent · ${a?.archetype ?? ""}`;
    help = "A short-lived worker with its own scope and budget. It returns one structured result to the lead and is then terminated.";
    if (a) rows.push(`id: ${a.id}`, `scope: ${a.scope}`, `state: ${a.state}`);
  } else if (id.startsWith("tool:")) {
    const t = intel.tools.find((x) => x.name === id.slice(5));
    title = `Tool · ${t?.name ?? ""}`;
    help = "A capability the agent wrote for itself, tested in the sandbox and registered. It was not part of the application.";
    if (t) rows.push(`version: ${t.version}`, `called live: ${t.called ? "yes" : "not yet"}`, `result: ${t.ok == null ? "pending" : t.ok ? "ok" : "error"}`);
  } else {
    title = NODES.find((n) => n.id === id)?.label ?? id;
    if (id === "rag") rows.push(...intel.docs.slice(0, 6));
    if (id === "probe") rows.push(...intel.probes.slice(-5).map((p) => `GET ${p.path} → ${p.status}`));
    if (id === "decider") rows.push(...intel.decisions.slice(-4).map((d) => `${d.id}: ${d.choice} (${d.source})`));
    if (id === "registry") rows.push(...intel.tools.map((t) => `${t.name}@${t.version}`));
    if (id === "verifier" && intel.verdict) rows.push(`${intel.verdict.success ? "PASS" : "FAIL"} · score ${intel.verdict.score ?? "n/a"}`, ...intel.verdict.checks.map((c) => `${c.passed ? "✓" : "✗"} ${c.name}`));
  }
  return (
    <>
      <h3>{title}</h3>
      <p>{help}</p>
      {rows.length > 0 && <ul>{rows.map((r, i) => <li key={i}>{r}</li>)}</ul>}
      {recent.length > 0 && (
        <>
          <h4>Recent activity</h4>
          <ul>{recent.map((e) => { const d = describeEvent(e); return <li key={e.seq}><strong>{d.title}</strong> <span>{d.detail}</span></li>; })}</ul>
        </>
      )}
    </>
  );
}
