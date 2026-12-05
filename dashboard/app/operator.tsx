"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { appendEvent, summarizeEvents } from "./events";
import type { RunEvent } from "./events";

type Environment = { env_id: string; state: string; error?: string; row_counts: Record<string, number> };
type Objective = { id: string; title: string; task: string; level: string; kind: string };
type Session = { session_id: string; env_id: string; objective_id: string; status: string; paused: boolean; error?: string };
type Revision = { version: string; lifecycle: string; revision: { spec: unknown; slots: Record<string, string>; report: unknown } };
type Report = { outcome: string; metrics: Record<string, number> };
type Aggregation = Record<string, { n: number; passes: number; errors: number; success_rate: number | null;
  levels: Record<string, number | null> }>;

async function request<T>(path: string, body?: unknown, method = body ? "POST" : "GET"): Promise<T> {
  const response = await fetch("/control" + path, {
    method, headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined, cache: "no-store",
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The Control API could not complete the request.");
  return data;
}

function asMessage(error: unknown) {
  return error instanceof Error ? error.message : "The Control API is unavailable.";
}

function percent(value: number | null | undefined) {
  return value == null ? "—" : `${Math.round(value * 100)}%`;
}

export default function Operator() {
  const [environment, setEnvironment] = useState<Environment | null>(null);
  const [seed, setSeed] = useState("42");
  const [version, setVersion] = useState("v1");
  const [model, setModel] = useState("builder-small");
  const [config, setConfig] = useState("F");
  const [stepBudget, setStepBudget] = useState(60);
  const [objectives, setObjectives] = useState<Objective[]>([]);
  const [objective, setObjective] = useState("");
  const [history, setHistory] = useState<Session[]>([]);
  const [session, setSession] = useState<Session | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [logs, setLogs] = useState("");
  const [docText, setDocText] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [toolNames, setToolNames] = useState<string[]>([]);
  const [tool, setTool] = useState("");
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [diff, setDiff] = useState<Record<string, string> | null>(null);
  const [grids, setGrids] = useState<string[]>([]);
  const [aggregation, setAggregation] = useState<Aggregation | null>(null);
  const [runReport, setRunReport] = useState<Report | null>(null);
  const [stats, setStats] = useState<Record<string, number>>({});
  const nextSequence = useRef(0);
  const run = summarizeEvents(events);
  const selected = objectives.find((item) => item.id === objective);
  const active = session?.status === "RUNNING";
  const sessionId = session?.session_id;
  const paused = session?.paused;

  useEffect(() => {
    let valid = true;
    Promise.all([request<Objective[]>("/apps/shopsim/objectives"), request<Session[]>("/sessions"),
      request<string[]>("/results")]).then(([catalogue, runs, summaries]) => {
      if (!valid) return;
      setObjectives(catalogue);
      setObjective(catalogue[0]?.id ?? "");
      setHistory(runs);
      setGrids(summaries);
    }).catch(() => { if (valid) setError("The local Control API is unavailable."); });
    return () => { valid = false; };
  }, []);

  useEffect(() => {
    if (!sessionId || paused) return;
    let valid = true;
    const source = new EventSource(`/control/sessions/${sessionId}/events?from_seq=${nextSequence.current}`);
    source.onmessage = (message) => {
      const event: RunEvent = JSON.parse(message.data);
      nextSequence.current = Math.max(nextSequence.current, event.seq);
      setEvents((current) => appendEvent(current, event));
    };
    source.addEventListener("finished", (message) => {
      source.close();
      const completed: Session = JSON.parse(message.data);
      setSession(completed);
      setHistory((current) => [completed, ...current.filter((item) => item.session_id !== completed.session_id)]);
      request<Environment>(`/environments/${completed.env_id}`).then((state) =>
        setEnvironment((current) => current?.env_id === state.env_id ? state : current)).catch(() => {});
      request<string[]>(`/tools?session_id=${sessionId}`).then((data) => { if (valid) setToolNames(data); }).catch(() => {});
      if (completed.status === "VERIFIED") {
        request<Report>(`/sessions/${sessionId}/result`).then((data) => { if (valid) setRunReport(data); }).catch(() => {});
      }
    });
    return () => { valid = false; source.close(); };
  }, [sessionId, paused]);

  useEffect(() => {
    if (!environment?.env_id) return;
    let valid = true;
    const update = () => request<Record<string, number>>(`/environments/${environment.env_id}/stats`)
      .then((data) => { if (valid) setStats(data); }).catch(() => {});
    void update();
    const interval = active ? setInterval(update, 2000) : undefined;
    return () => { valid = false; clearInterval(interval); };
  }, [environment?.env_id, active]);

  async function act(label: string, action: () => Promise<void>) {
    setBusy(label);
    setError("");
    try { await action(); } catch (error) { setError(asMessage(error)); } finally { setBusy(""); }
  }

  function openRun(next: Session) {
    nextSequence.current = 0;
    setEvents([]);
    setToolNames([]);
    setRevisions([]);
    setDiff(null);
    setTool("");
    setRunReport(null);
    setSession(next);
  }

  async function showTool(name: string) {
    setTool(name);
    if (!name || !sessionId) { setRevisions([]); setDiff(null); return; }
    const path = `/tools/${encodeURIComponent(name)}/versions?session_id=${sessionId}`;
    const result = await request<{ versions: Revision[]; diff: Record<string, string> | null }>(path);
    setRevisions(result.versions);
    const [before, after] = result.versions.slice(-2);
    const patch = before && after
      ? await request<{ diff: Record<string, string> }>(`${path}&before=${before.version}&after=${after.version}`)
      : null;
    setDiff(patch?.diff ?? null);
  }

  return <>
    <header className="topbar"><span className="brand">FORGE</span><span className="topbar-separator" />
      <span>ShopSim Operator</span><Link className="mode" href="/">Factory Control Centre</Link></header>
    <main>
      <header className="hero"><h1>ShopSim operations</h1>
        <p>Launch an isolated environment, run an objective, and review its trace.</p></header>
      {error && <p role="alert" className="operator-error">{error}</p>}
      <div className="operator-grid">
        <section className="panel operator-panel"><h2>Application</h2>
          <label>Seed <input type="number" value={seed} onChange={(e) => setSeed(e.target.value)} /></label>
          <label>API version <select value={version} onChange={(e) => setVersion(e.target.value)}>
            <option>v1</option><option>v2</option></select></label>
          <button className="primary" disabled={!!busy || !!environment} onClick={() => void act("Launching app", async () => {
            setEnvironment(await request<Environment>("/environments", { app: "shopsim", seed: Number(seed), version }));
          })}>Launch app</button>
          {environment && <p>{environment.state} {environment.row_counts.customers ? `· ${environment.row_counts.customers} customers` : ""}</p>}
        </section>
        <section className="panel operator-panel"><h2>Agent</h2>
          <label>Model <select value={model} onChange={(e) => setModel(e.target.value)}>
            <option value="builder-small">Qwen 0.8B</option><option value="builder-large">Qwen 9B</option></select></label>
          <label>Workflow <select value={config} onChange={(e) => setConfig(e.target.value)}>
            <option value="F">Single lead · rules</option>
            <option value="FS">Subagents · rules</option>
            <option value="FSD">Subagents · local decider</option>
            <option value="N">ReAct baseline</option></select></label>
          <label>Step budget <input type="number" min={1} value={stepBudget}
            onChange={(e) => setStepBudget(Math.max(1, Number(e.target.value) || 1))} /></label>
          <button disabled={!!busy || environment?.state !== "APP_READY"} onClick={() => void act("Launching agent", async () => {
            const variant = config + (model === "builder-small" ? "-S" : "-L");
            setEnvironment(await request<Environment>(`/environments/${environment!.env_id}/agent`, {
              model, config: variant, budgets: { steps: stepBudget },
            }));
          })}>Launch agent</button>
        </section>
        <section className="panel operator-panel"><h2>Objective</h2>
          <label>Benchmark task <select value={objective} onChange={(e) => setObjective(e.target.value)}>
            {objectives.map((item) => <option key={item.id} value={item.id}>{item.level} · {item.title}</option>)}</select></label>
          {selected && <p>{selected.task}</p>}
          <button disabled={!!busy || !objective || active || environment?.state !== "AGENT_READY"}
            onClick={() => void act("Starting run", async () => {
              openRun(await request<Session>("/sessions", { env_id: environment!.env_id, objective_id: objective }));
              setEnvironment({ ...environment!, state: "RUNNING" });
            })}>Run objective</button>
        </section>
      </div>
      {environment && <div className="operator-actions">
        <button disabled={!!busy} onClick={() => void act("Reading logs", async () => {
          const container = environment.state === "APP_READY" ? "simapp-live" : "harness";
          const response = await fetch(`/control/environments/${environment.env_id}/logs?container=${container}`);
          if (!response.ok) throw new Error("Container logs are unavailable.");
          const text = await response.text();
          setLogs(text.split("\n").filter((line) => line.startsWith("data: ")).map((line) => JSON.parse(line.slice(6))).join("\n"));
        })}>Read container logs</button>
        <button disabled={!!busy || active} onClick={() => void act("Switching API version", async () => {
          setEnvironment(await request<Environment>(`/environments/${environment.env_id}/version`, { version: "v2" }));
          setVersion("v2");
        })}>Switch to v2</button>
        <button disabled={!!busy || active} onClick={() => void act("Tearing down environment", async () => {
          await request(`/environments/${environment.env_id}`, undefined, "DELETE");
          setEnvironment(null);
        })}>Teardown</button>
        {busy && <span role="status">{busy}…</span>}
      </div>}
      {logs && <pre className="operator-log">{logs}</pre>}
      {session && <section aria-labelledby="run-heading" className="operator-run">
        <header className="panel panel-heading">
          <div><h2 id="run-heading">Run trace</h2><p>{session.objective_id} · {session.status} {run.phase && `· ${run.phase}`}</p>
            {session.error && <p role="alert">{session.error}</p>}</div>
          <div className="controls">
            <button onClick={() => void act("Updating timeline", async () => setSession(await request<Session>(
              `/sessions/${session.session_id}/control`, { action: paused ? "resume" : "pause" })))}
            >{paused ? "Resume timeline" : "Pause timeline"}</button>
            {active && <button onClick={() => void act("Stopping run", async () => {
              setSession(await request<Session>(`/sessions/${session.session_id}/control`, { action: "stop" }));
              setEnvironment(null);
            })}>Stop run</button>}
          </div>
        </header>
        <div className="operator-grid">
          <section className="panel operator-panel"><h2>Agent tree</h2><p>Lead{run.phase && ` · ${run.phase}`}</p>
            {run.agents.map(([id, state]) => <p key={id}>{id} · {state}</p>)}
            {Object.keys(stats).length > 0 && environment?.env_id === session.env_id && <>
              <h2>Public API activity</h2>
              <dl className="operator-metrics">{Object.entries(stats).map(([name, count]) =>
                <div key={name}><dt>{name.replaceAll("_", " ")}</dt><dd>{count}</dd></div>)}</dl>
            </>}
            {run.verdict && <><h2>Verifier verdict</h2><strong>{run.verdict.success ? "Passed" : "Failed"}</strong>
              <pre className="operator-log">{JSON.stringify(run.verdict, null, 2)}</pre></>}
            {runReport && <dl className="operator-metrics">{Object.entries(runReport.metrics).map(([name, count]) =>
              <div key={name}><dt>{name.replaceAll("_", " ")}</dt><dd>{count}</dd></div>)}</dl>}
          </section>
          <section className="panel operator-panel"><h2>Tool Studio</h2>
            {run.tools.slice(-6).map((event) => <details key={event.seq}><summary>{event.type}</summary>
              <pre className="operator-log">{JSON.stringify(event.payload, null, 2)}</pre></details>)}
            {toolNames.length > 0 && <label>Saved revisions <select value={tool}
              onChange={(e) => void act("Reading revisions", () => showTool(e.target.value))}><option value="">Select a tool</option>
              {toolNames.map((name) => <option key={name}>{name}</option>)}</select></label>}
            {revisions.map((entry) => <details key={entry.version}><summary>{entry.version} · {entry.lifecycle}</summary>
              <pre className="operator-log">{JSON.stringify(entry.revision, null, 2)}</pre></details>)}
            {diff && <details><summary>Latest code diff</summary>
              <pre className="operator-log">{Object.values(diff).join("\n")}</pre></details>}
            {!run.tools.length && !toolNames.length && <p>No tool events yet.</p>}
          </section>
          <section className="panel operator-panel"><h2>Public docs</h2>
            {run.documents.map((chunk) => <button key={chunk} onClick={() => void act("Reading public docs", async () => {
              const page = chunk.split("#")[0].split("/").map(encodeURIComponent).join("/");
              const response = await fetch("/control/apps/shopsim/docs/" + page);
              if (!response.ok) throw new Error("The public documentation page is unavailable.");
              setDocText(await response.text());
            })}>{chunk}</button>)}
            {docText && <pre className="operator-log">{docText}</pre>}
          </section>
        </div>
        <section className="panel operator-panel"><h2>Timeline</h2>
          <ol className="operator-timeline">{events.filter((event) => event.type !== "llm.call").map((event) =>
            <li key={event.seq}><strong>{event.type}</strong><span>{event.agent_id}</span></li>)}</ol>
        </section>
      </section>}
      <div className="operator-grid operator-history">
        <section className="panel operator-panel"><h2>Run history</h2>
          {history.length === 0 && <p>No recorded sessions.</p>}
          {history.map((item) => <button key={item.session_id} onClick={() => openRun(item)}
            disabled={sessionId === item.session_id}>{item.objective_id} · {item.status}</button>)}
        </section>
        <section className="panel operator-panel"><h2>Experiment results</h2>
          {grids.length === 0 && <p>No experiment summaries.</p>}
          {grids.map((grid) => <button key={grid} onClick={() => void act("Loading results", async () =>
            setAggregation(await request<Aggregation>(`/results/${grid}`)))}>{grid}</button>)}
          {aggregation && <div className="schedule-scroll"><table className="operator-results">
            <thead><tr>{["Config", "Runs", "Success", "L1", "L2", "L3", "L4", "Errors"].map((label) =>
              <th key={label} scope="col">{label}</th>)}</tr></thead>
            <tbody>{Object.entries(aggregation).map(([name, row]) => <tr key={name}>
              <th scope="row">{name}</th><td>{row.n}</td><td>{percent(row.success_rate)}</td>
              {["L1", "L2", "L3", "L4"].map((level) => <td key={level}>{percent(row.levels?.[level])}</td>)}
              <td>{row.errors}</td></tr>)}</tbody>
          </table></div>}
        </section>
      </div>
    </main>
  </>;
}
