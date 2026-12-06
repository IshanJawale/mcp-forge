/**
 * Live plant state -> the Blender line model (blender/fs_layout.py). Pure functions only, so they can be tested
 * without WebGL: where each engine conveyor runs on the model, where a batch stands, what each belt and machine
 * shows, and the one-line status of the floor.
 *
 * Coordinates are Blender's floor plan (x along the flow, y across; LINE-A at +y), in metres. The viewer maps
 * them to three.js as (x, height, -y).
 */
import type { Batch, ConveyorBelt, FactorySnapshot, Machine } from "../factory-types";

export type P2 = [number, number];

const YA = 4.5, YB = -4.5;
const XC1 = -3.5, XC2 = 8.5;      // C-X12 and C-X23 columns
const XQ = 28;                    // QC merge column
const QC_X = 31;                  // QC-1 gate centre
const END_X = 40;                 // end of the QC belt
const HALF = 2;                   // machine housings are 4 m long
/** Queued batches wait in front of the machine mouth, this far apart (the totes are drawn at 0.75 scale). */
export const QUEUE_GAP = 0.8;
/** Queue slots kept free at the end of each feed belt; a longer queue piles up in a second layer. */
export const QUEUE_SLOTS = 3;

export const MACHINE_AT: Record<string, P2> = {
  "M1-SMT-A": [-12, YA], "M2-REFLOW-A": [0, YA], "M3-AOI-A": [12, YA],
  "M4-SMT-B": [-12, YB], "M5-PRESS-B": [0, YB], "M6-TEST-B": [12, YB],
};
/** "M2" (the model's object prefix) <-> "M2-REFLOW-A" (the engine id). */
export const MODEL_PREFIX: Record<string, string> = Object.fromEntries(Object.keys(MACHINE_AT).map((id) => [id.split("-")[0], id]));
export const PALLETS: P2[] = [[46, 2.8], [46, -2.8]];
export const QC_AT: P2 = [QC_X, 0];

const lineY = (id: string) => MACHINE_AT[id][1];
const mouthIn = (id: string) => MACHINE_AT[id][0] - HALF;
const mouthOut = (id: string) => MACHINE_AT[id][0] + HALF;
/** Where a feed belt ends: the queue zone in front of the machine stays free for the queue. */
const feedEnd = (id: string): P2 => [mouthIn(id) - QUEUE_SLOTS * QUEUE_GAP, lineY(id)];

/** The polyline a conveyor's progress 0..1 runs along. Crossovers depend on the direction they are used in. */
export function beltPath(b: Pick<ConveyorBelt, "id" | "to_node">): P2[] {
  switch (b.id) {
    case "C-A1": return [[-30, YA], feedEnd("M1-SMT-A")];
    case "C-A2": return [[mouthOut("M1-SMT-A"), YA], feedEnd("M2-REFLOW-A")];
    case "C-A3": return [[mouthOut("M2-REFLOW-A"), YA], feedEnd("M3-AOI-A")];
    case "C-A4": return [[mouthOut("M3-AOI-A"), YA], [XQ, YA], [XQ, 0.9]];
    case "C-B1": return [[-30, YB], feedEnd("M4-SMT-B")];
    case "C-B2": return [[mouthOut("M4-SMT-B"), YB], feedEnd("M5-PRESS-B")];
    case "C-B3": return [[mouthOut("M5-PRESS-B"), YB], feedEnd("M6-TEST-B")];
    case "C-B4": return [[mouthOut("M6-TEST-B"), YB], [XQ, YB], [XQ, -0.9]];
    // crossovers end where they join the other line (inside its queue zone)
    case "C-X12": return b.to_node === "M2-REFLOW-A" ? [[XC1, YB], [XC1, YA]] : [[XC1, YA], [XC1, YB]];
    case "C-X23": return b.to_node === "M6-TEST-B" ? [[XC2, YA], [XC2, YB]] : [[XC2, YB], [XC2, YA]];
    case "C-QC-IN": return [[XQ, 0], [QC_X - 1.6, 0]];
    case "C-QC-OUT": return [[QC_X + 1.6, 0], [END_X, 0]];
    default: return [[-30, 0], [END_X, 0]];
  }
}

export function pathLength(pts: P2[]): number {
  let d = 0;
  for (let i = 1; i < pts.length; i++) d += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  return d;
}

export function pointAlong(pts: P2[], t: number): P2 {
  const k = Math.max(0, Math.min(1, t));
  let d = k * pathLength(pts);
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1], [x1, y1] = pts[i];
    const len = Math.hypot(x1 - x0, y1 - y0);
    if (d <= len || i === pts.length - 1) {
      const f = len ? Math.min(1, d / len) : 0;
      return [x0 + (x1 - x0) * f, y0 + (y1 - y0) * f];
    }
    d -= len;
  }
  return pts[0];
}

