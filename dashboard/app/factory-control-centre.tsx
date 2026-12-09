"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  ChatReply,
  EnvStatus,
  FactorySnapshot,
  FactoryToolsResponse,
  ObjectiveEntry,
  SessionEvent,
  SessionInfo,
  SessionResult,
} from "./factory-types";
import { displaySnapshot, isTwinPayload } from "./factory-twin";
import type { TwinPayload } from "./factory-twin";
import IsometricFactory from "./isometric-factory";

type ChatTurn = { id: string; role: "user" | "assistant"; text: string; choices?: ChatReply["objectives"] };

const AGENT_MODEL = "builder-small"; // Qwen3.5 4B Q3_K_M (config/models.yaml)
const FAULT_MODES = ["overheat", "jam", "power_fault"] as const;
const ARCH_NODES = [
  { id: "orchestrator", label: "Lead agent", sub: "Phase state machine" },
  { id: "telemetry_probe", label: "API probe", sub: "Read-only GET on the live plant" },
  { id: "rag_hybrid", label: "Hybrid RAG", sub: "BM25 + embeddings over the docs" },
  { id: "subagents", label: "Subagents", sub: "Researcher, builder, tester" },
  { id: "tool_builder", label: "Tool Builder", sub: "Slots, static checks" },
  { id: "sandbox_tester", label: "Sandbox on staging", sub: "Tests and repair" },
  { id: "mcp_registry", label: "Registry", sub: "Versioned, tested tools" },
  { id: "live_execution", label: "Live execution", sub: "Registered tool on the plant" },
  { id: "independent_verifier", label: "Hidden verifier", sub: "Deterministic, LLM-free" },
];

async function apiJson<T>(path: string, body?: unknown, method = body !== undefined ? "POST" : "GET"): Promise<T> {
  const res = await fetch("/control" + path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data?.detail?.[0]?.msg || data?.detail || data?.error?.message || `Request failed (${res.status})`);
  }
  return data;
}

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : value == null ? fallback : JSON.stringify(value);
}

function describeEvent(ev: SessionEvent): { title: string; detail: string } {
  const p = ev.payload || {};
  switch (ev.type) {
    case "session.started":
      return { title: "Session started", detail: str(p.objective_id) };
    case "phase.changed":
      return { title: `Phase: ${str(p.next, ev.phase ?? "")}`, detail: str(p.reason) };
    case "api.probe":
      return { title: "Probing the plant API (GET)", detail: `${str(p.path)} -> ${str(p.status)}` };
    case "docs.retrieved": {
      const ids = Array.isArray(p.chunk_ids) ? (p.chunk_ids as string[]) : [];
      return { title: "Reading the docs (RAG)", detail: ids.join(", ") };
    }
    case "subagent.spawned":
      return { title: `Subagent started: ${ev.agent_id}`, detail: `${str(p.archetype)} · ${str(p.scope)}` };
    case "subagent.completed":
      return { title: `Subagent finished: ${ev.agent_id}`, detail: p.partial ? "partial" : "completed" };
    case "tool.spec_written":
      return { title: "Tool specification written", detail: str(p.tool_name ?? p.tool) };
    case "tool.code_written":
      return { title: `Code written: slot ${str(p.slot)}`, detail: `${str(p.tool)}@${str(p.version)}` };
    case "tool.static_check":
      return { title: "Static checks", detail: p.ok ? "passed" : `findings: ${Array.isArray(p.findings) ? p.findings.length : 0}` };
    case "tool.tests_written":
      return { title: "Tests written", detail: `${Array.isArray(p.cases) ? p.cases.length : 0} cases` };
    case "tool.test_run":
      return { title: "Sandbox tests on staging", detail: `${str(p.passed_count, "0")}/${str(p.total, "0")} passed` };
    case "tool.diagnosis":
      return { title: "Failure diagnosed", detail: str(p.diagnosis ?? p.summary) };
    case "tool.repair":
      return { title: "Repair", detail: `${str(p.previous_version)} -> ${str(p.version)} (slot ${str(p.slot)})` };
    case "tool.registered":
      return { title: "Tool registered", detail: `${str(p.tool)}@${str(p.version)}` };
    case "tool.called":
      return { title: "Executing on the live plant", detail: `${str(p.tool)}@${str(p.version)}` };
    case "tool.result":
      return { title: "Tool result", detail: p.ok ? "ok" : `error ${str((p.error as Record<string, unknown> | undefined)?.code)}` };
    case "run.submitted":
      return { title: "Run submitted", detail: "" };
    case "run.gave_up":
      return { title: "Run gave up", detail: str(p.reason) };
    case "verifier.result":
      return { title: "Hidden verifier", detail: p.success ? "PASS" : "FAIL" };
    default:
      return { title: ev.type, detail: ev.phase ?? "" };
  }
}

