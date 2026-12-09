"use client";

import { useCallback, useEffect, useState } from "react";
import { apiJson } from "../lib/api";
import type { ChatReply, EnvStatus, ObjectiveEntry, SessionEvent, SessionInfo, SessionResult } from "../factory-types";

export const AGENT_MODEL = "builder-small"; // Qwen3.5 4B Q3_K_M (config/models.yaml)
export type LlmProvider = "local" | "baseten";
export type ProviderInfo = { id: LlmProvider; label: string; detail: string; available: boolean };
const PROVIDER_KEY = "forge.llm-provider";
export type ChatTurn = { id: string; role: "user" | "assistant"; text: string; choices?: ChatReply["objectives"] };

const READY = ["AGENT_READY", "RUNNING", "SUBMITTED", "VERIFIED"];

/**
 * Mission Control state: the agent's environment, its chat and one session's event stream.
 * The plant is a separate application in its own isolated environment; nothing here reads its state.
 */
export function useMission() {
  const [env, setEnv] = useState<EnvStatus | null>(null);
  const [objectives, setObjectives] = useState<ObjectiveEntry[]>([]);
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [events, setEvents] = useState<SessionEvent[]>([]);
  const [result, setResult] = useState<SessionResult | null>(null);
  const [messages, setMessages] = useState<ChatTurn[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [provider, setProviderState] = useState<LlmProvider>("local");

  const envId = env && READY.includes(env.state) ? env.env_id : null;
  const running = session?.status === "RUNNING";
  const locked = !!busy || running;
  const canRun = !locked && env?.state === "AGENT_READY";

  useEffect(() => {
    // Local GPU or Baseten cloud for the next agent launch; the cloud option is offered only when a key is configured.
    apiJson<{ providers: ProviderInfo[] }>("/llm/providers")
      .then((r) => {
        setProviders(r.providers);
        const saved = window.localStorage.getItem(PROVIDER_KEY);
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
        // re-attach to this environment's latest session (a reload must not orphan a running agent)
        apiJson<SessionInfo[]>("/sessions").then((all) => {
          const last = all.filter((x) => x.env_id === cur.env_id).pop();
          if (!last) return;
          setSession(last);
          setMessages([{ id: `u-${last.session_id}`, role: "user", text: `Objective: ${last.objective_id}` }]);
          if (last.status === "VERIFIED") apiJson<SessionResult>(`/sessions/${last.session_id}/result`).then(setResult).catch(() => {});
        }).catch(() => {});
      })
      .catch(() => {});
  }, []);

  const refreshEnv = useCallback((id: string) => {
    apiJson<EnvStatus>(`/environments/${id}`).then(setEnv).catch(() => {});
  }, []);

  // The session's real event stream, with a polling fallback when a proxy buffers it.
  const sessionId = session?.session_id;
  useEffect(() => {
    if (!sessionId) return;
    const add = (ev: SessionEvent) => {
      if (typeof ev.type !== "string" || typeof ev.seq !== "number" || ev.type === "env.twin") return;
      setEvents((prev) => (prev.some((e) => e.seq === ev.seq) ? prev : [...prev, ev]));
    };
    let lastMsg = 0;
    const es = new EventSource(`/control/sessions/${sessionId}/events`);
    es.onmessage = (msg) => {
      lastMsg = Date.now();
      try { add(JSON.parse(msg.data)); } catch { /* keepalive */ }
    };
    const finish = (done: SessionInfo) => {
      setSession(done);
      if (done.status === "VERIFIED") apiJson<SessionResult>(`/sessions/${done.session_id}/result`).then(setResult).catch(() => {});
      refreshEnv(done.env_id);
    };
    es.addEventListener("finished", (msg) => { es.close(); finish(JSON.parse((msg as MessageEvent).data)); });
    es.onerror = () => es.close();
    const poll = setInterval(async () => {
      if (Date.now() - lastMsg < 2500) return;
      try {
        const text = await (await fetch(`/control/sessions/${sessionId}/events?once=1`, { cache: "no-store" })).text();
        for (const line of text.split("\n")) {
          if (!line.startsWith("data: ")) continue;
          try { add(JSON.parse(line.slice(6))); } catch { /* partial line */ }
        }
        const info = await apiJson<SessionInfo>(`/sessions/${sessionId}`);
        if (info.status !== "RUNNING") { clearInterval(poll); finish(info); }
      } catch { /* retry next tick */ }
    }, 1500);
    return () => { clearInterval(poll); es.close(); };
  }, [sessionId, refreshEnv]);

  const clearRun = useCallback(() => { setSession(null); setEvents([]); setResult(null); }, []);

  async function act(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError("");
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : "Operation failed"); } finally { setBusy(""); }
  }

  const setProvider = (next: LlmProvider) => {
    setProviderState(next);
    try { window.localStorage.setItem(PROVIDER_KEY, next); } catch { /* private mode */ }
  };

  /** Start the isolated environments: the plant (live + staging, with the scenario's fault) and the agent. */
  const launch = (entry: ObjectiveEntry | null) =>
    act("Starting the isolated plant and agent environments", async () => {
      const app = await apiJson<EnvStatus>("/environments", { app: "factorysim", seed: 42, scenario: entry?.scenario ?? [] });
      const ready = await apiJson<EnvStatus>(`/environments/${app.env_id}/agent`, { model: AGENT_MODEL, config: "FSD-S", provider });
      setEnv(ready); clearRun(); setMessages([]);
    });

  const teardown = () =>
    env &&
    act("Tearing down", async () => {
      await apiJson(`/environments/${env.env_id}`, undefined, "DELETE");
      setEnv(null); clearRun(); setMessages([]);
    });

  function begin(info: SessionInfo) {
    refreshEnv(info.env_id);
    setSession(info); setEvents([]); setResult(null);
  }

  const runObjective = (objectiveId: string, label: string) => {
    if (!envId) return Promise.resolve();
    setMessages([{ id: `u-${Date.now()}`, role: "user", text: label }]);
    return act("Starting session", async () => begin(await apiJson<SessionInfo>("/sessions", { env_id: envId, objective_id: objectiveId })));
  };

  const sendChat = (text: string) => {
    const t = text.trim();
    if (!t || !canRun || !envId) return Promise.resolve();
    setMessages([{ id: `u-${Date.now()}`, role: "user", text: t }]);
    return act("Reading the request", async () => {
      const reply = await apiJson<ChatReply>(`/factory/${envId}/chat`, { message: t });
      if (reply.matched && reply.session) {
        const title = objectives.find((o) => o.id === reply.matched)?.title ?? reply.matched;
        setMessages((p) => [...p, { id: `a-${Date.now()}`, role: "assistant", text: `On it: ${title}` }]);
        begin(reply.session);
      } else {
        setMessages((p) => [...p, { id: `a-${Date.now()}`, role: "assistant", text: "I could not map that to one objective. Pick one:", choices: reply.objectives }]);
      }
    });
  };

  return {
    env, envId, objectives, session, events, result, messages, error, busy, running, locked, canRun,
    providers, provider, setProvider, launch, teardown, runObjective, sendChat,
  };
}