/** A batch's place on the model: floor-plan point, stack layer (0 = on the belt) and whether it is drawn. */
export type Placement = { at: P2; layer: number; visible: boolean; belt: string | null; progress: number };

/**
 * Where a batch stands. Queued batches line up in front of their machine (front first) and pile up in layers
 * once the queue is longer than the free zone; batches in a machine sit inside it; QC batches at the gate.
 */
export function placeBatch(b: Batch, snap: Pick<FactorySnapshot, "machines" | "conveyors" | "qc">): Placement {
  const hidden: Placement = { at: [0, 0], layer: 0, visible: false, belt: null, progress: 0 };
  switch (b.location_type) {
    case "conveyor": {
      const belt = snap.conveyors.find((c) => c.id === b.location_id);
      if (!belt) return hidden;
      return { at: pointAlong(beltPath(belt), b.progress), layer: 0, visible: true, belt: belt.id, progress: b.progress };
    }
    case "queue": {
      const m = snap.machines.find((x) => x.id === b.location_id);
      if (!m || !MACHINE_AT[m.id]) return hidden;
      const i = Math.max(0, m.queue.indexOf(b.id));
      const slot = i % QUEUE_SLOTS, layer = Math.floor(i / QUEUE_SLOTS);
      return { at: [mouthIn(m.id) - 0.5 - slot * QUEUE_GAP, lineY(m.id)], layer, visible: true, belt: null, progress: 0 };
    }
    case "machine": {
      const m = snap.machines.find((x) => x.id === b.location_id);
      if (!m || !MACHINE_AT[m.id]) return hidden;
      const i = Math.max(0, m.active_batches.indexOf(b.id));
      const n = Math.max(1, m.active_batches.length);
      return { at: [MACHINE_AT[m.id][0] + (i - (n - 1) / 2) * 1.1, lineY(m.id)], layer: 0, visible: true, belt: null, progress: 0 };
    }
    case "qc": {
      const inQueue = snap.qc.queue.indexOf(b.id);
      if (inQueue >= 0) return { at: [QC_X - 1.6, 0], layer: inQueue, visible: true, belt: null, progress: 0 };
      const i = Math.max(0, snap.qc.active_batches.indexOf(b.id));
      return { at: [QC_X - 0.45 + i * 0.9, 0], layer: 0, visible: true, belt: null, progress: 0 };
    }
    default:
      return hidden; // finished batches are drawn on the pallets, scrapped ones leave the floor
  }
}

/**
 * Every visible batch's place. Batches the engine puts at the same point of one belt (both lines handing over
 * to C-QC-IN in the same tick) are spaced out backwards so they do not overlap.
 */
export function placeAll(snap: Pick<FactorySnapshot, "machines" | "conveyors" | "qc" | "batches">): Map<string, Placement> {
  const out = new Map<string, Placement>();
  const seen = new Map<string, number>();
  for (const b of snap.batches) {
    let p = placeBatch(b, snap);
    if (!p.visible) continue;
    if (p.belt) {
      const key = `${p.belt}@${p.progress.toFixed(3)}`;
      const n = seen.get(key) ?? 0;
      seen.set(key, n + 1);
      if (n) {
        const belt = snap.conveyors.find((c) => c.id === p.belt)!;
        const path = beltPath(belt);
        const progress = Math.max(0, p.progress - (n * QUEUE_GAP * 1.1) / pathLength(path));
        p = { ...p, progress, at: pointAlong(path, progress) };
      }
    }
    out.set(b.id, p);
  }
  return out;
}

/** The model's belt tops (SM_Belt_<name>_Top) and what drives each: an engine conveyor, a machine, or QC-1. */
export const BELT_SOURCE: Record<string, { kind: "conveyor" | "machine" | "qc"; id: string }> = {
  A0: { kind: "conveyor", id: "C-A1" }, A1: { kind: "machine", id: "M1-SMT-A" }, A2: { kind: "conveyor", id: "C-A2" },
  A3: { kind: "machine", id: "M2-REFLOW-A" }, A4: { kind: "conveyor", id: "C-A3" }, A5: { kind: "machine", id: "M3-AOI-A" },
  A6: { kind: "conveyor", id: "C-A4" }, QA: { kind: "conveyor", id: "C-A4" },
  B0: { kind: "conveyor", id: "C-B1" }, B1: { kind: "machine", id: "M4-SMT-B" }, B2: { kind: "conveyor", id: "C-B2" },
  B3: { kind: "machine", id: "M5-PRESS-B" }, B4: { kind: "conveyor", id: "C-B3" }, B5: { kind: "machine", id: "M6-TEST-B" },
  B6: { kind: "conveyor", id: "C-B4" }, QB: { kind: "conveyor", id: "C-B4" },
  CX12: { kind: "conveyor", id: "C-X12" }, CX23: { kind: "conveyor", id: "C-X23" },
  QC0: { kind: "conveyor", id: "C-QC-IN" }, QC1: { kind: "qc", id: "QC-1" }, QC2: { kind: "conveyor", id: "C-QC-OUT" },
};

