"use client";

import React, { useEffect, useMemo, useState } from "react";
import { FORGE_STAGES, changedSlots, lineDiff } from "./model";
import type { ForgeStage, ForgeTool } from "./model";

const X: Record<ForgeStage, number> = { docs: 95, spec: 265, code: 440, test: 620, repair: 530, register: 790, execute: 925 };
const Y_TRACK = 170;
const Y_BAY = 300;

const CAPTION: Record<ForgeStage, (t: ForgeTool) => string> = {
  docs: (t) => `FORGE read ${t.docs.length || "the"} page${t.docs.length === 1 ? "" : "s"} of the plant's documentation. That is all it knows about this application.`,
  spec: () => "It wrote a contract for the missing tool: a name, what goes in, what comes out, and which API calls it may make. This is an MCP tool definition: the standard way an AI is given a capability.",
  code: () => "The tool is built slot by slot: imports, authentication, the tool body. Each slot is checked statically before it counts.",
  test: (t) => `Nothing touches the real plant yet. The tool runs in a locked sandbox against a copy (staging)${t.runs.length ? `: ${t.runs[t.runs.length - 1].passedCount} of ${t.runs[t.runs.length - 1].total} checks passed` : ""}.`,
  repair: (t) => `A check failed, so the tool goes back for repair${t.repairs.length ? `: v${t.repairs[t.repairs.length - 1].from} → v${t.repairs[t.repairs.length - 1].to}` : ""}. Only the broken slot changes, and the tests are frozen so the agent cannot rewrite them to pass.`,
  register: (t) => `Every check passed. The tool is versioned (v${t.registered}) into the registry and the agent can now call it like any built-in tool.`,
  execute: (t) => (t.result ? (t.result.ok ? "The tool ran on the live plant and returned a result. A separate verifier, which the agent never sees, now checks the plant itself." : "The live call returned an error.") : "The registered tool is acting on the live plant."),
};

export default function ToolForge({
  tools, preview, onClose, paused,
}: { tools: ForgeTool[]; preview: boolean; onClose: () => void; paused: boolean }) {
  const [pick, setPick] = useState<string | null>(null);
  const [tab, setTab] = useState<"code" | "spec" | "tests" | "versions">("code");
  const tool = tools.find((t) => t.name === pick) ?? tools[tools.length - 1] ?? null;

  return (
    <section className={`mc-forge${paused ? " paused" : ""}`} aria-label="Tool Forge">
      <header className="mc-forge-head">
        <div>
          <span className="mc-eyebrow">Tool Forge{preview ? " · PREVIEW (synthetic)" : ""}</span>
          <h2>{tool ? <>Building <code>{tool.name}</code></> : "Waiting for a missing capability"}</h2>
        </div>
        {tools.length > 1 && (
          <select value={tool?.name} onChange={(e) => setPick(e.target.value)} aria-label="Tool">
            {tools.map((t) => <option key={t.name}>{t.name}</option>)}
          </select>
        )}
        <button className="mc-btn" onClick={onClose}>Close</button>
      </header>

      {!tool ? (
        <p className="mc-forge-empty">
          When the agent finds that no existing tool can do the job, it opens the forge: documentation goes in, a tested,
          versioned tool comes out. Nothing has been built in this session yet.
        </p>
      ) : (
        <>
          <ol className="mc-forge-rail">
            {FORGE_STAGES.filter((s) => s.id !== "repair" || tool.reached.includes("repair")).map((s) => (
              <li key={s.id} className={tool.stage === s.id ? "on" : tool.reached.includes(s.id) ? "done" : ""}>{s.label}</li>
            ))}
          </ol>
          <Scene tool={tool} />
          <p className="mc-forge-caption" aria-live="polite">{CAPTION[tool.stage](tool)}</p>
          <Drawer tool={tool} tab={tab} setTab={setTab} />
        </>
      )}
    </section>
  );
}

