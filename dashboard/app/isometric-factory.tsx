"use client";

import React from "react";
import type { Batch, ConveyorBelt, FactorySnapshot, Junction, Machine } from "./factory-types";

// World-space grid coordinates (0..10 x 0..5) projected into crisp 2.5D isometric SVG space
const ISO_ORIGIN_X = 520;
const ISO_ORIGIN_Y = 74;
const TILE_W = 86;
const TILE_H = 44;

function iso(gx: number, gy: number, gz = 0): [number, number] {
  const sx = ISO_ORIGIN_X + (gx - gy) * (TILE_W / 2);
  const sy = ISO_ORIGIN_Y + (gx + gy) * (TILE_H / 2) - gz;
  return [sx, sy];
}

// Node world positions on a 2-line interconnected floor grid
const NODE_POS: Record<string, [number, number]> = {
  "RAW-STOCK": [0.2, 2.3],
  "J1-INBOUND": [1.5, 2.3],
  "M1-SMT-A": [3.0, 0.9],
  "J2-XOVER-1": [4.3, 2.3],
  "M2-REFLOW-A": [5.5, 0.9],
  "J3-XOVER-2": [6.8, 2.3],
  "M3-AOI-A": [8.0, 0.9],
  "M4-SMT-B": [3.0, 3.7],
  "M5-PRESS-B": [5.5, 3.7],
  "M6-TEST-B": [8.0, 3.7],
  "J4-QC-MERGE": [9.2, 2.3],
  "QC-1": [10.4, 2.3],
  "FINISHED-GOODS": [11.6, 2.3],
};

export const FULL_VIEW = { x: 290, y: 40, w: 760, h: 430 } as const;

/** Screen-space (SVG) position of a machine or junction, for camera targets. */
export function nodeScreen(id: string): [number, number] | null {
  const pos = NODE_POS[id];
  return pos ? iso(pos[0], pos[1], 14) : null;
}

function beltPathPoints(belt: ConveyorBelt): [number, number][] {
  if (belt.id === "C-X12") {
    const a = iso(...NODE_POS["J2-XOVER-1"], 4);
    const b = iso(...NODE_POS[belt.to_node === "M2-REFLOW-A" ? "M2-REFLOW-A" : "M5-PRESS-B"], 4);
    return [a, b];
  }
  if (belt.id === "C-X23") {
    const a = iso(...NODE_POS["J3-XOVER-2"], 4);
    const b = iso(...NODE_POS[belt.to_node === "M6-TEST-B" ? "M6-TEST-B" : "M3-AOI-A"], 4);
    return [a, b];
  }
  if (belt.id === "C-A2") {
    return [iso(...NODE_POS["M1-SMT-A"], 4), iso(4.1, 0.9, 4), iso(...NODE_POS["M2-REFLOW-A"], 4)];
  }
  if (belt.id === "C-B2") {
    return [iso(...NODE_POS["M4-SMT-B"], 4), iso(4.1, 3.7, 4), iso(...NODE_POS["M5-PRESS-B"], 4)];
  }
  if (belt.id === "C-A3") {
    return [iso(...NODE_POS["M2-REFLOW-A"], 4), iso(6.6, 0.9, 4), iso(...NODE_POS["M3-AOI-A"], 4)];
  }
  if (belt.id === "C-B3") {
    return [iso(...NODE_POS["M5-PRESS-B"], 4), iso(6.6, 3.7, 4), iso(...NODE_POS["M6-TEST-B"], 4)];
  }
  const start = NODE_POS[belt.from_node] ?? [0.5, 2.3];
  const end = NODE_POS[belt.to_node] ?? [10.0, 2.3];
  return [iso(...start, 4), iso(...end, 4)];
}

function pointAlongPolyline(pts: [number, number][], t: number): [number, number] {
  const clamped = Math.max(0, Math.min(1, t));
  if (pts.length === 2) {
    return [
      pts[0][0] + (pts[1][0] - pts[0][0]) * clamped,
      pts[0][1] + (pts[1][1] - pts[0][1]) * clamped,
    ];
  }
  const seg1 = Math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]);
  const seg2 = Math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1]);
  const total = seg1 + seg2 || 1;
  const dist = clamped * total;
  if (dist <= seg1) {
    const u = seg1 ? dist / seg1 : 0;
    return [pts[0][0] + (pts[1][0] - pts[0][0]) * u, pts[0][1] + (pts[1][1] - pts[0][1]) * u];
  }
  const u = seg2 ? (dist - seg1) / seg2 : 0;
  return [pts[1][0] + (pts[2][0] - pts[1][0]) * u, pts[1][1] + (pts[2][1] - pts[1][1]) * u];
}

