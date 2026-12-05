"use client";

import Link from "next/link";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  ChatEvent,
  ChatSessionState,
  FactorySnapshot,
  FactoryToolsResponse,
} from "./factory-types";
import IsometricFactory from "./isometric-factory";

type ChatTurn = {
  id: string;
  role: "user" | "assistant";
  text: string;
  mode?: string;
  session?: ChatSessionState;
};

const QUICK_PROMPTS = [
  "What's happening in the factory?",
  "Recover production without exceeding machine capacity or compromising product quality.",
];

const ARCH_NODES = [
  { id: "orchestrator", label: "FORGE Orchestrator", sub: "Phase state machine" },
  { id: "telemetry_probe", label: "Telemetry Probe", sub: "Read-only GET sensor API" },
  { id: "rag_hybrid", label: "Hybrid RAG", sub: "BM25 + RRF docs index" },
  { id: "mcp_registry", label: "MCP Registry", sub: "Discovery & SQLite revisions" },
  { id: "subagents", label: "Subagent Workers", sub: "Researcher · Builder · Tester" },
  { id: "tool_builder", label: "Tool Builder", sub: "Template + AST/Ruff/Bandit" },
  { id: "sandbox_tester", label: "Staging Sandbox", sub: "Shadow twin validation" },
  { id: "decision_llm", label: "Local LLM", sub: "Qwen3.5-0.8B (Docker :8080)" },
  { id: "independent_verifier", label: "Independent Verifier", sub: "Constraint & quality check" },
  { id: "llm_judge", label: "LLM-as-a-Judge", sub: "Post-recovery audit" },
];

