"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Factory3D from "../factory-3d";
import IntelNetwork from "./intel-network";
import ToolForge from "./tool-forge";
import { BeatCaption, Summary, useAlarm } from "./presentation";
import { FEED_HIDDEN, describeEvent } from "./describe";
import { deriveBeat, deriveForge, deriveIntel } from "./model";
import { AGENT_MODEL, useMission } from "./use-mission";
import type { ObjectiveEntry } from "../factory-types";
import { str } from "../lib/api";

type View = "factory" | "intel";
type Layout = "factory" | "intel" | "split";
const FAULT_MODES = ["overheat", "jam", "power_fault"] as const;

function scenarioLabel(entry: ObjectiveEntry): string {
  const fault = entry.scenario?.find((s) => s.action === "fault");
  return fault ? `${str(fault.machine_id)} ${str(fault.mode)}` : "nominal plant";
}

export default function MissionControl() {
  const m = useMission();
  const [view, setView] = useState<View>("factory");
  const [forgeOpen, setForgeOpen] = useState(false);
  const [machineId, setMachineId] = useState("M2-REFLOW-A");
  const [node, setNode] = useState<string | null>(null);
  const [faultMode, setFaultMode] = useState<(typeof FAULT_MODES)[number]>("overheat");
  const [input, setInput] = useState("");
  const [paused, setPaused] = useState(false);
  const [presenting, setPresenting] = useState(false);
  const [sound, setSound] = useState(false);
  const [layoutPick, setLayoutPick] = useState<{ beat: string; layout: Layout } | null>(null);
  const [summaryOpen, setSummaryOpen] = useState(false);
  const feedEnd = useRef<HTMLDivElement | null>(null);

  const { events, snapshot, session, running } = m;
  const intel = useMemo(() => deriveIntel(events), [events]);
  const forge = useMemo(() => deriveForge(events), [events]);
  const failed = snapshot?.metrics.failed_machines ?? 0;
  const beat = deriveBeat({ failedMachines: failed, sessionStarted: !!session, sessionRunning: running, events });
  const alarm = useAlarm(sound);

  // Forge opens by itself the first time a tool is specified in a run; closing it is a choice that sticks.
  const forgeSeen = useRef(0);
  useEffect(() => {
    if (forge.length > forgeSeen.current && forgeSeen.current === 0) setForgeOpen(true);
    forgeSeen.current = forge.length;
  }, [forge.length]);
  useEffect(() => { if (events.length === 0) { forgeSeen.current = 0; setForgeOpen(false); setSummaryOpen(false); } }, [events.length]);

  // Presentation director: beats drive layout, forge, summary and the (optional) warning sound.
  const lastBeat = useRef("");
  useEffect(() => {
    if (!presenting || lastBeat.current === beat) { lastBeat.current = beat; return; }
    lastBeat.current = beat;
    setLayoutPick(null);
    if (beat === "incident") alarm();
    if (beat === "recovering") { const t = setTimeout(() => setForgeOpen(false), 3500); return () => clearTimeout(t); }
    if (beat === "resolved") { const t = setTimeout(() => setSummaryOpen(true), 2500); return () => clearTimeout(t); }
  }, [beat, presenting, alarm]);

  const autoLayout: Layout = beat === "investigating" || beat === "forging" ? "split" : "factory";
  const layout: Layout = layoutPick && layoutPick.beat === beat ? layoutPick.layout : autoLayout;
  const pickLayout = (l: Layout) => setLayoutPick({ beat, layout: l });

  const investigated = beat === "investigating" || beat === "forging" || beat === "incident"
    ? (snapshot?.machines.filter((x) => x.status === "FAILED").map((x) => x.id) ?? [])
    : [];
  // Presentation camera: frame the failed machine, then the crossover route the recovery uses.
  const failedIds = snapshot?.machines.filter((x) => x.status === "FAILED").map((x) => x.id) ?? [];
  const routeIds = snapshot?.junctions.filter((j) => j.divert_a_to_b || j.divert_b_to_a).map((j) => j.id) ?? [];
  const focusIds = !presenting ? null : beat === "incident" || beat === "investigating" ? (failedIds.length ? failedIds : null)
    : beat === "recovering" ? [...routeIds, ...failedIds] : null;
  const focusDistance = beat === "incident" ? 9 : beat === "investigating" ? 12 : 15;

  // Fullscreen follows presentation mode; Esc leaves both.
  const enterPresent = useCallback(() => { setPresenting(true); document.documentElement.requestFullscreen?.().catch(() => {}); }, []);
  const exitPresent = useCallback(() => { setPresenting(false); if (document.fullscreenElement) void document.exitFullscreen(); }, []);
  useEffect(() => {
    const onFs = () => { if (!document.fullscreenElement) setPresenting(false); };
    document.addEventListener("fullscreenchange", onFs);
    return () => document.removeEventListener("fullscreenchange", onFs);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "SELECT") return;
      if (e.key === "Escape" && presenting) exitPresent();
      if (presenting && e.key === " ") { e.preventDefault(); setPaused((p) => !p); }
      if (presenting && e.key.toLowerCase() === "v") pickLayout(layout === "factory" ? "intel" : layout === "intel" ? "split" : "factory");
      if (presenting && e.key.toLowerCase() === "f") setForgeOpen((o) => !o);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => { feedEnd.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [events.length, m.messages.length]);

  const mt = snapshot?.metrics;
  const tone = mt?.factory_status === "CRITICAL" ? "bad" : mt?.factory_status === "DEGRADED" ? "warn" : mt?.factory_status === "RECOVERED" ? "info" : "ok";
  const machine = snapshot?.machines.find((x) => x.id === machineId) ?? snapshot?.machines[0];
  const recommended = m.env && m.objectives.find((o) => o.kind === "action" && JSON.stringify(o.scenario) === JSON.stringify(m.env!.app.scenario));
  const feed = events.filter((e) => !FEED_HIDDEN.has(e.type));

  // ------------------------------------------------------------------ views
  const factoryView = snapshot && (
    <div className="mc-factory">
      <Factory3D
        snapshot={snapshot} selectedId={machineId} onSelect={(id) => setMachineId(id)}
        highlight={investigated} focusIds={focusIds} focusDistance={focusDistance} paused={paused} insetRight={presenting ? 0 : 400}
      />
      {!presenting && machine && (
        <aside className="mc-inspector" aria-label="Machine inspector">
          <div className="mc-inspector-head">
            <div><strong>{machine.id}</strong><span>{machine.role}</span></div>
            <b className={`mc-pill ${machine.status === "FAILED" ? "bad" : machine.status === "OVERLOADED" ? "warn" : "ok"}`}>{machine.status}</b>
          </div>
          <dl>
            <div><dt>Temp</dt><dd className={machine.temperature_c > machine.temp_limit_c ? "bad" : ""}>{machine.temperature_c.toFixed(0)}° / {machine.temp_limit_c}°</dd></div>
            <div><dt>Power</dt><dd>{machine.power_kw.toFixed(1)} kW</dd></div>
            <div><dt>Queue</dt><dd>{machine.queue.length}/{machine.max_queue}</dd></div>
            <div><dt>WIP</dt><dd>{machine.active_batches.length}/{machine.max_wip}</dd></div>
          </dl>
          {machine.failure_reason && <p className="mc-note bad">{machine.failure_reason}</p>}
          <div className="mc-inspector-actions">
            <select aria-label="Fault mode" value={faultMode} onChange={(e) => setFaultMode(e.target.value as (typeof FAULT_MODES)[number])} disabled={m.locked}>
              {FAULT_MODES.map((f) => <option key={f}>{f}</option>)}
            </select>
            <button className="mc-btn danger" disabled={m.locked || m.preview} onClick={() => void m.operate("fault", { machine_id: machine.id, mode: faultMode })}>Fail {machine.id.split("-")[0]}</button>
          </div>
          {m.running && <p className="mc-muted">Operator actions are locked while the agent runs.</p>}
        </aside>
      )}
    </div>
  );

  const intelView = (
    <IntelNetwork intel={intel} events={events} selected={node} onSelect={setNode} paused={paused} live={!!session} onOpenForge={() => setForgeOpen(true)} />
  );

  const stage = !m.envId ? (
    <section className="mc-launch" aria-label="Launch a scenario">
      <h2>Launch the plant and the agent</h2>
      <p>
        Starts an isolated FactorySim plant (live + staging) and a separate agent environment ({AGENT_MODEL}).
        The agent only reaches the plant over its public API. Open the plant app on port 3200 to see it independently.
      </p>
      <div className="mc-provider" role="radiogroup" aria-label="Model provider">
        {(m.providers.length ? m.providers : [{ id: "local" as const, label: "Local GPU", detail: "llama.cpp on this machine", available: true }]).map((p) => (
          <button key={p.id} role="radio" aria-checked={m.provider === p.id} disabled={!p.available || !!m.busy}
                  className={m.provider === p.id ? "on" : ""} onClick={() => m.setProvider(p.id)}
                  title={p.available ? p.detail : "Add BASETEN_API_KEY to .env, then restart the Control API"}>
            <strong>{p.label}</strong><small>{p.detail}</small>
          </button>
        ))}
      </div>
      {m.provider === "baseten" && (
        <p className="mc-provider-note">Prompts leave this machine: the agent&apos;s LLM calls go through a key-holding gateway container to Baseten. The agent itself still has no internet and never sees the key.</p>
      )}
      {m.busy && <b className="mc-pill info">{m.busy}…</b>}
      <div className="mc-launch-grid">
        {m.objectives.map((o) => (
          <button key={o.id} disabled={!!m.busy} onClick={() => void m.launch(o)}>
            <strong>{o.title}</strong><span>{o.level} · {o.kind} · {scenarioLabel(o)}</span><small>{o.task}</small>
          </button>
        ))}
        <button disabled={!!m.busy} onClick={() => void m.launch(null)}>
          <strong>Blank plant</strong><span>nominal · inject your own faults</span><small>Start without a fault, then fail a machine yourself.</small>
        </button>
      </div>
    </section>
  ) : !snapshot ? (
    <div className="mc-loading">Connecting to the FactorySim twin…</div>
  ) : layout === "split" && presenting ? (
    <div className="mc-split">{factoryView}{intelView}</div>
  ) : (presenting ? layout === "intel" : view === "intel") ? intelView : factoryView;

  const showSummary = (presenting && summaryOpen) && beat === "resolved";

  return (
    <div className={`mc-root${presenting ? " presenting" : ""}${paused ? " paused" : ""}`}>
      {!presenting && (
        <header className="mc-top">
          <div className="mc-brand"><b>FORGE</b><span>Mission Control</span></div>
          <div className="mc-seg" role="tablist" aria-label="View">
            <button role="tab" aria-selected={view === "factory"} onClick={() => setView("factory")}>Factory</button>
            <button role="tab" aria-selected={view === "intel"} onClick={() => setView("intel")}>Intelligence</button>
          </div>
          <div className="mc-top-actions">
            <button className="mc-btn" onClick={() => setForgeOpen((o) => !o)} disabled={!m.envId}>Tool Forge{forge.length ? ` (${forge.length})` : ""}</button>
            <button className="mc-btn" disabled={!m.envId || m.running} onClick={() => (m.preview ? m.stopPreview() : m.startPreview())}>{m.preview ? "Stop preview" : "Preview run"}</button>
            <button className="mc-btn primary" disabled={!m.envId} onClick={enterPresent}>Presentation</button>
            <a className="mc-link" href="http://localhost:3200" target="_blank" rel="noreferrer" title="FactorySim plant operations: a separate application">Plant app ↗</a>
            <Link className="mc-link" href="/factory">Classic</Link>
          </div>
          <span className="mc-pill ghost">{m.env?.agent ? `${m.env.agent.provider === "baseten" ? "Baseten cloud" : m.env.agent.model} · ${m.env.agent.config}` : "no environment"}</span>
        </header>
      )}

      {(m.preview || (presenting && m.preview)) && (
        <div className="mc-preview-banner" role="note">PREVIEW · scripted synthetic events for rehearsal. Nothing here was executed by the agent or on the plant.</div>
      )}
      {m.error && <div role="alert" className="mc-alert">{m.error}</div>}

      {mt && (
        <section className="mc-kpis" aria-label="Plant metrics">
          <div><span>Status</span><b className={`mc-pill ${tone}`}>{mt.factory_status}</b></div>
          <div><span>Throughput</span><b>{mt.throughput_upm.toFixed(1)}<small> / {mt.baseline_throughput_upm.toFixed(1)} u/min</small></b></div>
          <div><span>Machines</span><b>{mt.active_machines}/{mt.total_machines}{mt.failed_machines > 0 && <small className="bad"> · {mt.failed_machines} offline</small>}</b></div>
          <div><span>Queued / blocked</span><b>{mt.queued_batches}<small className={mt.blocked_batches ? "bad" : ""}> / {mt.blocked_batches}</small></b></div>
          <div><span>Energy</span><b>{mt.total_power_kw.toFixed(1)}<small> / {mt.energy_budget_kw} kW</small></b></div>
          <div><span>Output</span><b>{mt.completed_units}<small> units · QC {mt.qc_pass_rate_pct.toFixed(0)}%</small></b></div>
        </section>
      )}

      <div className="mc-body">
        <main className="mc-stage">
          {stage}
          {presenting && m.envId && <BeatCaption beat={beat} snapshot={snapshot} preview={m.preview} />}
          {beat === "incident" && presenting && <div className="mc-incident" aria-hidden="true" />}
          {forgeOpen && m.envId && (
            <div className="mc-forge-wrap"><ToolForge tools={forge} preview={m.preview} paused={paused} onClose={() => setForgeOpen(false)} /></div>
          )}
          {showSummary && <Summary before={m.before} after={snapshot?.metrics ?? null} intel={intel} result={m.result} preview={m.preview} onClose={() => setSummaryOpen(false)} />}
        </main>

        {!presenting && (
          <aside className="mc-side glass" aria-label="Chat and activity">
            <div className="mc-side-head">
              <span className={`mc-orb${running ? " busy" : ""}`} aria-hidden="true" />
              <div className="mc-side-title"><h2>FORGE</h2><span>{running ? "Working on it…" : session ? "Run finished" : "Autonomous plant operator"}</span></div>
              {session && <b className={`mc-pill ${running ? "info" : session.status === "VERIFIED" ? "ok" : "bad"}`}>{running ? "RUNNING" : session.status}</b>}
            </div>
            {m.envId && (
              <div className="mc-chips">
                {recommended && <button className="primary" disabled={!m.canRun} onClick={() => void m.runObjective(recommended.id, `Run: ${recommended.title}`)}>▶ {recommended.title}</button>}
                {m.objectives.filter((o) => o !== recommended).map((o) => (
                  <button key={o.id} disabled={!m.canRun} onClick={() => void m.runObjective(o.id, `Run: ${o.title}`)}>{o.title}</button>
                ))}
              </div>
            )}
            <div className="mc-feed">
              {m.messages.length === 0 && feed.length === 0 && (
                <div className="mc-msg bot"><span className="mc-orb sm" aria-hidden="true" /><p>Tell me what is wrong with the plant, or ask a question. I read the docs, build any tool I am missing, test it in a sandbox, and act. Watch it in the Factory or Intelligence view.</p></div>
              )}
              {m.messages.map((t) => (
                <div key={t.id} className={`mc-msg ${t.role === "user" ? "me" : "bot"}`}>
                  {t.role !== "user" && <span className="mc-orb sm" aria-hidden="true" />}
                  <div><p>{t.text}</p>
                  {t.choices && <div className="mc-chips">{t.choices.map((c) => <button key={c.id} disabled={!m.canRun} onClick={() => void m.runObjective(c.id, `Run: ${c.title}`)}>{c.title}</button>)}</div>}</div>
                </div>
              ))}
              {feed.length > 0 && (
                <details className="mc-steps" open>
                  <summary>Agent activity <b>{feed.length}</b></summary>
                  <ol className="mc-activity">
                    {feed.map((e) => {
                      const d = describeEvent(e);
                      const forgey = e.type.startsWith("tool.") && e.type !== "tool.called" && e.type !== "tool.result";
                      return (
                        <li key={e.seq} className={e.type.replace(".", "-")} onClick={forgey ? () => setForgeOpen(true) : undefined}>
                          <strong>{d.title}</strong><span>{d.detail}</span>
                        </li>
                      );
                    })}
                  </ol>
                </details>
              )}
              {running && <div className="mc-typing" aria-label="FORGE is working"><i /><i /><i /></div>}
              {session?.status === "ERROR" && <p className="mc-note bad">{session.error ?? "The session failed."}</p>}
              <div ref={feedEnd} />
            </div>
            <form className="mc-input" onSubmit={(e) => { e.preventDefault(); void m.sendChat(input); setInput(""); }}>
              <input value={input} disabled={!m.canRun} onChange={(e) => setInput(e.target.value)} placeholder={m.canRun ? "Message FORGE…" : running ? "FORGE is working…" : "Launch a scenario first"} aria-label="Message FORGE" />
              <button disabled={!input.trim() || !m.canRun} aria-label="Send">
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
              </button>
            </form>
            {m.envId && (
              <div className="mc-side-foot">
                <button disabled={m.locked && !m.preview} onClick={m.resetRun}>Reset scenario</button>
                <button disabled={m.locked} onClick={() => void m.teardown()}>Tear down</button>
              </div>
            )}
          </aside>
        )}
      </div>

      {presenting && (
        <nav className="mc-present-bar" aria-label="Presentation controls">
          <button className="mc-btn" onClick={() => pickLayout("factory")} aria-pressed={layout === "factory"}>Factory</button>
          <button className="mc-btn" onClick={() => pickLayout("split")} aria-pressed={layout === "split"}>Split</button>
          <button className="mc-btn" onClick={() => pickLayout("intel")} aria-pressed={layout === "intel"}>Intelligence</button>
          <button className="mc-btn" onClick={() => setForgeOpen((o) => !o)} aria-pressed={forgeOpen}>Forge</button>
          <span className="mc-sep" />
          {m.canRun && recommended && <button className="mc-btn primary" onClick={() => void m.runObjective(recommended.id, `Run: ${recommended.title}`)}>▶ Recover the line</button>}
          {!session && m.envId && <button className="mc-btn" onClick={m.startPreview}>Preview run</button>}
          {beat === "resolved" && <button className="mc-btn" onClick={() => setSummaryOpen(true)}>Summary</button>}
          <span className="mc-sep" />
          <button className="mc-btn" onClick={() => setPaused((p) => !p)} aria-pressed={paused}>{paused ? "Resume" : "Pause"}</button>
          <button className="mc-btn" onClick={() => setSound((s) => !s)} aria-pressed={sound}>Sound {sound ? "on" : "off"}</button>
          <button className="mc-btn" onClick={() => { m.resetRun(); setSummaryOpen(false); }} disabled={m.running && !m.preview}>Reset</button>
          <button className="mc-btn danger" onClick={exitPresent}>Exit</button>
        </nav>
      )}
    </div>
  );
}