function statusPalette(status: Machine["status"]) {
  switch (status) {
    case "FAILED":
      return { top: "#fee2e2", left: "#fca5a5", right: "#ef4444", stroke: "#b91c1c", led: "#dc2626", text: "#7f1d1d" };
    case "OVERLOADED":
      return { top: "#fef3c7", left: "#fcd34d", right: "#f59e0b", stroke: "#b45309", led: "#d97706", text: "#78350f" };
    case "IDLE":
      return { top: "#eef2f6", left: "#cbd5e1", right: "#94a3b8", stroke: "#64748b", led: "#64748b", text: "#334155" };
    default:
      return { top: "#f0fdf4", left: "#bbf7d0", right: "#86efac", stroke: "#15803d", led: "#16a34a", text: "#14532d" };
  }
}

function skuColor(sku: Batch["sku"], status: Batch["status"]) {
  if (status === "blocked") return "#dc2626";
  if (status === "rerouted") return "#0284c7";
  switch (sku) {
    case "PCB-CTRL":
      return "#2563eb";
    case "SENSOR-MOD":
      return "#0d9488";
    case "PWR-BOARD":
      return "#4f46e5";
  }
}

function IsoBox({
  cx,
  cy,
  w,
  d,
  h,
  top,
  left,
  right,
  stroke,
  strokeWidth = 1.4,
}: {
  cx: number;
  cy: number;
  w: number;
  d: number;
  h: number;
  top: string;
  left: string;
  right: string;
  stroke: string;
  strokeWidth?: number;
}) {
  const hw = w / 2;
  const hd = d / 2;
  const topPts = `${cx},${cy - h - hd} ${cx + hw},${cy - h} ${cx},${cy - h + hd} ${cx - hw},${cy - h}`;
  const leftPts = `${cx - hw},${cy - h} ${cx},${cy - h + hd} ${cx},${cy + hd} ${cx - hw},${cy}`;
  const rightPts = `${cx},${cy - h + hd} ${cx + hw},${cy - h} ${cx + hw},${cy} ${cx},${cy + hd}`;
  return (
    <g>
      <polygon points={leftPts} fill={left} stroke={stroke} strokeWidth={strokeWidth} strokeLinejoin="round" />
      <polygon points={rightPts} fill={right} stroke={stroke} strokeWidth={strokeWidth} strokeLinejoin="round" />
      <polygon points={topPts} fill={top} stroke={stroke} strokeWidth={strokeWidth} strokeLinejoin="round" />
    </g>
  );
}

