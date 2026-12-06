"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { FULL_VIEW, nodeScreen } from "../isometric-factory";
import { BEAT_COPY } from "./model";
import type { Beat, Intel } from "./model";
import type { FactorySnapshot, SessionResult } from "../factory-types";

type View = { x: number; y: number; w: number; h: number };
const ASPECT = FULL_VIEW.h / FULL_VIEW.w;

function focusView(points: [number, number][], width: number): View {
  if (!points.length) return { ...FULL_VIEW };
  const cx = points.reduce((a, p) => a + p[0], 0) / points.length;
  const cy = points.reduce((a, p) => a + p[1], 0) / points.length;
  const w = Math.min(FULL_VIEW.w, width), h = w * ASPECT;
  const x = Math.max(FULL_VIEW.x, Math.min(FULL_VIEW.x + FULL_VIEW.w - w, cx - w / 2));
  const y = Math.max(FULL_VIEW.y, Math.min(FULL_VIEW.y + FULL_VIEW.h - h, cy - h / 2));
  return { x, y, w, h };
}

/** Where the camera should look for a beat, from real plant state. */
export function cameraTarget(beat: Beat, snap: FactorySnapshot | null): View {
  if (!snap) return { ...FULL_VIEW };
  const failed = snap.machines.filter((m) => m.status === "FAILED").map((m) => nodeScreen(m.id)).filter((p): p is [number, number] => !!p);
  switch (beat) {
    case "incident": return focusView(failed, 430);
    case "investigating": return focusView(failed, 600);
    case "recovering": {
      const route = snap.junctions.filter((j) => j.divert_a_to_b || j.divert_b_to_a).map((j) => nodeScreen(j.id)).filter((p): p is [number, number] => !!p);
      return focusView(route.length ? [...route, ...failed] : failed, 700);
    }
    default: return { ...FULL_VIEW };
  }
}

/** Smooth camera: tweens the SVG viewBox. Disabled (or paused) it snaps and stays put. */
export function useCamera(target: View, enabled: boolean, paused: boolean) {
  const [view, setView] = useState<View>({ ...FULL_VIEW });
  const cur = useRef(view);
  const key = `${target.x.toFixed(0)},${target.y.toFixed(0)},${target.w.toFixed(0)}`;
  useEffect(() => {
    const goal = enabled ? target : { ...FULL_VIEW };
    if (paused) return;
    const from = cur.current;
    const t0 = performance.now();
    const dur = enabled ? 1100 : 400;
    let raf = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / dur);
      const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      const v = { x: from.x + (goal.x - from.x) * e, y: from.y + (goal.y - from.y) * e, w: from.w + (goal.w - from.w) * e, h: from.h + (goal.h - from.h) * e };
      cur.current = v;
      setView(v);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, enabled, paused]);
  return `${view.x.toFixed(1)} ${view.y.toFixed(1)} ${view.w.toFixed(1)} ${view.h.toFixed(1)}`;
}

/** A quiet two-tone warning, generated on the fly (no audio files). Off unless the presenter enables it. */
export function useAlarm(enabled: boolean) {
  const ctx = useRef<AudioContext | null>(null);
  return useCallback(() => {
    if (!enabled) return;
    try {
      ctx.current ??= new AudioContext();
      const c = ctx.current;
      void c.resume();
      [0, 0.28].forEach((d, i) => {
        const o = c.createOscillator(), g = c.createGain();
        o.type = "sine";
        o.frequency.value = i ? 520 : 660;
        g.gain.setValueAtTime(0.0001, c.currentTime + d);
        g.gain.exponentialRampToValueAtTime(0.06, c.currentTime + d + 0.03);
        g.gain.exponentialRampToValueAtTime(0.0001, c.currentTime + d + 0.24);
        o.connect(g).connect(c.destination);
        o.start(c.currentTime + d);
        o.stop(c.currentTime + d + 0.26);
      });
    } catch {
      // audio unavailable: the visual alert is enough
    }
  }, [enabled]);
}

export function BeatCaption({ beat, snapshot, preview }: { beat: Beat; snapshot: FactorySnapshot | null; preview: boolean }) {
  const failed = snapshot?.machines.filter((m) => m.status === "FAILED") ?? [];
  const copy = BEAT_COPY[beat];
  const tone = beat === "incident" ? "alert" : beat === "resolved" ? "done" : beat === "nominal" ? "calm" : "work";
  return (
    <div className={`mc-caption ${tone}`} role="status" aria-live="polite" key={beat}>
      <span className="mc-eyebrow">{preview ? "PREVIEW · synthetic run" : "Mission Control"}</span>
      <strong>{copy.title}{beat === "incident" && failed.length ? `: ${failed.map((m) => m.id).join(", ")}` : ""}</strong>
      <span>{copy.line}</span>
    </div>
  );
}

const ROWS: { label: string; get: (m: FactorySnapshot["metrics"]) => string }[] = [
  { label: "Status", get: (m) => m.factory_status },
  { label: "Throughput (u/min)", get: (m) => `${m.throughput_upm.toFixed(1)} of ${m.baseline_throughput_upm.toFixed(1)}` },
  { label: "Machines online", get: (m) => `${m.active_machines}/${m.total_machines}` },
  { label: "Queued batches", get: (m) => String(m.queued_batches) },
  { label: "Blocked batches", get: (m) => String(m.blocked_batches) },
  { label: "Capacity violations", get: (m) => String(m.capacity_violations) },
];

export function Summary({ before, after, intel, result, preview, onClose }: {
  before: FactorySnapshot["metrics"] | null; after: FactorySnapshot["metrics"] | null; intel: Intel; result: SessionResult | null; preview: boolean; onClose: () => void;
}) {
  const v = intel.verdict;
  return (
    <div className="mc-summary" role="dialog" aria-label="Run summary">
      <div className="mc-summary-card">
        <span className="mc-eyebrow">{preview ? "PREVIEW · synthetic figures" : "Run summary"}</span>
        <h2 className={v ? (v.success ? "pass" : "fail") : ""}>{v ? (v.success ? "Plant recovered. Verifier: PASS" : "Verifier: FAIL") : intel.gaveUp ? `Run ended: ${intel.gaveUp}` : "Run complete"}</h2>
        <div className="mc-ba">
          <div className="mc-ba-head"><span /><b>Before</b><b>After</b></div>
          {ROWS.map((r) => (
            <div key={r.label}><span>{r.label}</span><i>{before ? r.get(before) : "—"}</i><i>{after ? r.get(after) : "—"}</i></div>
          ))}
        </div>
        {v && (
          <ul className="mc-checks">
            {v.checks.map((c) => <li key={c.name} className={c.passed ? "ok" : "bad"}>{c.passed ? "✓" : "✗"} {c.name}<small>{c.detail}</small></li>)}
          </ul>
        )}
        <p className="mc-muted">
          {intel.tools.length} tool{intel.tools.length === 1 ? "" : "s"} built by the agent
          {result ? ` · ${result.metrics.steps} lead steps · ${result.metrics.repairs} repair(s) · ${result.metrics.generated_tokens} tokens` : ""}.
          The verifier is deterministic, LLM-free and never visible to the agent.
        </p>
        <button className="mc-btn primary" onClick={onClose}>Back to the plant</button>
      </div>
    </div>
  );
}