function Scene({ tool }: { tool: ForgeTool }) {
  const reached = (s: ForgeStage) => tool.reached.includes(s);
  const st = tool.stage;
  const tokenX = X[st];
  const tokenY = st === "repair" ? Y_BAY : Y_TRACK;
  const lastRun = tool.runs[tool.runs.length - 1];
  const latest = tool.versions[tool.versions.length - 1];
  const station = (id: ForgeStage) => `mc-st${st === id ? " active" : reached(id) ? " done" : ""}`;
  const docs = (tool.docs.length ? tool.docs : []).slice(-4);
  const endpoints = Array.isArray(tool.spec?.endpoints_used) ? (tool.spec!.endpoints_used as string[]) : [];

  return (
    <svg viewBox="0 0 1000 360" className="mc-forge-svg" role="img" aria-label={`Tool Forge stage: ${st}`}>
      {/* conveyor */}
      <line x1="40" y1={Y_TRACK + 52} x2="960" y2={Y_TRACK + 52} className="mc-belt" />
      <line x1="40" y1={Y_TRACK + 52} x2="960" y2={Y_TRACK + 52} className="mc-belt-flow" />
      {/* repair loop */}
      <path d={`M${X.test},${Y_TRACK + 60} C${X.test},${Y_BAY - 10} ${X.test - 40},${Y_BAY} ${X.repair + 40},${Y_BAY} L${X.repair - 40},${Y_BAY} C${X.code + 30},${Y_BAY} ${X.code},${Y_BAY - 30} ${X.code},${Y_TRACK + 60}`}
        className={`mc-loop${st === "repair" ? " on" : tool.reached.includes("repair") ? " seen" : ""}`} />
      {(st === "repair" || reached("repair")) && (
        <g transform={`translate(${X.repair},${Y_BAY})`} className={station("repair")}>
          <rect x={-62} y={-26} width={124} height={52} rx={8} className="mc-st-body" />
          <text y={-6} textAnchor="middle" className="mc-st-title">Repair bay</text>
          <text y={11} textAnchor="middle" className="mc-st-sub">{tool.repairs.length} repair{tool.repairs.length === 1 ? "" : "s"}</text>
        </g>
      )}

      {/* 1 docs */}
      <g transform={`translate(${X.docs},${Y_TRACK})`} className={station("docs")}>
        <rect x={-64} y={-56} width={128} height={112} rx={8} className="mc-st-body" />
        {docs.map((d, i) => (
          <g key={d} transform={`translate(${-34 + i * 6},${-36 + i * 12})`}><g className="mc-sheet" style={{ animationDelay: `${i * 90}ms` }}>
            <rect width={56} height={26} rx={3} /><text x={5} y={16}>{d.split("#")[0].replace(".md", "").slice(0, 11)}</text>
          </g></g>
        ))}
        <text y={72} textAnchor="middle" className="mc-st-title">Documentation</text>
      </g>
      {/* 2 spec */}
      <g transform={`translate(${X.spec},${Y_TRACK})`} className={station("spec")}>
        <rect x={-64} y={-56} width={128} height={112} rx={8} className="mc-st-body" />
        {tool.spec && (
          <g>
            <rect x={-46} y={-38} width={92} height={70} rx={3} className="mc-blueprint" />
            {[0, 1, 2, 3].map((i) => <line key={i} x1={-38} x2={i === 3 ? 0 : 38} y1={-24 + i * 13} y2={-24 + i * 13} />)}
            <text x={0} y={46} textAnchor="middle" className="mc-st-sub">{endpoints.length} endpoint{endpoints.length === 1 ? "" : "s"} allowed</text>
          </g>
        )}
        <text y={72} textAnchor="middle" className="mc-st-title">Specification</text>
      </g>
      {/* 3 code */}
      <g transform={`translate(${X.code},${Y_TRACK})`} className={station("code")}>
        <rect x={-64} y={-56} width={128} height={112} rx={8} className="mc-st-body" />
        {(latest?.order ?? []).slice(0, 5).map((slot, i) => (
          <g key={slot} transform={`translate(-48,${36 - i * 19})`}><g className="mc-slot" style={{ animationDelay: `${i * 70}ms` }}>
            <rect width={96} height={16} rx={3} /><text x={6} y={11}>{slot.slice(0, 15)}</text>
          </g></g>
        ))}
        <text y={72} textAnchor="middle" className="mc-st-title">Code generation</text>
      </g>
      {/* 4 test */}
      <g transform={`translate(${X.test},${Y_TRACK})`} className={station("test")}>
        <rect x={-64} y={-56} width={128} height={112} rx={8} className="mc-st-body" />
        <path d="M-40,40 V-20 Q-40,-44 0,-44 Q40,-44 40,-20 V40" className="mc-gate" />
        {(lastRun?.results ?? []).slice(0, 12).map((r, i) => (
          <circle key={i} cx={-30 + (i % 6) * 12} cy={-10 + Math.floor(i / 6) * 14} r={4.5} className={r.passed ? "ok" : "bad"} />
        ))}
        {lastRun && <text y={30} textAnchor="middle" className="mc-st-sub">{lastRun.passedCount}/{lastRun.total} passed</text>}
        <text y={72} textAnchor="middle" className="mc-st-title">Sandbox tests</text>
      </g>
      {/* 6 register */}
      <g transform={`translate(${X.register},${Y_TRACK})`} className={station("register")}>
        <rect x={-64} y={-56} width={128} height={112} rx={8} className="mc-st-body" />
        {[0, 1, 2].map((i) => <rect key={i} x={-44} y={-40 + i * 28} width={88} height={20} rx={3} className={`mc-rack${tool.registered && i === 0 ? " filled" : ""}`} />)}
        {tool.registered && <text x={0} y={-26} textAnchor="middle" className="mc-rack-text">{tool.name.slice(0, 13)} v{tool.registered}</text>}
        <text y={72} textAnchor="middle" className="mc-st-title">MCP registry</text>
      </g>
      {/* 7 execute */}
      <g transform={`translate(${X.execute},${Y_TRACK})`} className={station("execute")}>
        <polygon points="0,-50 46,-25 46,25 0,50 -46,25 -46,-25" className="mc-st-body" />
        <text y={-2} textAnchor="middle" className="mc-st-sub">live plant</text>
        {tool.result && <text y={14} textAnchor="middle" className={`mc-verdict ${tool.result.ok ? "pass" : "fail"}`}>{tool.result.ok ? "OK" : "ERROR"}</text>}
        <text y={72} textAnchor="middle" className="mc-st-title">Execution</text>
      </g>

      {/* the tool itself, moving through the stations */}
      <g className="mc-token" style={{ transform: `translate(${tokenX}px, ${tokenY - 70}px)` }}>
        <rect x={-48} y={-14} width={96} height={28} rx={14} className={st === "repair" ? "bad" : lastRun?.passed || st === "register" || st === "execute" ? "ok" : ""} />
        <text textAnchor="middle" y={4}>{tool.name.slice(0, 13)}</text>
      </g>
    </svg>
  );
}