export default function IsometricFactory({
  snapshot,
  selectedMachineId,
  onSelectMachine,
  viewBox = "290 40 760 430",
  highlight = [],
  paused = false,
  showLegend = true,
}: {
  snapshot: FactorySnapshot;
  selectedMachineId: string | null;
  onSelectMachine: (id: string) => void;
  /** SVG viewBox, so a camera can pan and zoom without remounting the scene. */
  viewBox?: string;
  /** Machine ids to ring (for example the failed machine or the ones the agent is investigating). */
  highlight?: string[];
  paused?: boolean;
  showLegend?: boolean;
}) {
  const j2 = snapshot.junctions.find((j) => j.id === "J2-XOVER-1");
  const j3 = snapshot.junctions.find((j) => j.id === "J3-XOVER-2");
  const xover12Active = Boolean(j2?.divert_a_to_b || j2?.divert_b_to_a);
  const xover23Active = Boolean(j3?.divert_a_to_b || j3?.divert_b_to_a);

  const rawPos = iso(...NODE_POS["RAW-STOCK"]);
  const qcPos = iso(...NODE_POS["QC-1"]);
  const fgPos = iso(...NODE_POS["FINISHED-GOODS"]);

  // Subtle floor grid tiles
  const gridLines: React.ReactElement[] = [];
  for (let gx = 0; gx <= 12; gx += 1) {
    const [x1, y1] = iso(gx, 0);
    const [x2, y2] = iso(gx, 4.8);
    gridLines.push(<line key={`gx-${gx}`} x1={x1} y1={y1} x2={x2} y2={y2} stroke="#dde4ea" strokeWidth={1} />);
  }
  for (let gy = 0; gy <= 4.8; gy += 0.8) {
    const [x1, y1] = iso(0, gy);
    const [x2, y2] = iso(12, gy);
    gridLines.push(<line key={`gy-${gy}`} x1={x1} y1={y1} x2={x2} y2={y2} stroke="#dde4ea" strokeWidth={1} />);
  }

  // Feed-in bridges from M1/M4 into J2 and M2/M5 into J3 visual routing indicators
  const j2Pos = iso(...NODE_POS["J2-XOVER-1"], 4);
  const j3Pos = iso(...NODE_POS["J3-XOVER-2"], 4);
  const cA2Tap = iso(4.1, 0.9, 4);
  const cB2Tap = iso(4.1, 3.7, 4);
  const cA3Tap = iso(6.6, 0.9, 4);
  const cB3Tap = iso(6.6, 3.7, 4);

  return (
    <div className={`iso-stage${paused ? " iso-paused" : ""}`}>
      <svg viewBox={viewBox} className="iso-svg" role="img" aria-label="Interactive 2.5D electronics factory floor">
        <defs>
          <filter id="fault-glow" x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {/* Isometric Factory Floor */}
        <polygon
          points={`${iso(0, 0)[0]},${iso(0, 0)[1]} ${iso(12, 0)[0]},${iso(12, 0)[1]} ${iso(12, 4.8)[0]},${iso(12, 4.8)[1]} ${iso(0, 4.8)[0]},${iso(0, 4.8)[1]}`}
          fill="#f7f9fb"
          stroke="#cbd5e1"
          strokeWidth={1.5}
        />
        <g>{gridLines}</g>

        {/* Line A & Line B Zone Labels */}
        <text x={iso(1.1, -0.38)[0]} y={iso(1.1, -0.38)[1]} className="iso-zone-label">
          LINE A · PRECISION SMT ({Math.round((snapshot.lines.find((l) => l.id === "LINE-A")?.feed_rate ?? 1) * 100)}% FEED)
        </text>
        <text x={iso(0.6, 5.15)[0]} y={iso(0.6, 5.15)[1]} className="iso-zone-label">
          LINE B · FLEXIBLE MODULE ({Math.round((snapshot.lines.find((l) => l.id === "LINE-B")?.feed_rate ?? 1) * 100)}% FEED)
        </text>

        {/* Crossover spur links from Line A/B into J2 and J3 */}
        <line
          x1={cA2Tap[0]} y1={cA2Tap[1]} x2={j2Pos[0]} y2={j2Pos[1]}
          stroke={xover12Active ? "#0284c7" : "#cbd5e1"} strokeWidth={xover12Active ? 4 : 2} strokeDasharray={xover12Active ? "6 4" : "3 4"}
          className={xover12Active && snapshot.running ? "belt-flow-fast" : ""}
        />
        <line
          x1={cB2Tap[0]} y1={cB2Tap[1]} x2={j2Pos[0]} y2={j2Pos[1]}
          stroke={j2?.divert_b_to_a ? "#0284c7" : "#cbd5e1"} strokeWidth={j2?.divert_b_to_a ? 4 : 2} strokeDasharray="3 4"
        />
        <line
          x1={cB3Tap[0]} y1={cB3Tap[1]} x2={j3Pos[0]} y2={j3Pos[1]}
          stroke={xover23Active ? "#0284c7" : "#cbd5e1"} strokeWidth={xover23Active ? 4 : 2} strokeDasharray={xover23Active ? "6 4" : "3 4"}
          className={xover23Active && snapshot.running ? "belt-flow-fast" : ""}
        />
        <line
          x1={cA3Tap[0]} y1={cA3Tap[1]} x2={j3Pos[0]} y2={j3Pos[1]}
          stroke={j3?.divert_a_to_b ? "#0284c7" : "#cbd5e1"} strokeWidth={j3?.divert_a_to_b ? 4 : 2} strokeDasharray="3 4"
        />

        {/* Conveyor Belts */}
        {snapshot.conveyors.map((belt) => {
          const pts = beltPathPoints(belt);
          const d = pts.map(([x, y], idx) => `${idx === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
          const isXover = belt.line_id === "XOVER";
          const inactiveXover = isXover && !belt.active_route;
          const trackStroke = belt.jammed ? "#fecaca" : isXover && belt.active_route ? "#bae6fd" : "#cbd5e1";
          const railStroke = belt.jammed ? "#dc2626" : isXover && belt.active_route ? "#0284c7" : "#64748b";
          return (
            <g key={belt.id} opacity={inactiveXover ? 0.35 : 1}>
              <path d={d} fill="none" stroke="#475569" strokeWidth={14} strokeLinecap="round" strokeLinejoin="round" />
              <path d={d} fill="none" stroke={trackStroke} strokeWidth={10} strokeLinecap="round" strokeLinejoin="round" />
              <path
                d={d}
                fill="none"
                stroke={railStroke}
                strokeWidth={3}
                strokeDasharray="7 7"
                strokeLinecap="round"
                className={!belt.jammed && snapshot.running && !inactiveXover ? "belt-flow" : ""}
              />
            </g>
          );
        })}

        {/* Raw Material Feeder & Finished Goods Bay */}
        <g>
          <IsoBox cx={rawPos[0]} cy={rawPos[1]} w={58} d={32} h={24} top="#e2e8f0" left="#cbd5e1" right="#94a3b8" stroke="#475569" />
          <text x={rawPos[0]} y={rawPos[1] + 28} textAnchor="middle" className="iso-node-caption">RAW STOCK</text>
        </g>

        <g>
          <IsoBox cx={fgPos[0]} cy={fgPos[1]} w={64} d={36} h={24} top="#dcfce7" left="#86efac" right="#4ade80" stroke="#15803d" />
          <text x={fgPos[0]} y={fgPos[1] - 26} textAnchor="middle" className="iso-node-value">
            {snapshot.metrics.completed_units} u
          </text>
          <text x={fgPos[0]} y={fgPos[1] + 30} textAnchor="middle" className="iso-node-caption">FINISHED GOODS</text>
        </g>

        {/* Quality Inspection Station (QC-1) */}
        <g>
          <IsoBox
            cx={qcPos[0]} cy={qcPos[1]} w={64} d={34} h={30}
            top={snapshot.qc.status === "ACTIVE" ? "#eff6ff" : "#fef3c7"}
            left="#bfdbfe"
            right="#60a5fa"
            stroke="#1d4ed8"
          />
          <circle cx={qcPos[0] + 14} cy={qcPos[1] - 28} r={4} fill={snapshot.qc.status === "ACTIVE" ? "#22c55e" : "#f59e0b"} />
          <text x={qcPos[0]} y={qcPos[1] - 42} textAnchor="middle" className="iso-machine-title">QC-1</text>
          <text x={qcPos[0]} y={qcPos[1] + 30} textAnchor="middle" className="iso-node-caption">
            QA {snapshot.qc.pass_rate_pct.toFixed(0)}%
          </text>
        </g>

        {/* Routing Junction Nodes */}
        {snapshot.junctions.map((j: Junction) => {
          const [jx, jy] = iso(...NODE_POS[j.id], 4);
          const active = j.divert_a_to_b || j.divert_b_to_a;
          return (
            <g key={j.id}>
              <circle cx={jx} cy={jy} r={11} fill={active ? "#0284c7" : "#f8fafc"} stroke={active ? "#0369a1" : "#475569"} strokeWidth={2} />
              <text x={jx} y={jy + 3.5} textAnchor="middle" fontSize="8.5" fontWeight="700" fill={active ? "#ffffff" : "#1e293b"}>
                {j.id.split("-")[0]}
              </text>
            </g>
          );
        })}

        {/* Machines (2.5D Isometric Housings + Queue Piles + Status LEDs) */}
        {snapshot.machines.map((m) => {
          const [mx, my] = iso(...NODE_POS[m.id]);
          const pal = statusPalette(m.status);
          const selected = selectedMachineId === m.id;
          const isFailed = m.status === "FAILED";
          const loadPct = Math.round((m.active_batches.length / m.max_wip) * 100);
          return (
            <g
              key={m.id}
              onClick={() => onSelectMachine(m.id)}
              className="iso-machine-group"
              filter={isFailed ? "url(#fault-glow)" : undefined}
            >
              {highlight.includes(m.id) && (
                <ellipse cx={mx} cy={my + 6} rx={52} ry={27} fill="none" stroke="#f59e0b" strokeWidth={3} className="iso-focus-ring" />
              )}
              {selected && (
                <ellipse cx={mx} cy={my + 6} rx={44} ry={22} fill="none" stroke="#2563eb" strokeWidth={2.5} strokeDasharray="5 3" />
              )}
              <IsoBox
                cx={mx} cy={my} w={74} d={38} h={34}
                top={pal.top} left={pal.left} right={pal.right}
                stroke={selected ? "#1d4ed8" : pal.stroke}
                strokeWidth={selected ? 2.2 : 1.5}
              />
              {/* Machine roof console & LED */}
              <circle cx={mx + 16} cy={my - 32} r={4.5} fill={pal.led} className={isFailed ? "pulse-fault" : ""} />
              <text x={mx} y={my - 37} textAnchor="middle" className="iso-machine-title" fill={pal.text}>
                {m.id.split("-")[0]}
              </text>
              <text x={mx} y={my - 26} textAnchor="middle" className="iso-machine-sub" fill={pal.text}>
                {m.temperature_c.toFixed(0)}°C · {loadPct}%
              </text>

              {/* Input Queue Stack Indicators */}
              {m.queue.length > 0 && (
                <g transform={`translate(${mx - 36}, ${my - 8})`}>
                  {m.queue.slice(0, 6).map((bid, qIdx) => (
                    <rect
                      key={bid}
                      x={-qIdx * 6}
                      y={-qIdx * 3}
                      width={9}
                      height={7}
                      rx={1.5}
                      fill={m.queue.length > m.max_queue ? "#dc2626" : "#f59e0b"}
                      stroke="#1e293b"
                      strokeWidth={0.8}
                    />
                  ))}
                </g>
              )}

              {/* Failure Alert Pill */}
              {isFailed && (
                <g transform={`translate(${mx}, ${my - 54})`}>
                  <rect x={-36} y={-11} width={72} height={17} rx={4} fill="#b91c1c" />
                  <text x={0} y={0.5} textAnchor="middle" fontSize="9" fontWeight="700" fill="#ffffff">
                    OFFLINE · FAULT
                  </text>
                </g>
              )}
              <text x={mx} y={my + 32} textAnchor="middle" className="iso-node-caption">
                {m.name.replace(/ A$| B$/, "")} ({m.queue.length}/{m.max_queue} q)
              </text>
            </g>
          );
        })}

        {/* Moving & Blocked Product Batches on Conveyor Belts */}
        {snapshot.batches
          .filter((b) => b.location_type === "conveyor")
          .map((batch) => {
            const belt = snapshot.conveyors.find((c) => c.id === batch.location_id);
            if (!belt) return null;
            const pts = beltPathPoints(belt);
            const [bx, by] = pointAlongPolyline(pts, batch.progress);
            const fill = skuColor(batch.sku, batch.status);
            return (
              <g key={batch.id} className="iso-batch" style={{ transform: `translate(${bx}px, ${by - 7}px)` }}>
                <polygon points="0,-7 9,-2.5 0,2 -9,-2.5" fill={fill} stroke="#0f172a" strokeWidth={0.9} />
                <polygon points="-9,-2.5 0,2 0,8 -9,3.5" fill={fill} fillOpacity={0.85} stroke="#0f172a" strokeWidth={0.9} />
                <polygon points="0,2 9,-2.5 9,3.5 0,8" fill={fill} fillOpacity={0.68} stroke="#0f172a" strokeWidth={0.9} />
                {batch.status === "blocked" && (
                  <circle cx={0} cy={-11} r={3} fill="#ef4444" stroke="#ffffff" strokeWidth={1} />
                )}
              </g>
            );
          })}
      </svg>

      {showLegend && <div className="iso-legend">
        <span><i style={{ background: "#16a34a" }} /> Operational</span>
        <span><i style={{ background: "#dc2626" }} /> Failed / Jammed</span>
        <span><i style={{ background: "#f59e0b" }} /> Overloaded / Queued</span>
        <span><i style={{ background: "#0284c7" }} /> Rerouted Crossover</span>
        <span><i style={{ background: "#2563eb" }} /> PCB-CTRL</span>
        <span><i style={{ background: "#0d9488" }} /> SENSOR-MOD</span>
        <span><i style={{ background: "#4f46e5" }} /> PWR-BOARD</span>
      </div>}
    </div>
  );
}
