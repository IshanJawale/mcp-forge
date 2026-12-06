"use client";

import { useEffect, useState } from "react";
import { formatTime, machines, movedJobs, orderStatus, schedulePercent, shift } from "./factory-data";
import type { MachineId, Snapshot } from "./factory-data";

function Machine({ id, name, down }: { id: MachineId; name: string; down: boolean }) {
  return <div className={`machine ${down ? "machine-down" : ""}`}>
    <strong>{id}</strong><span>{name}</span>
    <small>{down ? "Down" : "Available"}</small>
  </div>;
}

function Floor({ frame }: { frame: Snapshot }) {
  return <section aria-labelledby="floor-heading" className="panel floor">
    <header className="panel-heading"><h2 id="floor-heading">Factory floor</h2>
      <span>{frame.down.length} machine{frame.down.length === 1 ? "" : "s"} down</span></header>
    <div className="production">
      <div className="zone">Raw materials</div>
      <div className="production-lines">
        {(["A", "B"] as const).map((line) => <div className="production-line" key={line}>
          <span>Line {line}</span>
          {machines.filter((machine) => machine.line === line).map((machine) =>
            <Machine key={machine.id} {...machine} down={frame.down.includes(machine.id)} />)}
        </div>)}
      </div>
      <div className="zone">Quality control</div>
      <div className="zone">Finished goods</div>
    </div>
    <div className="floor-footer">
      <Machine id="M7" name="Backup CNC" down={frame.down.includes("M7")} />
      <ul className="agvs" aria-label="Transport vehicles">
        {frame.agvs.map((agv) => <li key={agv.id}><strong>{agv.id}</strong>
          <span>{agv.location}</span><small>{agv.status} · {agv.battery}%</small></li>)}
      </ul>
    </div>
  </section>;
}

function Schedule({ frame, moved }: { frame: Snapshot; moved: Set<string> }) {
  const marks = Array.from({ length: 6 }, (_, index) => shift.start + index * 120);
  const peak = schedulePercent(shift.peakStart);
  return <section aria-labelledby="schedule-heading" className="panel schedule">
    <header className="panel-heading"><h2 id="schedule-heading">Production schedule</h2>
      <span>All times IST</span></header>
    <div className="schedule-scroll" tabIndex={0} role="region" aria-label="Scrollable machine schedule">
      <div className="gantt">
        <div className="gantt-row gantt-time"><span />
          <div className="gantt-track">
            {marks.map((minute) => <span key={minute} style={{ left: `${schedulePercent(minute)}%` }}>
              {formatTime(minute)}</span>)}
          </div>
        </div>
        {machines.map((machine) => <div className="gantt-row" key={machine.id}>
          <span className={frame.down.includes(machine.id) ? "text-danger" : ""}>{machine.id}</span>
          <div className="gantt-track" style={{ background: `linear-gradient(to right, transparent ${peak}%, var(--peak) ${peak}%)` }}>
            {frame.jobs.filter((job) => job.machine === machine.id).map((job) =>
              <span key={job.id} className={`job ${job.blocked ? "job-blocked" : ""} ${moved.has(job.id) ? "job-moved" : ""}`}
                style={{ left: `${schedulePercent(job.start)}%`,
                  width: `${schedulePercent(job.end) - schedulePercent(job.start)}%` }}
                title={`${job.id} · ${machine.id} · ${formatTime(job.start)}–${formatTime(job.end)} IST${job.blocked ? " · Blocked" : ""}${moved.has(job.id) ? " · Moved" : ""}`}>
                {job.id}<span className="sr-only"> {formatTime(job.start)} to {formatTime(job.end)}
                  {job.blocked ? ", blocked" : ""}{moved.has(job.id) ? ", moved" : ""}</span>
              </span>)}
          </div>
        </div>)}
      </div>
    </div>
    <div className="legend"><span><i /> Scheduled</span><span><i className="blocked" /> Blocked</span>
      <span><i className="moved" /> Changed this step</span><span><i className="peak" /> Peak tariff</span></div>
  </section>;
}