async function apiJson<T>(path: string, body?: unknown, method = body ? "POST" : "GET"): Promise<T> {
  const res = await fetch("/control" + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const data = await res.json();
  if (!res.ok) {
    const msg = data?.error?.message || data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data;
}

function describeEvent(ev: ChatEvent): { title: string; detail: string } {
  const p = ev.payload || {};
  switch (ev.type) {
    case "session.started":
      return { title: "Session initialised", detail: `Mode: ${String(p.mode ?? "starting")}` };
    case "api.probe":
      return {
        title: "Investigating machine telemetry",
        detail: `Status ${String(p.factory_status ?? "")} · Failed: ${(Array.isArray(p.failed_machines) && p.failed_machines.length ? p.failed_machines.join(", ") : "none")} · Blocked: ${String(p.blocked_batches ?? 0)}`,
      };
    case "docs.retrieved": {
      const ids = Array.isArray(p.chunk_ids) ? (p.chunk_ids as string[]) : [];
      return { title: "Retrieving documentation through RAG", detail: ids.join(", ") || "Matched SOP chunks" };
    }
    case "note.added":
      return {
        title: p.missing_capability ? "Discovering MCP tools · Missing capability" : "Discovering MCP tools",
        detail: p.missing_capability
          ? `Found 4 read-only tools; missing ${String(p.missing_capability)}`
          : `Inspected ${Array.isArray(p.builtin_tools) ? p.builtin_tools.length : 4} built-in tools`,
      };
    case "subagent.spawned":
      return { title: "Delegating specialised agent", detail: `${ev.agent_id} (${String(p.scope ?? p.archetype ?? "")})` };
    case "subagent.completed":
      return { title: "Subagent finished", detail: `${ev.agent_id} completed` };
    case "tool.spec_written":
      return { title: "Specifying MCP tool", detail: String(p.tool_name ?? "execute_safe_line_recovery") };
    case "tool.code_written":
      return { title: "Generating MCP tool code", detail: `${String(p.tool ?? "")}@${String(p.version ?? "0.1.0")} (${String(p.slot ?? "tool_body")})` };
    case "tool.static_check":
      return { title: "Running static safety checks", detail: p.ok ? "AST + Ruff + Bandit passed" : "Static findings detected" };
    case "tool.tests_written":
      return { title: "Authoring staging test suite", detail: `${Array.isArray(p.cases) ? p.cases.length : 4} behavioral assertions` };
    case "tool.test_run":
      return {
        title: "Running staging tests",
        detail: `${String(p.passed_count ?? 0)}/${String(p.total ?? 0)} passed on shadow factory`,
      };
    case "tool.repair":
      return { title: "Repairing tool", detail: `${String(p.previous_version ?? "")} → ${String(p.version ?? "")}` };
    case "tool.registered":
      return { title: "Registering tool in MCP Registry", detail: `${String(p.tool ?? "")}@${String(p.version ?? "")}` };
    case "tool.called":
      return { title: "Executing recovery", detail: `Calling ${String(p.tool ?? "")}@${String(p.version ?? "")} on live plant` };
    case "tool.result":
      return { title: "Recovery actions applied", detail: `Rerouted ${String(p.rerouted_batches ?? 0)} stranded batches` };
    case "llm.call":
      return { title: "Local LLM inference", detail: `Role: ${String(p.role ?? "agent")} (${String(p.model ?? "llm-builder")})` };
    case "verifier.result":
      return {
        title: "Evaluating and verifying outcome",
        detail: p.success
          ? `VERIFIED PASS · ${String(p.throughput_before ?? "")} → ${String(p.throughput_after ?? "")} u/min`
          : "VERIFIED FAIL · constraint violated",
      };
    case "run.submitted":
      return { title: "Run complete", detail: `Mode: ${String(p.mode ?? "")}` };
    default:
      return { title: ev.type, detail: ev.phase ?? "" };
  }
}

export default function FactoryControlCentre() {
  const [snapshot, setSnapshot] = useState<FactorySnapshot | null>(null);
  const [selectedMachineId, setSelectedMachineId] = useState<string>("M2-REFLOW-A");
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [activeSession, setActiveSession] = useState<ChatSessionState | null>(null);
  const [liveEvents, setLiveEvents] = useState<ChatEvent[]>([]);
  const [toolsData, setToolsData] = useState<FactoryToolsResponse | null>(null);
  const [bottomTab, setBottomTab] = useState<"architecture" | "registry" | "evaluation">("architecture");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  const refreshTools = useCallback(() => {
    apiJson<FactoryToolsResponse>("/factory/tools").then(setToolsData).catch(() => {});
  }, []);

  // Connect live SSE factory stream + deterministic polling guard if proxy buffers SSE
  useEffect(() => {
    let closed = false;
    let lastEventAt = 0;

    const syncState = () =>
      apiJson<FactorySnapshot>("/v1/factory/state")
        .then((snap) => {
          if (!closed) {
            setSnapshot(snap);
            setError("");
          }
        })
        .catch(() => {
          if (!closed) setError("Control API offline. Start `uv run python -m experiments.control`.");
        });

    void syncState();
    refreshTools();

    const source = new EventSource("/control/v1/factory/stream");
    source.onmessage = (msg) => {
      if (closed) return;
      try {
        const next: FactorySnapshot = JSON.parse(msg.data);
        lastEventAt = Date.now();
        setSnapshot(next);
        setError("");
      } catch {
        // ignore keepalives
      }
    };

    const fallbackPoll = setInterval(() => {
      if (Date.now() - lastEventAt > 1200) {
        void syncState();
      }
    }, 850);

    return () => {
      closed = true;
      clearInterval(fallbackPoll);
      source.close();
    };
  }, [refreshTools]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, liveEvents]);

  // Derive highlighted architecture nodes from either active SSE events or completed session
  const activeComponents = useMemo(() => {
    const set = new Set<string>(activeSession?.components_used ?? []);
    for (const ev of liveEvents) {
      set.add("orchestrator");
      if (ev.type === "api.probe") set.add("telemetry_probe");
      if (ev.type === "docs.retrieved") set.add("rag_hybrid");
      if (ev.type === "note.added" || ev.type === "tool.registered") set.add("mcp_registry");
      if (ev.type === "subagent.spawned") set.add("subagents");
      if (ev.type === "tool.spec_written" || ev.type === "tool.code_written" || ev.type === "tool.static_check") set.add("tool_builder");
      if (ev.type === "tool.test_run" || ev.type === "tool.repair") set.add("sandbox_tester");
      if (ev.type === "llm.call") {
        set.add("decision_llm");
        if (ev.payload?.role === "llm_judge") set.add("llm_judge");
      }
      if (ev.type === "verifier.result") set.add("independent_verifier");
    }
    return set;
  }, [activeSession, liveEvents]);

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

  async function sendChat(text: string) {
    const trimmed = text.trim();
    if (!trimmed || activeSession?.status === "RUNNING") return;
    setInput("");
    setError("");
    setLiveEvents([]);
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text: trimmed }]);

    try {
      const started = await apiJson<ChatSessionState>("/factory/chat", { message: trimmed });
      setActiveSession(started);

      const es = new EventSource(`/control/factory/chat/${started.session_id}/events`);
      es.onmessage = (msg) => {
        try {
          const ev: ChatEvent = JSON.parse(msg.data);
          setLiveEvents((prev) => (prev.some((e) => e.seq === ev.seq) ? prev : [...prev, ev]));
        } catch {
          // ignore
        }
      };
      es.addEventListener("finished", (msg) => {
        es.close();
        const done: ChatSessionState = JSON.parse((msg as MessageEvent).data);
        setActiveSession(done);
        setMessages((prev) => [
          ...prev,
          {
            id: `a-${done.session_id}`,
            role: "assistant",
            text: done.reply || done.error || "Completed.",
            mode: done.execution_mode,
            session: done,
          },
        ]);
        refreshTools();
      });
      es.onerror = () => {
        es.close();
      };
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reach FORGE chat endpoint");
    }
  }

  const selectedMachine = snapshot?.machines.find((m) => m.id === selectedMachineId) ?? snapshot?.machines[1] ?? null;
  const latestSessionWithVerdict = useMemo(() => {
    if (activeSession?.verdict) return activeSession;
    return [...messages].reverse().find((m) => m.session?.verdict)?.session ?? null;
  }, [activeSession, messages]);

  const latestSessionWithTool = useMemo(() => {
    if (activeSession?.generated_tool) return activeSession;
    return [...messages].reverse().find((m) => m.session?.generated_tool)?.session ?? null;
  }, [activeSession, messages]);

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

  return (
    <div className="fcc-shell">
      {/* Top Bar */}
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
        <div className="fcc-mode-pill" title="Execution mode reported by FORGE backend">
          {activeSession?.execution_mode === "live-llm"
            ? "Live LLM · Qwen3.5-0.8B"
            : activeSession?.execution_mode === "deterministic-preview"
              ? "Deterministic Preview Mode"
              : "Live Digital Twin"}
        </div>
      </header>

      {/* Top KPI Bar */}
      <section className="fcc-kpi-strip" aria-label="Plant telemetry metrics">
        <div className="kpi-card">
          <span className="kpi-label">Factory status</span>
          <strong className={`kpi-badge ${statusTone}`}>{snapshot?.metrics.factory_status ?? "CONNECTING"}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Throughput</span>
          <strong>
            {snapshot ? `${snapshot.metrics.throughput_upm.toFixed(1)}` : "—"}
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
            {snapshot ? `${snapshot.metrics.total_power_kw.toFixed(1)}` : "—"}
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

      {error && <div role="alert" className="fcc-alert">{error}</div>}

      {/* Main Split Workspace: Left 62% Factory Visualisation | Right 38% Chat & Live Agent Activity */}
      <main className="fcc-main-grid">
        <section className="fcc-left-col">
          {/* Simulation Controls + Interactive Floor */}
          <div className="fcc-panel">
            <div className="fcc-panel-head">
              <div>
                <h2>2.5D Digital Twin Floor</h2>
                <p>Tick #{snapshot?.tick ?? 0} · Seed {snapshot?.seed ?? 42} · Click any machine for telemetry & fault controls</p>
              </div>
              <div className="fcc-toolbar">
                <button
                  className="btn-primary"
                  disabled={!snapshot || !!busy}
                  onClick={() => void runAction("Toggling simulation", async () => {
                    setSnapshot(await apiJson<FactorySnapshot>("/v1/factory/sim/control", { running: !snapshot!.running }));
                  })}
                >
                  {snapshot?.running ? "Pause" : "Start"}
                </button>
                <button
                  disabled={!snapshot || !!busy}
                  onClick={() => void runAction("Resetting plant", async () => {
                    setSnapshot(await apiJson<FactorySnapshot>("/factory/reset", { seed: 42, clear_generated_tools: true }));
                    setMessages([]);
                    setLiveEvents([]);
                    setActiveSession(null);
                    refreshTools();
                  })}
                >
                  Reset
                </button>
                <select
                  aria-label="Simulation speed"
                  value={snapshot?.speed_multiplier ?? 1}
                  onChange={(e) => void runAction("Updating speed", async () => {
                    setSnapshot(await apiJson<FactorySnapshot>("/v1/factory/sim/control", { speed_multiplier: Number(e.target.value) }));
                  })}
                >
                  <option value={0.5}>0.5x</option>
                  <option value={1}>1x</option>
                  <option value={2}>2x</option>
                  <option value={4}>4x</option>
                </select>
                <button
                  className="btn-danger"
                  disabled={!snapshot || !!busy}
                  onClick={() => void runAction("Injecting M2 overheat", async () => {
                    const res = await apiJson<{ state: FactorySnapshot }>("/v1/factory/machines/M2-REFLOW-A/fail", { mode: "overheat" });
                    setSnapshot(res.state);
                    setSelectedMachineId("M2-REFLOW-A");
                  })}
                >
                  Trigger M2 Overheat
                </button>
              </div>
            </div>

            {snapshot ? (
              <IsometricFactory
                snapshot={snapshot}
                selectedMachineId={selectedMachineId}
                onSelectMachine={setSelectedMachineId}
              />
            ) : (
              <div className="fcc-loading">Connecting to FactorySim stream…</div>
            )}
          </div>

          {/* Selected Machine Telemetry + Inventory & Alarms */}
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
                  {selectedMachine.failure_reason && (
                    <p className="fcc-fault-note">{selectedMachine.failure_reason}</p>
                  )}
                  <div className="fcc-machine-actions">
                    <button
                      className="btn-danger"
                      disabled={!!busy || selectedMachine.status === "FAILED"}
                      onClick={() => void runAction("Injecting overheat", async () => {
                        const res = await apiJson<{ state: FactorySnapshot }>(`/v1/factory/machines/${selectedMachine.id}/fail`, { mode: "overheat" });
                        setSnapshot(res.state);
                      })}
                    >
                      Inject Overheat
                    </button>
                    <button
                      disabled={!!busy || selectedMachine.status === "FAILED"}
                      onClick={() => void runAction("Injecting jam", async () => {
                        const res = await apiJson<{ state: FactorySnapshot }>(`/v1/factory/machines/${selectedMachine.id}/fail`, { mode: "jam" });
                        setSnapshot(res.state);
                      })}
                    >
                      Inject Jam
                    </button>
                    <button
                      disabled={!!busy || selectedMachine.status !== "FAILED"}
                      onClick={() => void runAction("Repairing machine", async () => {
                        const res = await apiJson<{ state: FactorySnapshot }>(`/v1/factory/machines/${selectedMachine.id}/repair`, {});
                        setSnapshot(res.state);
                      })}
                    >
                      Manual Repair
                    </button>
                  </div>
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
                    <div key={sku} className="inv-chip">
                      <span>{sku}</span>
                      <strong>{qty} finished</strong>
                    </div>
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

        {/* Right 38%: Conversational AI Interface + Live Structured Execution Events */}
        <aside className="fcc-right-col fcc-panel">
          <div className="fcc-panel-head">
            <div>
              <h2>FORGE Autonomous Operator</h2>
              <p>Investigates telemetry, RAG docs, MCP tools, builds & validates recovery tools</p>
            </div>
            {activeSession?.status === "RUNNING" && <span className="kpi-badge badge-accent">RUNNING</span>}
          </div>

          <div className="fcc-prompts">
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q}
                disabled={activeSession?.status === "RUNNING"}
                onClick={() => void sendChat(q)}
              >
                {q}
              </button>
            ))}
          </div>

          <div className="fcc-chat-thread">
            {messages.length === 0 && (
              <div className="fcc-chat-empty">
                Trigger an overheat failure on <strong>M2-REFLOW-A</strong>, then ask FORGE what is happening and instruct it to recover production safely.
              </div>
            )}
            {messages.map((msg) => (
              <div key={msg.id} className={`chat-bubble chat-${msg.role}`}>
                <div className="chat-meta">
                  <strong>{msg.role === "user" ? "Operator" : "FORGE"}</strong>
                  {msg.mode && <span className="chat-mode">{msg.mode}</span>}
                </div>
                <p>{msg.text}</p>
                {msg.session && (msg.session.retrieved_docs.length > 0 || msg.session.api_calls.length > 0 || msg.session.generated_tool) && (
                  <details className="chat-details">
                    <summary>Technical details ({msg.session.api_calls.length} API calls · {msg.session.retrieved_docs.length} docs)</summary>
                    <div className="chat-detail-body">
                      {msg.session.api_calls.length > 0 && (
                        <div>
                          <h4>API Calls</h4>
                          <ul>
                            {msg.session.api_calls.map((c, i) => (
                              <li key={i}><code>{c.method} {c.path}</code> [{c.status}] — {c.summary}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {msg.session.retrieved_docs.length > 0 && (
                        <div>
                          <h4>RAG Retrieved Chunks</h4>
                          <ul>
                            {msg.session.retrieved_docs.map((d) => (
                              <li key={d.chunk_id}><code>{d.chunk_id}</code>: {d.excerpt}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {msg.session.generated_tool && (
                        <div>
                          <h4>Generated MCP Tool ({msg.session.generated_tool.name}@{msg.session.generated_tool.version})</h4>
                          <pre>{msg.session.generated_tool.source}</pre>
                        </div>
                      )}
                    </div>
                  </details>
                )}
              </div>
            ))}

            {/* Live Structured Execution Steps */}
            {liveEvents.length > 0 && (
              <div className="fcc-trace-box">
                <h3>Execution trace ({liveEvents.length} events)</h3>
                <ol className="fcc-trace-list">
                  {liveEvents.map((ev) => {
                    const info = describeEvent(ev);
                    return (
                      <li key={ev.seq} className={`trace-item trace-${ev.type.replace(".", "-")}`}>
                        <div>
                          <strong>{info.title}</strong>
                          <span>{info.detail}</span>
                        </div>
                        {(ev.type === "docs.retrieved" || ev.type === "tool.code_written" || ev.type === "tool.test_run" || ev.type === "verifier.result") && (
                          <details>
                            <summary>Inspect payload</summary>
                            <pre>{JSON.stringify(ev.payload, null, 2)}</pre>
                          </details>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          <form
            className="fcc-chat-form"
            onSubmit={(e) => {
              e.preventDefault();
              void sendChat(input);
            }}
          >
            <input
              type="text"
              placeholder="Ask FORGE about factory state or recovery…"
              value={input}
              disabled={activeSession?.status === "RUNNING"}
              onChange={(e) => setInput(e.target.value)}
            />
            <button type="submit" className="btn-primary" disabled={!input.trim() || activeSession?.status === "RUNNING"}>
              Send
            </button>
          </form>
        </aside>
      </main>

      {/* Bottom Expandable / Tabbed Engineering Panels */}
      <section className="fcc-bottom-section fcc-panel" aria-label="FORGE system inspection">
        <div className="fcc-tabs" role="tablist">
          <button role="tab" aria-selected={bottomTab === "architecture"} onClick={() => setBottomTab("architecture")}>
            Agent Architecture ({activeComponents.size}/{ARCH_NODES.length} active)
          </button>
          <button role="tab" aria-selected={bottomTab === "registry"} onClick={() => setBottomTab("registry")}>
            MCP Registry & Generated Tools ({(toolsData?.builtin.length ?? 4) + (toolsData?.generated.length ?? 0)})
          </button>
          <button role="tab" aria-selected={bottomTab === "evaluation"} onClick={() => setBottomTab("evaluation")}>
            Testing & Evaluation {latestSessionWithVerdict?.verdict ? (latestSessionWithVerdict.verdict.success ? "· PASS" : "· FAIL") : ""}
          </button>
        </div>

        {bottomTab === "architecture" && (
          <div className="arch-grid">
            {ARCH_NODES.map((node) => {
              const active = activeComponents.has(node.id);
              return (
                <div key={node.id} className={`arch-node ${active ? "arch-node-active" : ""}`}>
                  <div className="arch-dot" />
                  <div>
                    <strong>{node.label}</strong>
                    <span>{node.sub}</span>
                  </div>
                  <small>{active ? "ACTIVE" : "STANDBY"}</small>
                </div>
              );
            })}
          </div>
        )}

        {bottomTab === "registry" && (
          <div className="registry-grid">
            <div>
              <h3>Built-in Read-Only MCP Tools</h3>
              <ul className="tool-list">
                {(toolsData?.builtin ?? []).map((t) => (
                  <li key={t.name}>
                    <div><strong>{t.name}</strong><code>{t.endpoint}</code></div>
                    <p>{t.description}</p>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3>Autonomously Generated Tools (SQLite Registry)</h3>
              {toolsData?.generated.length ? (
                toolsData.generated.map((tool) => (
                  <div key={tool.name} className="gen-tool-card">
                    <h4>{tool.name}</h4>
                    {tool.revisions.map((rev) => (
                      <details key={rev.version} open>
                        <summary>
                          v{rev.version} · {rev.lifecycle} · {rev.passed_count}/{rev.total} tests passed · {rev.model}
                        </summary>
                        <pre className="code-preview">{rev.slots.tool_body}</pre>
                      </details>
                    ))}
                  </div>
                ))
              ) : (
                <p className="muted-note">No recovery tools generated yet. Ask FORGE to recover production after triggering a failure.</p>
              )}
              {latestSessionWithTool?.generated_tool && (
                <details>
                  <summary>Full Rendered MCP Server (`templates/server.py.j2`)</summary>
                  <pre className="code-preview">{latestSessionWithTool.generated_tool.source}</pre>
                </details>
              )}
            </div>
          </div>
        )}

        {bottomTab === "evaluation" && (
          <div className="eval-grid">
            {latestSessionWithVerdict?.verdict ? (
              <>
                <div className="eval-card">
                  <h3>Independent Verifier Verdict: {latestSessionWithVerdict.verdict.success ? "PASSED" : "FAILED"}</h3>
                  <ul className="check-list">
                    {Object.entries(latestSessionWithVerdict.verdict.checks).map(([k, ok]) => (
                      <li key={k} className={ok ? "check-pass" : "check-fail"}>
                        <span>{ok ? "PASS" : "FAIL"}</span>
                        <strong>{k.replaceAll("_", " ")}</strong>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="eval-card">
                  <h3>Staging Tests & Outcome Metrics</h3>
                  <dl className="fcc-telemetry-grid">
                    <div><dt>Throughput before</dt><dd>{latestSessionWithVerdict.verdict.throughput_before} u/min</dd></div>
                    <div><dt>Throughput after</dt><dd>{latestSessionWithVerdict.verdict.throughput_after} u/min</dd></div>
                    <div><dt>Blocked before</dt><dd>{latestSessionWithVerdict.verdict.blocked_before}</dd></div>
                    <div><dt>Blocked after</dt><dd>{latestSessionWithVerdict.verdict.blocked_after}</dd></div>
                    <div><dt>Power draw</dt><dd>{latestSessionWithVerdict.verdict.power_kw} kW</dd></div>
                    <div><dt>QC pass rate</dt><dd>{latestSessionWithVerdict.verdict.qc_pass_rate_pct}%</dd></div>
                  </dl>
                  {latestSessionWithVerdict.verdict.llm_judge && (
                    <div className="judge-box">
                      <h4>LLM-as-a-Judge</h4>
                      <pre>{JSON.stringify(latestSessionWithVerdict.verdict.llm_judge, null, 2)}</pre>
                    </div>
                  )}
                </div>
              </>
            ) : (
              <p className="muted-note">Run a FORGE recovery workflow to inspect staging test results, independent verifier checks, and LLM Judge evaluation.</p>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