function Drawer({ tool, tab, setTab }: { tool: ForgeTool; tab: "code" | "spec" | "tests" | "versions"; setTab: (t: "code" | "spec" | "tests" | "versions") => void }) {
  const latest = tool.versions[tool.versions.length - 1];
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  useEffect(() => {
    if (tool.versions.length > 1) { setFrom(tool.versions[tool.versions.length - 2].version); setTo(tool.versions[tool.versions.length - 1].version); }
  }, [tool.versions.length, tool.versions]);
  const slots = useMemo(() => (from && to ? changedSlots(tool, from, to) : []), [tool, from, to]);

  return (
    <details className="mc-drawer">
      <summary>For engineers: code, schema, tests, versions</summary>
      <div className="mc-tabs" role="tablist">
        {(["code", "spec", "tests", "versions"] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      {tab === "code" && (latest ? latest.order.map((slot) => (
        <div key={slot}><small>slot {slot} · v{latest.version}</small><pre className="mc-code">{latest.slots[slot]}</pre></div>
      )) : <p className="mc-muted">No code written yet.</p>)}
      {tab === "spec" && <pre className="mc-code">{tool.spec ? JSON.stringify(tool.spec, null, 2) : "No specification yet."}</pre>}
      {tab === "tests" && (
        <div>
          {tool.runs.length === 0 && <p className="mc-muted">{tool.testCases.length} test case(s) written, not run yet.</p>}
          {tool.runs.map((r) => (
            <div key={r.seq} className="mc-run">
              <strong>v{r.version} · {r.passedCount}/{r.total} {r.passed ? "passed" : "failed"}</strong>
              <ul>{r.results.map((x) => <li key={x.name} className={x.passed ? "ok" : "bad"}>{x.passed ? "✓" : "✗"} {x.name}{x.message ? ` — ${x.message}` : ""}</li>)}</ul>
            </div>
          ))}
          {tool.diagnoses.map((d, i) => <p key={i} className="mc-diag"><strong>Diagnosis:</strong> {d}</p>)}
        </div>
      )}
      {tab === "versions" && (tool.versions.length < 2 ? <p className="mc-muted">One version so far. A repair creates a second.</p> : (
        <div>
          <div className="mc-ver-pick">
            <select value={from} onChange={(e) => setFrom(e.target.value)} aria-label="From version">{tool.versions.map((v) => <option key={v.version}>{v.version}</option>)}</select>
            <span>→</span>
            <select value={to} onChange={(e) => setTo(e.target.value)} aria-label="To version">{tool.versions.map((v) => <option key={v.version}>{v.version}</option>)}</select>
          </div>
          {slots.length === 0 && <p className="mc-muted">No slot differs between these versions.</p>}
          {slots.map((slot) => {
            const a = tool.versions.find((v) => v.version === from)?.slots[slot] ?? "";
            const b = tool.versions.find((v) => v.version === to)?.slots[slot] ?? "";
            return (
              <div key={slot}><small>slot {slot}</small>
                <pre className="mc-code mc-diff">{lineDiff(a, b).map((l, i) => <span key={i} className={l.kind}>{l.kind === "add" ? "+ " : l.kind === "del" ? "- " : "  "}{l.text}{"\n"}</span>)}</pre>
              </div>
            );
          })}
        </div>
      ))}
    </details>
  );
}
