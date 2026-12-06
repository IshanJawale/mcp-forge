"use client";

import React, { useEffect, useState } from "react";
import { apiJson } from "../lib/api";
import { usePlantState } from "../lib/use-plant";
import type { EnvStatus, FactorySnapshot } from "../factory-types";
import Factory3D from "../factory-3d";
import LineModel from "./line-model";

const FAULT_MODES = ["overheat", "jam", "power_fault"] as const;
const LIVE_STATES = ["APP_READY", "AGENT_READY", "RUNNING", "SUBMITTED", "VERIFIED"];

/**
 * FactorySim plant operations: the application on its own. It knows the plant and its operator controls and
 * nothing about FORGE: no agent, session or chat endpoints are used here.
 */
export default function PlantApp() {
  const [envId, setEnvId] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const { base, setBase, error } = usePlantState(envId);
  const [selected, setSelected] = useState("M2-REFLOW-A");
  const [mode, setMode] = useState<(typeof FAULT_MODES)[number]>("overheat");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<"model" | "twin">("model");

  // Attach to the newest live plant of this Control API; follow it if it is replaced.
  useEffect(() => {
    let stop = false;
    const find = () =>
      apiJson<EnvStatus[]>("/environments")
        .then((all) => {
          if (stop) return;
          setOffline(false);
          const mine = all.filter((e) => e.app.app === "factorysim" && LIVE_STATES.includes(e.state));
          setEnvId(mine.length ? mine[mine.length - 1].env_id : null);
        })
        .catch(() => !stop && setOffline(true));
    void find();
    const t = setInterval(find, 3000);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, []);

  async function launch() {
    setBusy(true);
    setNote("");
    try {
      await apiJson<EnvStatus>("/environments", { app: "factorysim", seed: 42, scenario: [] });
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Launch failed");
    } finally {
      setBusy(false);
    }
  }

  async function act(fn: () => Promise<FactorySnapshot>) {
    setBusy(true);
    setNote("");
    try {
      setBase(await fn());
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  const m = base?.metrics;
  const machine = base?.machines.find((x) => x.id === selected) ?? base?.machines[0];
  const tone = m?.factory_status === "CRITICAL" ? "badge-danger" : m?.factory_status === "DEGRADED" ? "badge-warn" : m?.factory_status === "RECOVERED" ? "badge-accent" : "badge-ok";
  const energy = m ? Math.min(100, Math.round((m.total_power_kw / m.energy_budget_kw) * 100)) : 0;

  return (
    <div className="fcc-shell plant-shell">
      <header className="fcc-topbar plant-topbar">
        <div className="fcc-brand-wrap">
          <span className="plant-brand">FACTORYSIM</span>
          <span className="fcc-sep" />
          <span className="fcc-title">Plant Operations</span>
          <span className="fcc-plant-tag">Kestrel Electronics · Plant 2</span>
        </div>
        <div className="fcc-mode-pill">
          {envId ? `Plant ${envId} · tick ${base?.tick ?? 0}` : offline ? "Control API offline" : "No plant running"}
        </div>
      </header>
      {(error || note) && <div role="alert" className="fcc-alert">{note || error}</div>}

      {!envId || !base ? (
        <section className="fcc-panel fcc-launch">
          <h2>{offline ? "Control API not reachable" : "No plant is running"}</h2>
          <p className="muted-note">
            {offline
              ? <>Start it with <code>uv run python -m experiments.control --port 8765</code> (Docker sessions) or <code>uv run python -m experiments.control --port 8765 --replay-demo</code> (in-process plant, no Docker).</>
              : <>Launch a fresh FactorySim plant here, or start one from FORGE Mission Control (port 3100).</>}
          </p>
          <div className="fcc-toolbar">
            <button className="btn-primary" disabled={busy || offline} onClick={() => void launch()}>{busy ? "Launching..." : "Launch plant"}</button>
          </div>
        </section>
      ) : (
        <>
          <section className="fcc-kpi-strip" aria-label="Plant metrics">
            <div className="kpi-card"><span className="kpi-label">Plant status</span><strong className={`kpi-badge ${tone}`}>{m!.factory_status}</strong></div>
            <div className="kpi-card"><span className="kpi-label">Throughput</span><strong>{m!.throughput_upm.toFixed(1)}<small> / {m!.baseline_throughput_upm.toFixed(1)} u/min</small></strong></div>
            <div className="kpi-card"><span className="kpi-label">Machines online</span><strong>{m!.active_machines}/{m!.total_machines}{m!.failed_machines > 0 && <small className="text-danger"> · {m!.failed_machines} offline</small>}</strong></div>
            <div className="kpi-card"><span className="kpi-label">Queued / blocked</span><strong>{m!.queued_batches}{m!.blocked_batches > 0 && <small className="text-danger"> · {m!.blocked_batches} blocked</small>}</strong></div>
            <div className="kpi-card"><span className="kpi-label">Energy ({energy}%)</span><strong>{m!.total_power_kw.toFixed(1)}<small> / {m!.energy_budget_kw} kW</small></strong><div className="kpi-bar"><span style={{ width: `${energy}%`, background: energy > 95 ? "#dc2626" : "#2563eb" }} /></div></div>
            <div className="kpi-card"><span className="kpi-label">QC pass · Output</span><strong>{m!.qc_pass_rate_pct.toFixed(1)}%<small> · {m!.completed_units} units</small></strong></div>
          </section>

          <main className="fcc-main-grid">
            <section className="fcc-left-col">
              <div className="fcc-panel">
                <div className="fcc-panel-head">
                  <div>
                    <h2>Production floor</h2>
                    <p>{view === "model"
                      ? "The plant's Blender model, live: machines stop when they fail, batches pile up on the belts, and rerouted traffic crosses over. Drag to orbit, click a machine."
                      : "Live 3D twin: two lines, four junctions, one QC gate. Drag to orbit, click a machine to inspect it."}</p>
                  </div>
                  <div className="plant-view-toggle" role="tablist" aria-label="Floor view">
                    <button role="tab" aria-selected={view === "model"} className={view === "model" ? "on" : ""} onClick={() => setView("model")}>3D model</button>
                    <button role="tab" aria-selected={view === "twin"} className={view === "twin" ? "on" : ""} onClick={() => setView("twin")}>Schematic</button>
                  </div>
                  <div className="plant-sim-controls" style={{ flexBasis: "100%" }}>
                    <button className="btn-primary" disabled={busy} onClick={() => void act(() => apiJson<FactorySnapshot>(`/factory/${envId}/clock`, { running: !base.running }))}>{base.running ? "❚❚ Pause sim" : "▶ Start sim"}</button>
                    <select aria-label="Clock speed" value={base.speed_multiplier} disabled={busy} onChange={(e) => void act(() => apiJson<FactorySnapshot>(`/factory/${envId}/clock`, { speed: Number(e.target.value) }))}>
                      {[0.5, 1, 2, 4].map((s) => <option key={s} value={s}>{s}x</option>)}
                    </select>
                    <div className="plant-issue">
                      <select aria-label="Machine" value={machine?.id ?? ""} disabled={busy} onChange={(e) => setSelected(e.target.value)}>
                        {base.machines.map((x) => <option key={x.id} value={x.id}>{x.id}</option>)}
                      </select>
                      <select aria-label="Fault mode" value={mode} disabled={busy} onChange={(e) => setMode(e.target.value as (typeof FAULT_MODES)[number])}>
                        {FAULT_MODES.map((f) => <option key={f} value={f}>{f.replace("_", " ")}</option>)}
                      </select>
                      <button className="btn-danger" disabled={busy || !machine || machine.status === "FAILED"} title={machine?.status === "FAILED" ? `${machine.id} has already failed` : "Make this machine stop working"} onClick={() => void act(() => apiJson<FactorySnapshot>(`/factory/${envId}/fault`, { machine_id: machine!.id, mode }))}>Create issue</button>
                    </div>
                    <button disabled={busy} onClick={() => void act(() => apiJson<FactorySnapshot>(`/factory/${envId}/reset`, {}))}>Reset</button>
                  </div>
                  <p className="plant-sim-note" style={{ flexBasis: "100%", margin: 0 }}>Locked while an agent session is running on this plant.</p>
                </div>
                <div className="plant-3d">
                  {view === "model"
                    ? <LineModel snapshot={base} selectedId={selected} onSelect={setSelected} />
                    : <Factory3D snapshot={base} selectedId={selected} onSelect={setSelected} highlight={base.machines.filter((x) => x.status === "FAILED").map((x) => x.id)} />}
                </div>
              </div>
            </section>

            <aside className="fcc-right-col fcc-panel plant-side">
              <div className="fcc-panel-head">
                <div><h2>{machine?.id}</h2><p>{machine?.name} · {machine?.role}</p></div>
                {machine && <span className={`kpi-badge ${machine.status === "FAILED" ? "badge-danger" : machine.status === "OVERLOADED" ? "badge-warn" : "badge-ok"}`}>{machine.status}</span>}
              </div>
              {machine && (
                <>
                  <dl className="fcc-telemetry-grid">
                    <div><dt>Temperature</dt><dd className={machine.temperature_c > machine.temp_limit_c ? "text-danger" : ""}>{machine.temperature_c.toFixed(1)}°C / {machine.temp_limit_c}°C</dd></div>
                    <div><dt>Vibration</dt><dd>{machine.vibration_mm_s.toFixed(2)} mm/s</dd></div>
                    <div><dt>Power</dt><dd>{machine.power_kw.toFixed(1)} kW</dd></div>
                    <div><dt>WIP / queue</dt><dd>{machine.active_batches.length}/{machine.max_wip} · {machine.queue.length}/{machine.max_queue}</dd></div>
                    <div><dt>SKUs</dt><dd>{machine.compatible_skus.join(", ")}</dd></div>
                    <div><dt>Processed</dt><dd>{machine.processed_batches} batches</dd></div>
                  </dl>
                  {machine.failure_reason && <p className="fcc-fault-note">{machine.failure_reason}</p>}
                </>
              )}
              <h3 className="plant-h3">Alarms</h3>
              <ul className="fcc-alarms">
                {base.alarms.length ? base.alarms.slice(0, 8).map((a) => (
                  <li key={a.id} className={`alarm-${a.severity.toLowerCase()}`}><strong>{a.code}</strong><span>{a.message}</span><small>t={a.tick}</small></li>
                )) : <li className="alarm-empty">No active alarms. Nominal operation.</li>}
              </ul>
              <h3 className="plant-h3">Inventory</h3>
              <div className="fcc-inv-row">
                {Object.entries(base.inventory.finished_units).map(([sku, q]) => <div key={sku} className="inv-chip"><span>{sku}</span><strong>{q} finished</strong></div>)}
              </div>
              <p className="muted-note">WIP {base.inventory.wip_batches} batches ({base.inventory.wip_units} u) · scrapped {base.inventory.scrapped_units} u</p>
            </aside>
          </main>
        </>
      )}
    </div>
  );
}
