"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiJson } from "../lib/api";
import { usePlantState } from "../lib/use-plant";
import { displaySnapshot, isTwinPayload } from "../factory-twin";
import type { TwinPayload } from "../factory-twin";
import type { ChatReply, EnvStatus, FactorySnapshot, FactoryToolsResponse, ObjectiveEntry, SessionEvent, SessionInfo, SessionResult } from "../factory-types";
import { PREVIEW_OBJECTIVE, PREVIEW_STEPS, previewEvent, previewTwin } from "./preview";

export const AGENT_MODEL = "builder-small"; // Qwen3.5 4B Q3_K_M (config/models.yaml)
export type LlmProvider = "local" | "baseten";
export type ProviderInfo = { id: LlmProvider; label: string; detail: string; available: boolean };
const PROVIDER_KEY = "forge.llm-provider";
export type ChatTurn = { id: string; role: "user" | "assistant"; text: string; choices?: ChatReply["objectives"] };
type Metrics = FactorySnapshot["metrics"];

/** All shared Mission Control state: one plant, one session, one event stream. Views only render it. */
export function useMission() {
  const [env, setEnv] = useState<EnvStatus | null>(null);
  const [objectives, setObjectives] = useState<ObjectiveEntry[]>([]);
  const [twin, setTwin] = useState<TwinPayload | null>(null);
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [result, setResult] = useState<SessionResult | null>(null);
  const [tools, setTools] = useState<FactoryToolsResponse | null>(null);
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [preview, setPreview] = useState(false);
  const [before, setBefore] = useState<Metrics | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [provider, setProviderState] = useState<LlmProvider>("local");
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);

  const envId = env && ["AGENT_READY", "RUNNING", "SUBMITTED", "VERIFIED"].includes(env.state) ? env.env_id : null;
  const { base, setBase, error: plantError } = usePlantState(envId);
  const snapshot = useMemo(() => displaySnapshot(base, twin), [base, twin]);
  const snapRef = useRef<FactorySnapshot | null>(null);
  snapRef.current = snapshot;
  const running = session?.status === "RUNNING";
  const locked = !!busy || running;
  const canRun = !locked && env?.state === "AGENT_READY";

  useEffect(() => {
    // Local GPU or Baseten cloud for the next agent launch; the cloud option is offered only when a key is configured.
    apiJson<{ providers: ProviderInfo[] }>("/llm/providers")
      .then((r) => {
        setProviders(r.providers);
        const saved = typeof window !== "undefined" ? window.localStorage.getItem(PROVIDER_KEY) : null;
        if (saved === "baseten" && r.providers.some((p) => p.id === "baseten" && p.available)) setProviderState("baseten");
      })
      .catch(() => {});
    apiJson<ObjectiveEntry[]>("/apps/factorysim/objectives").then(setObjectives).catch(() => {
      setError("Control API offline. Start `uv run python -m experiments.control --port 8765` (add --replay-demo for recorded runs).");
    });
    apiJson<EnvStatus[]>("/environments")
      .then((all) => {
        const mine = all.filter((e) => e.app.app === "factorysim" && e.state !== "TORN_DOWN" && e.state !== "ERROR");
        if (!mine.length) return;
        const cur = mine[mine.length - 1];
        setEnv(cur);
        // re-attach to this plant's latest session (a reload must not orphan a running agent)
        apiJson<SessionInfo[]>("/sessions").then((all) => {
          const mineS = all.filter((x) => x.env_id === cur.env_id);
          if (mineS.length) {
            const last = mineS[mineS.length - 1];
            setSession(last);
            if (last.status === "VERIFIED") apiJson<SessionResult>(`/sessions/${last.session_id}/result`).then(setResult).catch(() => {});
          }
        }).catch(() => {});
      })
      .catch(() => {});
  }, []);

  const refreshTools = useCallback((id: string) => {
    apiJson<FactoryToolsResponse>(`/factory/${id}/tools`).then(setTools).catch(() => {});
  }, []);
  const refreshEnv = useCallback((id: string) => {
    apiJson<EnvStatus>(`/environments/${id}`).then(setEnv).catch(() => {});
  }, []);
  useEffect(() => { if (envId) refreshTools(envId); }, [envId, refreshTools]);

  // The session's real event stream.
  const sessionId = session?.session_id;
  useEffect(() => {
    if (!sessionId || !envId || preview) return;
    const es = new EventSource(`/control/sessions/${sessionId}/events`);
    es.onmessage = (msg) => {
      try {
        const ev: SessionEvent = JSON.parse(msg.data);
        if (ev.type === "env.twin") {
          if (isTwinPayload(ev.payload)) setTwin(ev.payload);
          return;
        }
        setEvents((prev) => (prev.some((e) => e.seq === ev.seq) ? prev : [...prev, ev]));
      } catch {
        // keepalive
      }
    };
    // Fallback when a proxy buffers the stream: poll the one-shot event dump until messages flow.
    let lastMsg = 0;
    const origOnMessage = es.onmessage;
    es.onmessage = (msg) => { lastMsg = Date.now(); origOnMessage?.call(es, msg); };
    const poll = setInterval(async () => {
      if (Date.now() - lastMsg < 2500) return;
      try {
        const text = await (await fetch(`/control/sessions/${sessionId}/events?once=1`, { cache: "no-store" })).text();
        const fresh: SessionEvent[] = [];
        for (const line of text.split("\n")) {
          if (!line.startsWith("data: ")) continue;
          try { fresh.push(JSON.parse(line.slice(6))); } catch { /* partial line */ }
        }
        for (const ev of fresh) {
          if (typeof ev.type !== "string" || typeof ev.seq !== "number") continue; // e.g. the final session summary
          if (ev.type === "env.twin") { if (isTwinPayload(ev.payload)) setTwin(ev.payload); continue; }
          setEvents((prev) => (prev.some((e) => e.seq === ev.seq) ? prev : [...prev, ev]));
        }
      } catch { /* retry next tick */ }
    }, 1500);
    es.addEventListener("finished", (msg) => {
      es.close();
      const done: SessionInfo = JSON.parse((msg as MessageEvent).data);
      setSession(done);
      if (done.status === "VERIFIED") apiJson<SessionResult>(`/sessions/${done.session_id}/result`).then(setResult).catch(() => {});
      refreshTools(envId);
      refreshEnv(envId);
    });
    es.onerror = () => es.close();
    return () => { clearInterval(poll); es.close(); };
  }, [sessionId, envId, preview, refreshTools, refreshEnv]);

  const clearRun = useCallback(() => {
    timers.current.forEach(clearTimeout);
    timers.current = [];
    setSession(null); setEvents([]); setResult(null); setTwin(null); setBefore(null);
  }, []);

  async function act(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError("");
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : "Operation failed"); } finally { setBusy(""); }
  }

  const setProvider = (next: LlmProvider) => {
    setProviderState(next);
    try { window.localStorage.setItem(PROVIDER_KEY, next); } catch { /* private mode */ }
  };

  const launch = (entry: ObjectiveEntry | null) =>
    act("Launching the plant and the agent", async () => {
      const app = await apiJson<EnvStatus>("/environments", { app: "factorysim", seed: 42, scenario: entry?.scenario ?? [] });
      const ready = await apiJson<EnvStatus>(`/environments/${app.env_id}/agent`, { model: AGENT_MODEL, config: "FSD-S", provider });
      stopPreview();
      setEnv(ready); setBase(null); clearRun(); setMessages([]); setTools(null);
    });

  const teardown = () =>
    env &&
    act("Tearing down", async () => {
      await apiJson(`/environments/${env.env_id}`, undefined, "DELETE");
      stopPreview();
      setEnv(null); setBase(null); clearRun(); setTools(null);
    });

  function begin(info: SessionInfo) {
    refreshEnv(info.env_id);
    setBefore(snapRef.current?.metrics ?? null);
    setSession(info); setEvents([]); setResult(null); setTwin(null);
  }

  const runObjective = (objectiveId: string, label: string) => {
    if (!envId) return Promise.resolve();
    setMessages((p) => [...p, { id: `u-${Date.now()}`, role: "user", text: label }]);
    return act("Starting session", async () => begin(await apiJson<SessionInfo>("/sessions", { env_id: envId, objective_id: objectiveId })));
  };

  const sendChat = (text: string) => {
    const t = text.trim();
    if (!t || !canRun || !envId) return Promise.resolve();
    setMessages((p) => [...p, { id: `u-${Date.now()}`, role: "user", text: t }]);
    return act("Reading the request", async () => {
      const reply = await apiJson<ChatReply>(`/factory/${envId}/chat`, { message: t });
      if (reply.matched && reply.session) {
        const title = objectives.find((o) => o.id === reply.matched)?.title ?? reply.matched;
        setMessages((p) => [...p, { id: `a-${Date.now()}`, role: "assistant", text: `Starting objective: ${title}` }]);
        begin(reply.session);
      } else {
        setMessages((p) => [...p, { id: `a-${Date.now()}`, role: "assistant", text: "I could not map that to one objective. Pick one:", choices: reply.objectives }]);
      }
    });
  };

  const operate = (path: string, body: unknown) =>
    act("Updating the plant", async () => {
      if (!envId) return;
      setBase(await apiJson<FactorySnapshot>(`/factory/${envId}/${path}`, body));
      if (path === "reset") setTwin(null);
    });

  // ---- Preview: clearly-labelled synthetic events on top of the real plant (rehearsal only).
  function stopPreview() {
    timers.current.forEach(clearTimeout);
    timers.current = [];
    setPreview(false);
  }
  const startPreview = () => {
    const snap = snapRef.current;
    if (!snap || running) return;
    clearRun();
    setPreview(true);
    setBefore(snap.metrics);
    setSession({ session_id: "preview", env_id: envId ?? "", objective_id: PREVIEW_OBJECTIVE, status: "RUNNING", error: null });
    PREVIEW_STEPS.forEach((step, i) => {
      timers.current.push(setTimeout(() => {
        const cur = snapRef.current;
        if (step.twin && cur) setTwin(previewTwin(base ?? cur, step.twin));
        setEvents((prev) => [...prev, previewEvent(step, i + 1)]);
        if (i === PREVIEW_STEPS.length - 1) setSession((s) => (s ? { ...s, status: "VERIFIED" } : s));
      }, step.at));
    });
  };

  return {
    env, envId, objectives, snapshot, base, twin, session, events, result, tools, messages, error: error || plantError, busy, preview,
    before, running, locked, canRun, providers, provider, setProvider,
    launch, teardown, runObjective, sendChat, operate, startPreview, stopPreview: () => { stopPreview(); clearRun(); },
    resetRun: () => { stopPreview(); clearRun(); if (envId) void operate("reset", {}); },
  };
}
