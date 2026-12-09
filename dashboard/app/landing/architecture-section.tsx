"use client";

import React, { useRef, useState } from "react";
import { PHASES, RUNTIME } from "./content";
import { useInView } from "./hooks";
import { SectionHead } from "./ui";

/** Seconds each phase stays up while the stepper auto-advances (CSS animation `lp-fill`, see landing.css). */
const PHASE_SECONDS = 5;

const node = (name: string) => RUNTIME.find((n) => n.name === name)!;

/** One block of the runtime diagram. */
function Node({ name }: { name: string }) {
  const n = node(name);
  return (
    <li className="lp-node lp-frame">
      <p className="lp-mono lp-node-where">{n.where}</p>
      <h4 className="lp-node-name">{n.name}</h4>
      <p className="lp-node-text">{n.text}</p>
    </li>
  );
}

function PhaseStepper() {
  const [active, setActive] = useState(0);
  const [hold, setHold] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const tabs = useRef<Array<HTMLButtonElement | null>>([]);
  const inView = useInView(boxRef);
  const running = inView && !hold;

  const go = (i: number, focus = false) => {
    const next = (i + PHASES.length) % PHASES.length;
    setActive(next);
    if (focus) tabs.current[next]?.focus();
  };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); go(active + 1, true); }
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); go(active - 1, true); }
    else if (e.key === "Home") { e.preventDefault(); go(0, true); }
    else if (e.key === "End") { e.preventDefault(); go(PHASES.length - 1, true); }
  };

  const phase = PHASES[active];
  return (
    <div ref={boxRef} className="lp-phases" data-reveal
         onMouseEnter={() => setHold(true)} onMouseLeave={() => setHold(false)}
         onFocus={() => setHold(true)} onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setHold(false); }}>
      <div className="lp-tabs" role="tablist" aria-label="The six phases of a run" onKeyDown={onKey}>
        {PHASES.map((p, i) => (
          <button key={p.id} ref={(el) => { tabs.current[i] = el; }} type="button" role="tab" id={`lp-tab-${i}`}
                  aria-selected={i === active} aria-controls="lp-phase-panel" tabIndex={i === active ? 0 : -1}
                  className={i === active ? "is-active" : ""}
                  onClick={() => go(i)} onMouseEnter={() => setActive(i)}>
            <span className="lp-mono lp-tab-n">{String(i + 1).padStart(2, "0")}</span>
            <span className="lp-tab-id">{p.id}</span>
            {i === active && (
              <i className="lp-fill" key={`${i}-fill`} aria-hidden="true"
                 style={{ animationDuration: `${PHASE_SECONDS}s`, animationPlayState: running ? "running" : "paused" }}
                 onAnimationEnd={(e) => { if (e.target === e.currentTarget) go(active + 1); }} />
            )}
          </button>
        ))}
      </div>
      <div className="lp-phase-panel" role="tabpanel" id="lp-phase-panel" aria-labelledby={`lp-tab-${active}`} tabIndex={0}>
        <span className="lp-phase-word lp-display" aria-hidden="true" key={phase.id}>{phase.id}</span>
        <p className="lp-mono lp-phase-count" aria-hidden="true">{String(active + 1).padStart(2, "0")} / {String(PHASES.length).padStart(2, "0")}</p>
        <p className="lp-phase-text" key={`t-${phase.id}`}>{phase.text}</p>
      </div>
    </div>
  );
}

export default function ArchitectureSection() {
  const app = node("App environment");
  return (
    <section className="lp-section lp-arch" aria-labelledby="architecture">
      <div className="lp-wrap">
        <SectionHead id="architecture" index="02" label="Architecture" title="Six phases inside an isolated runtime" bgWord="SYSTEM" />

        <h3 className="lp-mono lp-sub" data-reveal>The run, phase by phase</h3>
        <PhaseStepper />

        <h3 className="lp-mono lp-sub lp-sub--gap" data-reveal>The isolated runtime</h3>
        <div className="lp-runtime" data-reveal>
          <div className="lp-zone lp-zone--control">
            <h4 className="lp-zone-name lp-mono">Control plane</h4>
            <ul className="lp-nodes lp-nodes--3">
              <Node name="Sandbox Broker" />
              <Node name="Hidden verifier" />
              <Node name="Mission Control" />
            </ul>
          </div>
          <div className="lp-split">
            <div className="lp-zone lp-zone--agent">
              <h4 className="lp-zone-name lp-mono">Agent environment</h4>
              <ul className="lp-nodes lp-nodes--2">
                <Node name="Harness" />
                <Node name="llama.cpp" />
              </ul>
            </div>
            <div className="lp-boundary" role="note">
              <span className="lp-rule lp-mono"><b>Rule</b> agent reaches only the public API</span>
              <i aria-hidden="true" />
            </div>
            <div className="lp-zone lp-zone--app">
              <h4 className="lp-zone-name lp-mono">App environment</h4>
              <div className="lp-app lp-frame">
                <p className="lp-mono lp-node-where">{app.where}</p>
                <div className="lp-app-pair">
                  <span className="lp-chip lp-mono">live</span>
                  <span className="lp-chip lp-mono">staging</span>
                </div>
                <p className="lp-node-text">{app.text}</p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