function scenarioLabel(entry: ObjectiveEntry): string {
  const fault = entry.scenario?.find((s) => s.action === "fault");
  return fault ? `${str(fault.machine_id)} ${str(fault.mode)}` : "nominal plant";
}

export default function FactoryControlCentre() {
  const [env, setEnv] = useState<EnvStatus | null>(null);
  const [objectives, setObjectives] = useState<ObjectiveEntry[]>([]);
  const [base, setBase] = useState<FactorySnapshot | null>(null);
  const [twin, setTwin] = useState<TwinPayload | null>(null);
  const [selectedMachineId, setSelectedMachineId] = useState<string>("M2-REFLOW-A");
  const [faultMode, setFaultMode] = useState<(typeof FAULT_MODES)[number]>("overheat");
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [result, setResult] = useState<SessionResult | null>(null);
  const [toolsData, setToolsData] = useState<FactoryToolsResponse | null>(null);
  const [bottomTab, setBottomTab] = useState<"architecture" | "registry" | "evaluation">("architecture");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  const envId = env && (env.state === "AGENT_READY" || env.state === "RUNNING" || env.state === "SUBMITTED" || env.state === "VERIFIED") ? env.env_id : null;
  const running = session?.status === "RUNNING";
  const snapshot = useMemo(() => displaySnapshot(base, twin), [base, twin]);

  useEffect(() => {
    apiJson<ObjectiveEntry[]>("/apps/factorysim/objectives").then(setObjectives).catch(() => {
      setError("Control API offline. Start `uv run python -m experiments.control` (add --replay-demo for recorded runs).");
    });
    // Resume the latest FactorySim environment of this Control API, if any.
    apiJson<EnvStatus[]>("/environments")
      .then((all) => {
        const mine = all.filter((e) => e.app.app === "factorysim" && e.state !== "TORN_DOWN" && e.state !== "ERROR");
        if (mine.length) setEnv(mine[mine.length - 1]);
      })
      .catch(() => {});
  }, []);

  const refreshTools = useCallback((id: string) => {
    apiJson<FactoryToolsResponse>(`/factory/${id}/tools`).then(setToolsData).catch(() => {});
  }, []);

  // Live twin: SSE stream with a deterministic polling guard in case a proxy buffers it.
  useEffect(() => {
    if (!envId) return;
    let closed = false;
    let lastEventAt = 0;
    const syncState = () =>
      apiJson<FactorySnapshot>(`/factory/${envId}/state`)
        .then((snap) => {
          if (!closed) {
            setBase(snap);
            setError("");
          }
        })
        .catch(() => {
          if (!closed) setError("Plant unreachable. Is the environment still running?");
        });
    void syncState();
    refreshTools(envId);
    const source = new EventSource(`/control/factory/${envId}/stream`);
    source.onmessage = (msg) => {
      try {
        setBase(JSON.parse(msg.data) as FactorySnapshot);
        lastEventAt = Date.now();
        setError("");
      } catch {
        // ignore keepalives
      }
    };
    const fallbackPoll = setInterval(() => {
      if (Date.now() - lastEventAt > 1200) void syncState();
    }, 850);
    return () => {
      closed = true;
      clearInterval(fallbackPoll);
      source.close();
    };
  }, [envId, refreshTools]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, events]);

  // Follow the session's real event stream.
  const sessionId = session?.session_id;
  useEffect(() => {
    if (!sessionId || !envId) return;
    const es = new EventSource(`/control/sessions/${sessionId}/events`);
    es.onmessage = (msg) => {
      try {
        const ev: SessionEvent = JSON.parse(msg.data);
        if (ev.type === "env.twin") {
          if (isTwinPayload(ev.payload)) setTwin(ev.payload);
          return;
        }
        setEvents((prev) => (prev.some((e) => e.seq === ev.seq) ? prev : [...prev, ev]));
      } catch {
        // ignore
      }
    };
    es.addEventListener("finished", (msg) => {
      es.close();
      const done: SessionInfo = JSON.parse((msg as MessageEvent).data);
      setSession(done);
      if (done.status === "VERIFIED") {
        apiJson<SessionResult>(`/sessions/${done.session_id}/result`).then(setResult).catch(() => {});
      }
      refreshTools(envId);
      refreshEnv(envId);
    });
    es.onerror = () => es.close();
    return () => es.close();
  }, [sessionId, envId, refreshTools]);

  async function runAction(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Operation failed");
    } finally {
      setBusy("");
    }
  }

  async function launchScenario(entry: ObjectiveEntry | null) {
    await runAction("Launching the plant and the agent", async () => {
      const app = await apiJson<EnvStatus>("/environments", { app: "factorysim", seed: 42, scenario: entry?.scenario ?? [] });
      const ready = await apiJson<EnvStatus>(`/environments/${app.env_id}/agent`, { model: AGENT_MODEL, config: "FSD-S" });
      setEnv(ready);
      setBase(null);
      setTwin(null);
      setSession(null);
      setEvents([]);
      setResult(null);
      setMessages([]);
    });
  }

  async function teardown() {
    if (!env) return;
    await runAction("Tearing down", async () => {
      await apiJson(`/environments/${env.env_id}`, undefined, "DELETE");
      setEnv(null);
      setBase(null);
      setTwin(null);
      setSession(null);
      setEvents([]);
      setResult(null);
      setToolsData(null);
    });
  }

  function refreshEnv(id: string) {
    apiJson<EnvStatus>(`/environments/${id}`).then(setEnv).catch(() => {});
  }

  function beginSession(info: SessionInfo) {
    refreshEnv(info.env_id);
    setSession(info);
    setEvents([]);
    setResult(null);
    setTwin(null);
  }

  async function runObjective(objectiveId: string, label: string) {
    if (!envId) return;
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text: label }]);
    await runAction("Starting session", async () => {
      beginSession(await apiJson<SessionInfo>("/sessions", { env_id: envId, objective_id: objectiveId }));
    });
  }

  async function sendChat(text: string) {
    const trimmed = text.trim();
    if (!trimmed || !canRun || !envId) return;
    setInput("");
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text: trimmed }]);
    await runAction("Reading the request", async () => {
      const reply = await apiJson<ChatReply>(`/factory/${envId}/chat`, { message: trimmed });
      if (reply.matched && reply.session) {
        const title = objectives.find((o) => o.id === reply.matched)?.title ?? reply.matched;
        setMessages((prev) => [...prev, { id: `a-${Date.now()}`, role: "assistant", text: `Starting objective: ${title}` }]);
        beginSession(reply.session);
      } else {
        setMessages((prev) => [
          ...prev,
          { id: `a-${Date.now()}`, role: "assistant", text: "I could not map that to one objective. Pick one:", choices: reply.objectives },
        ]);
      }
    });
  }

  const selectedMachine = snapshot?.machines.find((m) => m.id === selectedMachineId) ?? snapshot?.machines[0] ?? null;
  const verifier = result?.verifier ?? null;

  const activeComponents = useMemo(() => {
    const set = new Set<string>();
    for (const ev of events) {
      set.add("orchestrator");
      if (ev.type === "api.probe") set.add("telemetry_probe");
      if (ev.type === "docs.retrieved") set.add("rag_hybrid");
      if (ev.type === "subagent.spawned") set.add("subagents");
      if (ev.type.startsWith("tool.spec") || ev.type === "tool.code_written" || ev.type === "tool.static_check") set.add("tool_builder");
      if (ev.type === "tool.test_run" || ev.type === "tool.repair") set.add("sandbox_tester");
      if (ev.type === "tool.registered") set.add("mcp_registry");
      if (ev.type === "tool.called") set.add("live_execution");
      if (ev.type === "verifier.result") set.add("independent_verifier");
    }
    return set;
  }, [events]);

  const timeline = events.filter((ev) => ev.type !== "llm.call");
  const statusTone =
    snapshot?.metrics.factory_status === "CRITICAL"
      ? "badge-danger"
      : snapshot?.metrics.factory_status === "DEGRADED"
        ? "badge-warn"
        : snapshot?.metrics.factory_status === "RECOVERED"
          ? "badge-accent"
          : "badge-ok";
  const energyPct = snapshot
    ? Math.min(100, Math.round((snapshot.metrics.total_power_kw / snapshot.metrics.energy_budget_kw) * 100))
    : 0;
  const locked = !!busy || running;
  const canRun = !locked && env?.state === "AGENT_READY"; // one session per environment: every trial starts fresh

  return (
    <div className="fcc-shell">
      <header className="fcc-topbar">
        <div className="fcc-brand-wrap">
          <span className="fcc-brand">FORGE</span>
          <span className="fcc-sep" />
          <span className="fcc-title">Factory Control Centre</span>
          <span className="fcc-plant-tag">Kestrel Electronics · Plant 2</span>
        </div>
        <nav className="fcc-nav" aria-label="Workspace views">
          <Link href="/" className="fcc-nav-active">Control Centre</Link>
          <Link href="/operator">ShopSim Operator</Link>
          <Link href="/replay">Fixture Replay</Link>
        </nav>
        <div className="fcc-mode-pill" title="Agent model of this environment">
          {env?.agent ? `Agent · ${env.agent.model} · ${env.agent.config}` : "No environment"}
        </div>
      </header>

      {error && <div role="alert" className="fcc-alert">{error}</div>}

      {!envId ? (
        <section className="fcc-panel fcc-launch" aria-label="Launch a scenario">
          <div className="fcc-panel-head">
            <div>
              <h2>Launch a scenario</h2>
              <p>
                Starts an isolated FactorySim plant (live + staging) and the agent environment ({AGENT_MODEL}). Every
                session then runs for real: research, spec, build, sandbox tests, repair, execute, verify.
              </p>
            </div>
            {busy && <span className="kpi-badge badge-accent">{busy}</span>}
          </div>
          <div className="launch-grid">
            {objectives.map((o) => (
              <button key={o.id} className="launch-card" disabled={!!busy} onClick={() => void launchScenario(o)}>
                <strong>{o.title}</strong>
                <span>{o.level} · {o.kind} · {scenarioLabel(o)}</span>
                <small>{o.task}</small>
              </button>
            ))}
            <button className="launch-card" disabled={!!busy} onClick={() => void launchScenario(null)}>
              <strong>Blank plant</strong>
              <span>nominal · inject your own faults</span>
              <small>Start without a fault, then use the fault picker.</small>
            </button>
          </div>
          {env && env.state === "ERROR" && <p className="fcc-fault-note">{env.error}</p>}
        </section>
      ) : (
        <>
          <section className="fcc-kpi-strip" aria-label="Plant telemetry metrics">
            <div className="kpi-card">
              <span className="kpi-label">Factory status</span>
              <strong className={`kpi-badge ${statusTone}`}>{snapshot?.metrics.factory_status ?? "CONNECTING"}</strong>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Throughput</span>
              <strong>
                {snapshot ? snapshot.metrics.throughput_upm.toFixed(1) : "—"}
                <small> / {snapshot ? snapshot.metrics.baseline_throughput_upm.toFixed(1) : "—"} u/min</small>
              </strong>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Active machines</span>
              <strong>
                {snapshot ? `${snapshot.metrics.active_machines}/${snapshot.metrics.total_machines}` : "—"}
                {snapshot && snapshot.metrics.failed_machines > 0 && (
                  <small className="text-danger"> · {snapshot.metrics.failed_machines} offline</small>
                )}
              </strong>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Queued / Blocked</span>
              <strong>
                {snapshot ? snapshot.metrics.queued_batches : "—"} queued
                {snapshot && snapshot.metrics.blocked_batches > 0 && (
                  <small className="text-danger"> · {snapshot.metrics.blocked_batches} blocked</small>
                )}
              </strong>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Energy draw ({energyPct}%)</span>
              <strong>
                {snapshot ? snapshot.metrics.total_power_kw.toFixed(1) : "—"}
                <small> / {snapshot?.metrics.energy_budget_kw ?? 34} kW</small>
              </strong>
              <div className="kpi-bar">
                <span style={{ width: `${energyPct}%`, background: energyPct > 95 ? "#dc2626" : "#2563eb" }} />
              </div>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">QC pass · Output</span>
              <strong>
                {snapshot ? `${snapshot.metrics.qc_pass_rate_pct.toFixed(1)}%` : "—"}
                <small> · {snapshot?.metrics.completed_units ?? 0} units</small>
              </strong>
            </div>
          </section>

          <main className="fcc-main-grid">
            <section className="fcc-left-col">
              <div className="fcc-panel">
                <div className="fcc-panel-head">
                  <div>
                    <h2>2.5D Digital Twin Floor</h2>
                    <p>
                      Env {envId} · Tick #{snapshot?.tick ?? 0} · {running ? "session running: operator actions locked" : "operator actions on the live plant"}
                    </p>
                  </div>
                  <div className="fcc-toolbar">
                    <button
                      className="btn-primary"
                      disabled={!base || locked}
                      onClick={() => void runAction("Toggling the clock", async () => {
                        setBase(await apiJson<FactorySnapshot>(`/factory/${envId}/clock`, { running: !base!.running }));
                      })}
                    >
                      {base?.running ? "Pause" : "Run clock"}
                    </button>
                    <select
                      aria-label="Clock speed"
                      value={base?.speed_multiplier ?? 1}
                      disabled={!base || locked}
                      onChange={(e) => void runAction("Updating speed", async () => {
                        setBase(await apiJson<FactorySnapshot>(`/factory/${envId}/clock`, { speed: Number(e.target.value) }));
                      })}
                    >
                      <option value={0.5}>0.5x</option>
                      <option value={1}>1x</option>
                      <option value={2}>2x</option>
                      <option value={4}>4x</option>
                    </select>
                    <select aria-label="Fault machine" value={selectedMachineId} onChange={(e) => setSelectedMachineId(e.target.value)} disabled={!base || locked}>
                      {(base?.machines ?? []).map((m) => (
                        <option key={m.id} value={m.id}>{m.id}</option>
                      ))}
                    </select>
                    <select aria-label="Fault mode" value={faultMode} onChange={(e) => setFaultMode(e.target.value as (typeof FAULT_MODES)[number])} disabled={!base || locked}>
                      {FAULT_MODES.map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                    <button
                      className="btn-danger"
                      disabled={!base || locked}
                      onClick={() => void runAction("Injecting the fault", async () => {
                        setBase(await apiJson<FactorySnapshot>(`/factory/${envId}/fault`, { machine_id: selectedMachineId, mode: faultMode }));
                      })}
                    >
                      Inject fault
                    </button>
                    <button
                      disabled={!base || locked}
                      onClick={() => void runAction("Resetting the plant", async () => {
                        setBase(await apiJson<FactorySnapshot>(`/factory/${envId}/reset`, {}));
                        setTwin(null);
                      })}
                    >
                      Reset
                    </button>
                    <button disabled={locked} onClick={() => void teardown()}>Tear down</button>
                  </div>
                </div>
                {snapshot ? (
                  <IsometricFactory snapshot={snapshot} selectedMachineId={selectedMachineId} onSelectMachine={setSelectedMachineId} />
                ) : (
                  <div className="fcc-loading">Connecting to the FactorySim twin…</div>
                )}
              </div>

              <div className="fcc-sub-grid">
                <section className="fcc-panel">
                  <div className="fcc-panel-head">
                    <div>
                      <h2>Machine Telemetry · {selectedMachine?.id ?? "—"}</h2>
                      <p>{selectedMachine?.name} · {selectedMachine?.role}</p>
                    </div>
                    {selectedMachine && (
                      <span className={`kpi-badge ${selectedMachine.status === "FAILED" ? "badge-danger" : selectedMachine.status === "OVERLOADED" ? "badge-warn" : "badge-ok"}`}>
                        {selectedMachine.status}
                      </span>
                    )}
                  </div>
                  {selectedMachine && (
                    <>
                      <dl className="fcc-telemetry-grid">
                        <div><dt>Temperature</dt><dd className={selectedMachine.temperature_c > selectedMachine.temp_limit_c ? "text-danger" : ""}>{selectedMachine.temperature_c.toFixed(1)}°C / {selectedMachine.temp_limit_c}°C</dd></div>
                        <div><dt>Vibration</dt><dd>{selectedMachine.vibration_mm_s.toFixed(2)} mm/s</dd></div>
                        <div><dt>Power draw</dt><dd>{selectedMachine.power_kw.toFixed(1)} kW</dd></div>
                        <div><dt>WIP / Queue</dt><dd>{selectedMachine.active_batches.length}/{selectedMachine.max_wip} active · {selectedMachine.queue.length}/{selectedMachine.max_queue} queued</dd></div>
                        <div><dt>Compatible SKUs</dt><dd>{selectedMachine.compatible_skus.join(", ")}</dd></div>
                        <div><dt>Processed</dt><dd>{selectedMachine.processed_batches} batches</dd></div>
                      </dl>
                      {selectedMachine.failure_reason && <p className="fcc-fault-note">{selectedMachine.failure_reason}</p>}
                    </>
                  )}
                </section>

                <section className="fcc-panel">
                  <div className="fcc-panel-head">
                    <div>
                      <h2>Inventory & Plant Alarms</h2>
                      <p>WIP {snapshot?.inventory.wip_batches ?? 0} batches ({snapshot?.inventory.wip_units ?? 0} u) · Scrapped {snapshot?.inventory.scrapped_units ?? 0} u</p>
                    </div>
                  </div>
                  {snapshot && (
                    <div className="fcc-inv-row">
                      {Object.entries(snapshot.inventory.finished_units).map(([sku, qty]) => (
                        <div key={sku} className="inv-chip"><span>{sku}</span><strong>{qty} finished</strong></div>
                      ))}
                    </div>
                  )}
                  <ul className="fcc-alarms">
                    {snapshot?.alarms.length ? snapshot.alarms.slice(0, 5).map((alarm) => (
                      <li key={alarm.id} className={`alarm-${alarm.severity.toLowerCase()}`}>
                        <strong>{alarm.code}</strong>
                        <span>{alarm.message}</span>
                        <small>t={alarm.tick}</small>
                      </li>
                    )) : <li className="alarm-empty">No active plant alarms. Nominal operation.</li>}
                  </ul>
                </section>
              </div>
            </section>

            <aside className="fcc-right-col fcc-panel">
              <div className="fcc-panel-head">
                <div>
                  <h2>FORGE Autonomous Operator</h2>
                  <p>Each request runs a real session: the agent learns the plant from its docs and builds its own tool</p>
                </div>
                {session && <span className={`kpi-badge ${running ? "badge-accent" : session.status === "VERIFIED" ? "badge-ok" : "badge-danger"}`}>{session.status}</span>}
              </div>

              {env && env.state !== "AGENT_READY" && !running && (
                <p className="fcc-fault-note">
                  This environment has served its session. Tear it down and launch a fresh scenario for the next run.
                </p>
              )}
              <div className="fcc-prompts">
                {objectives.map((o) => (
                  <button key={o.id} disabled={!canRun} onClick={() => void runObjective(o.id, `Run: ${o.title}`)}>
                    {o.kind === "action" ? "Act" : "Ask"} · {o.title}
                  </button>
                ))}
              </div>

              <div className="fcc-chat-thread">
                {messages.length === 0 && (
                  <div className="fcc-chat-empty">
                    Describe the situation (for example <strong>M2 overheated, recover the line</strong> or <strong>which machine is offline?</strong>)
                    or pick an objective above. The timeline below is the real event log of the run.
                  </div>
                )}
                {messages.map((msg) => (
                  <div key={msg.id} className={`chat-bubble chat-${msg.role}`}>
                    <div className="chat-meta"><strong>{msg.role === "user" ? "Operator" : "FORGE"}</strong></div>
                    <p>{msg.text}</p>
                    {msg.choices && (
                      <div className="fcc-prompts">
                        {msg.choices.map((c) => (
                          <button key={c.id} disabled={!canRun} onClick={() => void runObjective(c.id, `Run: ${c.title}`)}>{c.title}</button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}

                {timeline.length > 0 && (
                  <div className="fcc-trace-box">
                    <h3>Session timeline ({timeline.length} events)</h3>
                    <ol className="fcc-trace-list">
                      {timeline.map((ev) => {
                        const info = describeEvent(ev);
                        return (
                          <li key={ev.seq} className={`trace-item trace-${ev.type.replace(".", "-")}`}>
                            <div>
                              <strong>{info.title}</strong>
                              <span>{info.detail}</span>
                            </div>
                            {["tool.code_written", "tool.test_run", "tool.spec_written", "docs.retrieved", "verifier.result"].includes(ev.type) && (
                              <details>
                                <summary>{ev.type === "tool.code_written" ? "Show code" : "Inspect payload"}</summary>
                                <pre>{ev.type === "tool.code_written" ? str(ev.payload.content) : JSON.stringify(ev.payload, null, 2)}</pre>
                              </details>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                  </div>
                )}
                {session?.status === "ERROR" && <p className="fcc-fault-note">{session.error ?? "The session failed."}</p>}
                {session?.status === "STOPPED" && <p className="fcc-fault-note">The session was stopped.</p>}
                <div ref={endRef} />
              </div>

              <form className="fcc-chat-form" onSubmit={(e) => { e.preventDefault(); void sendChat(input); }}>
                <input
                  type="text"
                  placeholder="Describe a problem or ask a question about the plant…"
                  value={input}
                  disabled={!canRun}
                  onChange={(e) => setInput(e.target.value)}
                />
                <button type="submit" className="btn-primary" disabled={!input.trim() || !canRun}>Send</button>
              </form>
            </aside>
          </main>

          <section className="fcc-bottom-section fcc-panel" aria-label="FORGE system inspection">
            <div className="fcc-tabs" role="tablist">
              <button role="tab" aria-selected={bottomTab === "architecture"} onClick={() => setBottomTab("architecture")}>
                Agent activity ({activeComponents.size}/{ARCH_NODES.length})
              </button>
              <button role="tab" aria-selected={bottomTab === "registry"} onClick={() => setBottomTab("registry")}>
                Registry & built tools ({toolsData?.generated.length ?? 0})
              </button>
              <button role="tab" aria-selected={bottomTab === "evaluation"} onClick={() => setBottomTab("evaluation")}>
                Verdict {verifier ? (verifier.success ? "· PASS" : "· FAIL") : ""}
              </button>
            </div>

            {bottomTab === "architecture" && (
              <div className="arch-grid">
                {ARCH_NODES.map((node) => {
                  const active = activeComponents.has(node.id);
                  return (
                    <div key={node.id} className={`arch-node ${active ? "arch-node-active" : ""}`}>
                      <div className="arch-dot" />
                      <div><strong>{node.label}</strong><span>{node.sub}</span></div>
                      <small>{active ? "ACTIVE" : "STANDBY"}</small>
                    </div>
                  );
                })}
              </div>
            )}

            {bottomTab === "registry" && (
              <div className="registry-grid">
                <div>
                  <h3>Tools built by the agent (session registry)</h3>
                  {toolsData?.generated.length ? (
                    toolsData.generated.map((tool) => (
                      <div key={tool.name} className="gen-tool-card">
                        <h4>{tool.name}</h4>
                        {tool.revisions.map((rev) => (
                          <details key={rev.version} open>
                            <summary>
                              v{rev.version} · {rev.lifecycle} · {rev.passed_count}/{rev.total} tests passed · {rev.model}
                            </summary>
                            {Object.entries(rev.slots).map(([slot, code]) => (
                              <div key={slot}>
                                <small>slot {slot}</small>
                                <pre className="code-preview">{code}</pre>
                              </div>
                            ))}
                          </details>
                        ))}
                      </div>
                    ))
                  ) : (
                    <p className="muted-note">No tools yet. Run an action objective: the agent builds, tests and registers its own tool.</p>
                  )}
                </div>
              </div>
            )}

            {bottomTab === "evaluation" && (
              <div className="eval-grid">
                {verifier ? (
                  <>
                    <div className="eval-card">
                      <h3>Hidden verifier: {verifier.success ? "PASSED" : "FAILED"}{verifier.score !== undefined ? ` (score ${verifier.score})` : ""}</h3>
                      <ul className="check-list">
                        {(verifier.checks ?? []).map((c) => (
                          <li key={c.name} className={c.passed ? "check-pass" : "check-fail"}>
                            <span>{c.passed ? "PASS" : "FAIL"}</span>
                            <strong>{c.name}</strong>
                            {c.detail && <small>{c.detail}</small>}
                          </li>
                        ))}
                      </ul>
                    </div>
                    <div className="eval-card">
                      <h3>Run metrics</h3>
                      <dl className="fcc-telemetry-grid">
                        <div><dt>Outcome</dt><dd>{result?.outcome}</dd></div>
                        <div><dt>Answer</dt><dd>{result?.answer == null ? "—" : JSON.stringify(result.answer)}</dd></div>
                        <div><dt>Lead steps</dt><dd>{result?.metrics.steps}</dd></div>
                        <div><dt>Generated tokens</dt><dd>{result?.metrics.generated_tokens}</dd></div>
                        <div><dt>Repairs</dt><dd>{result?.metrics.repairs}</dd></div>
                        <div><dt>Subagents</dt><dd>{result?.metrics.subagents}</dd></div>
                      </dl>
                    </div>
                  </>
                ) : (
                  <p className="muted-note">The verdict appears here when a session finishes. The verifier is deterministic and never shown to the agent.</p>
                )}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
