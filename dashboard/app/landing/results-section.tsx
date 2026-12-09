"use client";

import React from "react";
import { FINDINGS, PROMPT_EVAL, RUNS, STATS } from "./content";
import { cssVars } from "./hooks";
import { CountUp, SectionHead } from "./ui";

const RESULT_LABEL: Record<string, string> = { pass: "pass", partial: "partial", scripted: "scripted" };

function Bar({ pct, tone = "accent" }: { pct: number; tone?: "accent" | "cyan" }) {
  return (
    <span className={`lp-bar lp-bar--${tone}`} aria-hidden="true">
      <i style={cssVars({ "--w": `${pct}%` })} />
    </span>
  );
}

export default function ResultsSection() {
  const [, , cSlots, cTests, cDebug] = PROMPT_EVAL.columns;
  return (
    <section className="lp-section lp-results" aria-labelledby="results">
      <div className="lp-wrap">
        <SectionHead id="results" index="03" label="Results" title="What a 4B model on a laptop GPU can do" bgWord="RESULTS" />

        <ul className="lp-stats">
          {STATS.map((s, i) => (
            <li key={s.label} className="lp-stat lp-frame" data-reveal style={cssVars({ "--d": i * 90 })}>
              <p className="lp-stat-value lp-display"><CountUp value={s.value} /></p>
              <p className="lp-stat-label">{s.label}</p>
              <p className="lp-stat-note lp-mono">{s.note}</p>
            </li>
          ))}
        </ul>

        <h3 className="lp-mono lp-sub" data-reveal>Prompt evaluation</h3>
        <p className="lp-caption" data-reveal>{PROMPT_EVAL.caption}</p>
        <div className="lp-eval" data-reveal>
          <div className="lp-eval-head lp-mono" aria-hidden="true">
            <span>{PROMPT_EVAL.columns[0]}</span>
            <span>{cSlots}</span>
            <span>{cTests}</span>
            <span>{cDebug}</span>
          </div>
          <ul className="lp-eval-rows">
            {PROMPT_EVAL.rows.map((r) => (
              <li key={r.model} className={`lp-eval-row${r.primary ? " is-primary" : ""}`}>
                <div className="lp-eval-model">
                  <p className="lp-eval-name">{r.model}</p>
                  <p className="lp-mono lp-eval-quant">
                    {r.quant}
                    {r.primary && <span className="lp-badge lp-badge--accent">primary model</span>}
                  </p>
                </div>
                <div className="lp-eval-cell">
                  <span className="lp-mono lp-cell-label">{cSlots}</span>
                  <Bar pct={r.slots} />
                  <span className="lp-eval-val lp-mono">{r.slots}%</span>
                </div>
                <div className="lp-eval-cell">
                  <span className="lp-mono lp-cell-label">{cTests}</span>
                  <Bar pct={(r.tests / PROMPT_EVAL.total) * 100} tone="cyan" />
                  <span className="lp-eval-val lp-mono">{r.tests} / {PROMPT_EVAL.total}</span>
                </div>
                <div className="lp-eval-cell lp-eval-debug">
                  <span className="lp-mono lp-cell-label">{cDebug}</span>
                  <span className="lp-eval-val lp-mono">{r.debugger}</span>
                </div>
              </li>
            ))}
          </ul>
        </div>

        <h3 className="lp-mono lp-sub lp-sub--gap" data-reveal>Findings</h3>
        <ul className="lp-cards lp-cards--4">
          {FINDINGS.map((f, i) => (
            <li key={f.title} className="lp-card lp-frame" data-reveal style={cssVars({ "--d": i * 90 })}>
              <span className="lp-card-n lp-mono">F{i + 1}</span>
              <h4 className="lp-card-k">{f.title}</h4>
              <p className="lp-card-v">{f.text}</p>
            </li>
          ))}
        </ul>

        <h3 className="lp-mono lp-sub lp-sub--gap" data-reveal>FactorySim runs</h3>
        <ul className="lp-runs">
          {RUNS.map((r, i) => (
            <li key={r.objective} className={`lp-run lp-run--${r.result}`} data-reveal style={cssVars({ "--d": i * 60 })}>
              <span className="lp-run-n lp-mono">{String(i + 1).padStart(2, "0")}</span>
              <div className="lp-run-main">
                <p className="lp-run-name">{r.objective}<span className="lp-mono lp-run-kind">{r.kind}</span></p>
                <p className="lp-run-detail">{r.detail}</p>
              </div>
              <div className="lp-run-badge">
                <span className={`lp-badge lp-badge--${r.result}`}>{RESULT_LABEL[r.result] ?? r.result}</span>
                {r.result === "scripted" && <span className="lp-mono lp-run-note">demo playbook, not a result</span>}
              </div>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
