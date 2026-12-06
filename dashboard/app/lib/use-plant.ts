"use client";

import { useEffect, useState } from "react";
import { apiJson } from "./api";
import type { FactorySnapshot } from "../factory-types";

/**
 * Live plant state for one environment: SSE stream with a polling guard in case a proxy buffers it.
 * Uses only the plant's own twin endpoints, never the agent or session endpoints.
 */
export function usePlantState(envId: string | null) {
  const [base, setBase] = useState<FactorySnapshot | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setBase(null);
    if (!envId) return;
    let closed = false;
    let lastEventAt = 0;
    const sync = () =>
      apiJson<FactorySnapshot>(`/factory/${envId}/state`)
        .then((snap) => {
          if (!closed) {
            setBase(snap);
            setError("");
          }
        })
        .catch(() => {
          if (!closed) setError("Plant unreachable. Is the environment still running?");
        });
    void sync();
    const source = new EventSource(`/control/factory/${envId}/stream`);
    source.onmessage = (msg) => {
      try {
        setBase(JSON.parse(msg.data) as FactorySnapshot);
        lastEventAt = Date.now();
        setError("");
      } catch {
        // keepalive
      }
    };
    const guard = setInterval(() => {
      if (Date.now() - lastEventAt > 1200) void sync();
    }, 850);
    return () => {
      closed = true;
      clearInterval(guard);
      source.close();
    };
  }, [envId]);

  return { base, setBase, error };
}
