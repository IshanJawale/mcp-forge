"use client";

import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { PHASES, currentPhase, deriveSteps, runCounts } from "./steps";
import type { Step } from "./steps";
import { AGENT_MODEL, useMission } from "./use-mission";
import type { ObjectiveEntry, SessionEvent, SessionInfo, SessionResult } from "../factory-types";
import { str } from "../lib/api";
import { ThemeToggle } from "../theme";
import { forgeFonts } from "../fonts";

const PLANT_URL = "http://localhost:3200";

function scenarioLabel(entry: ObjectiveEntry): string {
  const fault = entry.scenario?.find((s) => s.action === "fault");
  return fault ? `${str(fault.machine_id)} ${str(fault.mode)}` : "no fault";
}

function clock(ts: string, start: string | undefined): string {
  const t = Date.parse(ts), t0 = start ? Date.parse(start) : NaN;
  if (Number.isNaN(t) || Number.isNaN(t0)) return "";
  const sec = Math.max(0, Math.round((t - t0) / 1000));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}

function StepLine({ step, start }: { step: Step; start?: string }) {
  const [open, setOpen] = useState(false);
  if (step.kind === "phase") {
    return (
      <li className="mc-phase-row">
        <span>{step.title}</span><small>{step.detail}</small>
      </li>
    );
  }
  const canOpen = !!step.detail && step.detail !== step.title;
  return (
    <li className={`mc-step ${step.tone}${open ? " open" : ""}`}>
      <button type="button" className="mc-step-line" onClick={() => canOpen && setOpen((o) => !o)}
              aria-expanded={canOpen ? open : undefined} title={canOpen ? "Show details" : undefined}>
        <time>{clock(step.ts, start)}</time>
        <i className="mc-dot" aria-hidden="true" />
        {step.agent !== "lead" && <b className="mc-agent">{step.agent}</b>}
        <span className="mc-step-text">{step.title}</span>
        {step.count > 1 && <b className="mc-count">×{step.count}</b>}
      </button>
      {open && <pre className="mc-step-detail">{step.detail}</pre>}
    </li>
  );
}

function RunCard({ session, events, result }: { session: SessionInfo; events: SessionEvent[]; result: SessionResult | null }) {
  const steps = useMemo(() => deriveSteps(events), [events]);
  const counts = useMemo(() => runCounts(events), [events]);
  const phase = currentPhase(events);
  const running = session.status === "RUNNING";
  const start = events.find((e) => e.type === "session.started")?.ts ?? events[0]?.ts;
  const reached = PHASES.indexOf(phase as (typeof PHASES)[number]);
  const pass = result?.verifier?.success;
  const status = running ? "RUNNING" : result?.verifier ? (pass ? "PASS" : "FAIL") : session.status;
  const tone = running ? "info" : pass ? "ok" : "bad";

  const score = result?.verifier?.score;

  return (
    <article className="mc-run mc-frame" aria-label="Agent run">
      <header className="mc-run-head">
        <span className={`mc-orb${running ? " busy" : ""}`} aria-hidden="true" />
        <div className="mc-run-title">
          <span className="mc-kicker"><i>02</i>Run · {session.session_id.slice(0, 8)}</span>
          <strong>FORGE</strong>
          <span>{running ? `Working · ${phase.toLowerCase()}` : `Finished · ${result?.outcome ?? session.status.toLowerCase()}`}</span>
        </div>
        <b className={`mc-pill ${tone}`}>{status}</b>
      </header>
      <ol className="mc-phases" aria-label="Run phases">
        {PHASES.map((p, i) => {
          const done = i < reached || (!running && i === reached);
          const now = !done && i === reached;
          return (
            <li key={p} className={done ? "done" : now ? "now" : ""} aria-current={now ? "step" : undefined}>
              <i>{String(i + 1).padStart(2, "0")}</i><span>{p.toLowerCase()}</span>
            </li>
          );
        })}
      </ol>
      <p className="mc-counters">
        <span><b>{counts.docs}</b> doc chunks scanned</span>
        <span><b>{counts.subagents}</b> subagents</span>
        <span><b>{counts.tools.length}</b> MCP tool{counts.tools.length === 1 ? "" : "s"}{counts.tools.length ? `: ${counts.tools.join(", ")}` : ""}</span>
        <span><b>{counts.tests}</b> test runs</span>
        <span><b>{counts.repairs}</b> repairs</span>
      </p>
      <ol className="mc-steps">
        {steps.map((s) => <StepLine key={s.key} step={s} start={start} />)}
        {running && (
          <li className="mc-step working">
            <span className="mc-typing" aria-label="FORGE is working"><i /><i /><i /></span>
            <span className="mc-step-text">{steps.length ? "Working on the next step…" : "Starting the agent…"}</span>
          </li>
        )}
      </ol>
      {session.status === "ERROR" && <p className="mc-run-error">{session.error ?? "The session failed."}</p>}
      {result && (
        <section className={`mc-verdict mc-frame ${result.verifier ? (pass ? "ok" : "bad") : "mute"}`} aria-label="Verifier verdict">
          <div className="mc-verdict-head">
            <span className="mc-kicker"><i>03</i>Hidden verifier</span>
            <strong className="mc-stamp">{result.verifier ? (pass ? "PASS" : "FAIL") : "NOT RUN"}</strong>
            {typeof score === "number" && <span className="mc-score"><b>{score.toFixed(2)}</b><small>score</small></span>}
          </div>
          <span className="mc-verdict-meta">outcome {result.outcome} · {result.metrics.steps} steps · {result.metrics.generated_tokens.toLocaleString()} tokens · {result.metrics.repairs} repairs · {result.metrics.subagents} subagents</span>
          {!!result.verifier?.checks?.length && (
            <ul>{result.verifier.checks.map((c) => <li key={c.name} className={c.passed ? "ok" : "bad"}>{c.passed ? "✓" : "✗"} {c.name}{c.detail ? <small> · {c.detail}</small> : null}</li>)}</ul>
          )}
        </section>
      )}
    </article>
  );
}