const working = (m: Machine | undefined) => !!m && (m.status === "RUNNING" || m.status === "OVERLOADED");

/**
 * How a belt top moves: 0 stopped, otherwise +1/-1 along the direction it was modelled in (Blender). A belt stops
 * when the clock is stopped, when it backs up behind a stopped machine (jammed), when its crossover is not in use,
 * and, under a machine, when that machine is not working.
 */
export function beltMotion(name: string, snap: FactorySnapshot): number {
  const src = BELT_SOURCE[name];
  if (!src || !snap.running) return 0;
  if (src.kind === "machine") return working(snap.machines.find((m) => m.id === src.id)) ? 1 : 0;
  if (src.kind === "qc") return 1;
  const belt = snap.conveyors.find((c) => c.id === src.id);
  if (!belt || belt.jammed) return 0;
  if (belt.line_id === "XOVER") {
    if (!belt.active_route) return 0;
    // modelled A->B for C-X12 and B->A for C-X23; reversed when the junction diverts the other way
    if (belt.id === "C-X12") return belt.to_node === "M2-REFLOW-A" ? -1 : 1;
    return belt.to_node === "M6-TEST-B" ? -1 : 1;
  }
  return 1;
}

export type Lamp = "green" | "amber" | "red" | "off";

/** The stack light: green working, amber overloaded or in maintenance, red (blinking) failed, off when idle. */
export function lampOf(m: Machine): Lamp {
  if (m.status === "FAILED") return "red";
  if (m.status === "OVERLOADED" || m.status === "MAINTENANCE") return "amber";
  if (m.status === "RUNNING") return "green";
  return "off";
}

/** The machine's parts move only while it works and the plant clock runs. */
export const machineMoves = (m: Machine | undefined, running: boolean) => running && working(m);

const short = (id: string) => id.split("-")[0];

export function machineLabel(m: Machine): { text: string; tone: "" | "warn" | "bad" } {
  const temp = `${m.temperature_c.toFixed(0)}°C`;
  if (m.status === "FAILED") return { text: `${short(m.id)} · ${(m.failure_mode ?? "fault").replace("_", " ")} · OFFLINE`, tone: "bad" };
  if (m.status === "OVERLOADED") return { text: `${short(m.id)} · ${temp} · overloaded`, tone: "warn" };
  if (m.temperature_c > m.temp_limit_c) return { text: `${short(m.id)} · ${temp} · hot`, tone: "warn" };
  return { text: `${short(m.id)} · ${temp}${m.status === "IDLE" ? " · idle" : ""}`, tone: "" };
}

/** One line for the floor: what the plant is doing right now. */
export function floorStatus(snap: FactorySnapshot | null): { label: string; tone: "ok" | "warn" | "bad" | "info" } {
  if (!snap) return { label: "No plant attached", tone: "warn" };
  const failed = snap.machines.filter((m) => m.status === "FAILED");
  const crossing = snap.conveyors.filter((c) => c.line_id === "XOVER" && c.active_route).map((c) => c.id);
  const backedUp = snap.conveyors.some((c) => c.jammed) || snap.metrics.blocked_batches > 0;
  const down = failed.map((m) => `${short(m.id)} ${m.failure_mode ?? "fault"}`).join(", ");
  const clock = snap.running ? "" : " · clock stopped";
  if (snap.metrics.factory_status === "RECOVERED")
    return { label: `Recovered: rerouted via ${crossing.join(" + ") || "crossovers"}${failed.length ? ` · ${failed.map((m) => short(m.id)).join(", ")} still offline` : ""}${clock}`, tone: "ok" };
  if (failed.length && crossing.length) return { label: `${down} · rerouting via ${crossing.join(" + ")}${clock}`, tone: "info" };
  if (failed.length) return { label: `${down} · ${backedUp ? "batches piling up" : "machine stopped"}${clock}`, tone: "bad" };
  if (!snap.running) return { label: `Clock stopped · tick ${snap.tick}`, tone: "warn" };
  if (backedUp || snap.metrics.factory_status !== "NORMAL") return { label: `Running · tick ${snap.tick} · ${snap.metrics.factory_status.toLowerCase()}`, tone: "warn" };
  return { label: `Running · tick ${snap.tick} · nominal`, tone: "ok" };
}

/** Totes drawn on the finished-goods pallets: one per completed batch, up to the pallets' room. */
export const PALLET_SLOTS = 36;
export function palletSlot(i: number): { pallet: number; dx: number; dy: number; layer: number } {
  const perPallet = PALLET_SLOTS / 2;
  const pallet = Math.floor(i / perPallet) % 2, k = i % perPallet;
  const layer = Math.floor(k / 6), cell = k % 6;
  return { pallet, dx: ((cell % 3) - 1) * 0.72, dy: (Math.floor(cell / 3) - 0.5) * 0.72, layer };
}
