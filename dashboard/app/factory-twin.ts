import type { FactorySnapshot } from "./factory-types";

// Compact `env.twin` payload (agentos/api/factory.py twin_compact): enough to animate the twin from a run log.
export type TwinPayload = {
  tick: number;
  machines: Array<{ id: string; status: string; failure_mode: string | null; temperature_c: number; power_kw: number; queue: number }>;
  lines: Array<{ id: string; feed_rate: number; throughput_upm: number; bottleneck: boolean }>;
  junctions: Array<{ id: string; line_a_share: number; divert_a_to_b: boolean; divert_b_to_a: boolean; return_a_ratio: number; return_b_ratio: number }>;
  metrics: FactorySnapshot["metrics"];
  alarms: FactorySnapshot["alarms"];
};

export function isTwinPayload(value: unknown): value is TwinPayload {
  const v = value as TwinPayload | null;
  return !!v && typeof v.tick === "number" && Array.isArray(v.machines) && Array.isArray(v.lines) && !!v.metrics;
}

/** Overlay a recorded twin payload on a base snapshot (layout, conveyors and batches come from the base). */
export function mergeTwin(base: FactorySnapshot, twin: TwinPayload): FactorySnapshot {
  const machines = new Map(twin.machines.map((m) => [m.id, m]));
  const lines = new Map(twin.lines.map((l) => [l.id, l]));
  const junctions = new Map(twin.junctions.map((j) => [j.id, j]));
  return {
    ...base,
    tick: twin.tick,
    metrics: twin.metrics,
    alarms: twin.alarms,
    machines: base.machines.map((m) => {
      const t = machines.get(m.id);
      return t
        ? { ...m, status: t.status as typeof m.status, failure_mode: t.failure_mode as typeof m.failure_mode, temperature_c: t.temperature_c, power_kw: t.power_kw }
        : m;
    }),
    lines: base.lines.map((l) => {
      const t = lines.get(l.id);
      return t ? { ...l, feed_rate: t.feed_rate, throughput_upm: t.throughput_upm, bottleneck: t.bottleneck } : l;
    }),
    junctions: base.junctions.map((j) => {
      const t = junctions.get(j.id);
      return t ? { ...j, ...t, id: j.id } : j;
    }),
  };
}

/** The snapshot to draw: a streamed/recorded twin payload wins only while it is ahead of the polled state. */
export function displaySnapshot(base: FactorySnapshot | null, twin: TwinPayload | null): FactorySnapshot | null {
  if (!base) return null;
  return twin && twin.tick > base.tick ? mergeTwin(base, twin) : base;
}