function ProjectedOutcomes({ frame, energyScale }: { frame: Snapshot; energyScale: number }) {
  const ratio = 100 * frame.peakWh / shift.energyBudgetWh;
  const overBudget = ratio > 100;
  return <aside className="outcomes" aria-label="Projected outcomes">
    <section className="panel energy" aria-labelledby="energy-heading">
      <header className="panel-heading"><h2 id="energy-heading">Projected peak energy</h2></header>
      <div className="energy-number"><strong>{(frame.peakWh / 1000).toFixed(1)}</strong><span> kWh</span></div>
      <div className="energy-gauge">
        <meter min={0} max={energyScale} value={frame.peakWh} aria-label="Projected peak energy"
          aria-valuetext={`${(frame.peakWh / 1000).toFixed(1)} kWh of a ${shift.energyBudgetWh / 1000} kWh budget`}
          className={overBudget ? "over-budget" : ""} />
        <span aria-hidden="true" style={{ left: `${100 * shift.energyBudgetWh / energyScale}%` }} />
      </div>
      <div className="energy-label"><span>{shift.energyBudgetWh / 1000} kWh budget</span>
        <strong className={overBudget ? "text-danger" : ""}>{Math.round(ratio)}%</strong></div>
      <p>{formatTime(shift.peakStart)}–{formatTime(shift.peakEnd)} IST · Peak tariff window</p>
    </section>
    <section className="panel orders" aria-labelledby="orders-heading">
      <header className="panel-heading"><h2 id="orders-heading">Work order projection</h2></header>
      <ul>{frame.orders.map((order) => <li key={order.id}>
        <div><strong>{order.id}</strong><span>{order.product}</span></div>
        <span className={orderStatus(order) === "On time" ? "status on-time" : "status at-risk"}>{orderStatus(order)}</span>
        <small>Due {formatTime(order.due)} · {order.projected === null ? "No finish projected"
          : `Projected ${formatTime(order.projected)}`}</small>
      </li>)}</ul>
    </section>
  </aside>;
}

export default function FactoryReplay({ frames }: { frames: Snapshot[] }) {
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const frame = frames[index];
  const isLast = index === frames.length - 1;
  const moved = movedJobs(frames[index - 1], frame);
  const energyScale = Math.max(shift.energyBudgetWh, ...frames.map((item) => item.peakWh)) * 1.08;

  useEffect(() => {
    if (!playing || isLast) return;
    const timer = setTimeout(() => {
      setIndex(index + 1);
      if (index + 1 === frames.length - 1) setPlaying(false);
    }, 1800);
    return () => clearTimeout(timer);
  }, [playing, index, isLast, frames.length]);

  function seek(next: number) {
    setPlaying(false);
    setIndex(next);
  }

  return <>
    <header className="topbar"><span className="brand">FORGE</span><span className="topbar-separator" />
      <span>FactorySim</span><span className="mode">Fixture replay</span></header>
    <main>
      <section className="hero" aria-labelledby="page-heading">
        <p className="plant">Kestrel Components · Pune</p>
        <h1 id="page-heading">M4 recovery</h1>
        <p>Reroute jobs from the failed machine and keep orders on time within the peak energy budget.</p>
      </section>
      <section className="replay panel" aria-labelledby="replay-heading">
        <div className="replay-head"><div><h2 id="replay-heading">{frame.event}</h2>
          <p aria-live="polite">{frame.description}</p></div>
          <div className="controls" aria-label="Replay controls">
            <button aria-label="Previous snapshot" onClick={() => seek(index - 1)} disabled={index === 0}>Prev</button>
            <button className="play" onClick={() => {
              if (isLast) setIndex(0);
              setPlaying(!playing);
            }}>{playing ? "Pause" : isLast ? "Replay" : "Play"}</button>
            <button aria-label="Next snapshot" onClick={() => seek(index + 1)} disabled={isLast}>Next</button>
          </div>
        </div>
        <div className="steps" aria-label="Snapshots">
          {frames.map((item, position) => <button key={item.id} aria-current={index === position ? "step" : undefined}
            onClick={() => seek(position)}>{item.event}</button>)}
        </div>
      </section>
      <div className="dashboard-grid"><div className="plant-views"><Floor frame={frame} />
        <Schedule frame={frame} moved={moved} /></div><ProjectedOutcomes frame={frame} energyScale={energyScale} /></div>
    </main>
  </>;
}