export default function MissionControl() {
  const m = useMission();
  const [input, setInput] = useState("");
  const [scenario, setScenario] = useState("");
  const thread = useRef<HTMLDivElement | null>(null);
  const pinned = useRef(true);

  const launchable = m.objectives.filter((o) => o.kind === "action");
  const pick = scenario || launchable[0]?.id || "__blank";
  const recommended = m.env && m.objectives.find((o) => o.kind === "action" && JSON.stringify(o.scenario) === JSON.stringify(m.env!.app.scenario));
  const providerName = m.env?.agent?.provider === "baseten" ? "Baseten cloud" : "Local GPU";
  const providers = m.providers.length ? m.providers : [{ id: "local" as const, label: "Local GPU", detail: "llama.cpp on this machine", available: true }];

  // Follow the stream while the reader is at the bottom; leave them alone once they scroll up to read.
  useLayoutEffect(() => {
    const el = thread.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [m.events.length, m.messages.length, m.session?.status, m.result]);
  useEffect(() => {
    const el = thread.current;
    if (!el) return;
    const onScroll = () => { pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80; };
    el.addEventListener("scroll", onScroll);
    return () => el.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <div className={`mc-root forge ${forgeFonts}`}>
      <header className="mc-top">
        <div className="mc-brand">
          <span className={`mc-orb xs${m.running ? " busy" : ""}`} aria-hidden="true" />
          <Link href="/" className="mc-wordmark" title="Back to the FORGE landing page">FORGE</Link>
          <span className="mc-crumb">Mission Control</span>
        </div>
        <div className="mc-top-actions">
          {m.env && <span className="mc-pill ghost" title={`Environment ${m.env.env_id}`}>Agent · {m.env.agent?.model ?? AGENT_MODEL} · {providerName}</span>}
          <a className="mc-link" href={PLANT_URL} target="_blank" rel="noreferrer" title="The plant runs in its own isolated environment, with its own app">Plant Operations ↗</a>
          {m.env && <button className="mc-btn" disabled={m.locked} onClick={() => void m.teardown()}>Tear down</button>}
          <ThemeToggle />
        </div>
      </header>
      {m.error && <div role="alert" className="mc-alert">{m.error}</div>}

      <div className="mc-thread" ref={thread}>
        <div className="mc-col">
          {!m.envId ? (
            <section className="mc-hero" aria-label="Start">
              <div className="mc-hero-copy">
                <span className="mc-kicker"><i>01</i>Agent console</span>
                <h1>What should<br />FORGE fix?</h1>
                <p>
                  FORGE reads the plant&apos;s docs, builds the MCP tool it is missing, tests it in a sandbox against staging, then acts.
                  Every step shows up here. The plant is a separate application in its own isolated environment; the agent only reaches
                  its public API. Watch the plant in <a href={PLANT_URL} target="_blank" rel="noreferrer">Plant Operations</a>.
                </p>
              </div>
              <div className="mc-start mc-frame">
                <span className="mc-label"><i>01</i>Model</span>
                <div className="mc-provider" role="radiogroup" aria-label="Model provider">
                  {providers.map((p) => (
                    <button key={p.id} role="radio" aria-checked={m.provider === p.id} disabled={!p.available || !!m.busy}
                            className={m.provider === p.id ? "on" : ""} onClick={() => m.setProvider(p.id)}
                            title={p.available ? p.detail : "Add BASETEN_API_KEY to .env, then restart the Control API"}>
                      <strong>{p.label}</strong><small>{p.detail}</small>
                    </button>
                  ))}
                </div>
                <span className="mc-label" id="mc-scenario-label"><i>02</i>Plant scenario</span>
                <div className="mc-scenarios" role="radiogroup" aria-labelledby="mc-scenario-label">
                  {launchable.map((o) => (
                    <button key={o.id} role="radio" aria-checked={pick === o.id} disabled={!!m.busy}
                            className={pick === o.id ? "on" : ""} onClick={() => setScenario(o.id)}>
                      <span className="mc-scn-fault"><i aria-hidden="true" />{scenarioLabel(o)}</span>
                      <strong>{o.title}</strong>
                      {o.task && <small>{o.task}</small>}
                    </button>
                  ))}
                  <button role="radio" aria-checked={pick === "__blank"} disabled={!!m.busy}
                          className={pick === "__blank" ? "on" : ""} onClick={() => setScenario("__blank")}>
                    <span className="mc-scn-fault calm"><i aria-hidden="true" />no fault</span>
                    <strong>Healthy plant</strong>
                    <small>Start with nothing broken and tell the agent what to do.</small>
                  </button>
                </div>
                <span className="mc-label"><i>03</i>Launch</span>
                <button className="mc-btn primary big" disabled={!!m.busy || !m.objectives.length}
                        onClick={() => void m.launch(pick === "__blank" ? null : launchable.find((o) => o.id === pick) ?? null)}>
                  {m.busy ? `${m.busy}…` : "Start the plant and the agent"}
                </button>
                <p className="mc-fine">
                  {m.provider === "baseten"
                    ? "Prompts leave this machine: the agent's model calls go through a key-holding gateway container to Baseten. The agent still has no internet and never sees the key."
                    : "Two isolated environments start: the plant (live + staging) and the agent (harness, sandbox broker). They share only the plant's public API."}
                </p>
              </div>
            </section>
          ) : (
            <>
              {!m.session && m.messages.length === 0 && (
                <div className="mc-msg bot"><span className="mc-orb sm" aria-hidden="true" /><p>The plant and the agent are running in separate isolated environments. Tell me what is wrong, or pick a suggestion below.</p></div>
              )}
              {m.messages.map((t) => (
                <div key={t.id} className={`mc-msg ${t.role === "user" ? "me" : "bot"}`}>
                  {t.role !== "user" && <span className="mc-orb sm" aria-hidden="true" />}
                  <div>
                    <p>{t.text}</p>
                    {t.choices && <div className="mc-chips">{t.choices.map((c) => <button key={c.id} disabled={!m.canRun} onClick={() => void m.runObjective(c.id, c.title)}>{c.title}</button>)}</div>}
                  </div>
                </div>
              ))}
              {m.session && <RunCard session={m.session} events={m.events} result={m.result} />}
            </>
          )}
        </div>
      </div>

      {m.envId && (
        <footer className="mc-composer">
          <div className="mc-col">
            {m.canRun && (
              <div className="mc-chips">
                {recommended && <button className="primary" onClick={() => void m.runObjective(recommended.id, recommended.title)}>▶ {recommended.title}</button>}
                {m.objectives.filter((o) => o !== recommended).map((o) => (
                  <button key={o.id} onClick={() => void m.runObjective(o.id, o.title)}>{o.title}</button>
                ))}
              </div>
            )}
            <form className="mc-input" onSubmit={(e) => { e.preventDefault(); void m.sendChat(input); setInput(""); }}>
              <input value={input} disabled={!m.canRun} onChange={(e) => setInput(e.target.value)} aria-label="Message FORGE"
                     placeholder={m.canRun ? "Describe the problem, e.g. “M2 overheated, recover production”"
                       : m.running ? "FORGE is working…"
                       : m.busy ? `${m.busy}…`
                       : "Run finished. Tear down and start fresh environments for a new run."} />
              <button disabled={!input.trim() || !m.canRun} aria-label="Send">
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
              </button>
            </form>
          </div>
        </footer>
      )}
    </div>
  );
}
