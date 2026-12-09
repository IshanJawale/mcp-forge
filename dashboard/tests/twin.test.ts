import assert from "node:assert/strict";
import { test } from "node:test";
import { displaySnapshot, isTwinPayload } from "../app/factory-twin.ts";
import type { FactorySnapshot } from "../app/factory-types.ts";

const base = {
  tick: 12,
  metrics: { factory_status: "DEGRADED" },
  alarms: [],
  machines: [{ id: "M2-REFLOW-A", status: "FAILED", failure_mode: "overheat", temperature_c: 300, power_kw: 0 }],
  lines: [{ id: "LINE-A", feed_rate: 1, throughput_upm: 4, bottleneck: true }],
  junctions: [{ id: "J2-XOVER-1", divert_a_to_b: false, x: 1, y: 2 }],
} as unknown as FactorySnapshot;

const twin = {
  tick: 30,
  metrics: { factory_status: "RECOVERED" },
  alarms: [],
  machines: [{ id: "M2-REFLOW-A", status: "FAILED", failure_mode: "overheat", temperature_c: 120, power_kw: 0, queue: 0 }],
  lines: [{ id: "LINE-A", feed_rate: 0.65, throughput_upm: 10, bottleneck: false }],
  junctions: [{ id: "J2-XOVER-1", divert_a_to_b: true }],
};

test("a twin payload ahead of the polled state overlays it and keeps the layout", () => {
  assert.ok(isTwinPayload(twin));
  const shown = displaySnapshot(base, twin as never)!;
  assert.equal(shown.tick, 30);
  assert.equal(shown.lines[0].feed_rate, 0.65);
  assert.equal(shown.junctions[0].divert_a_to_b, true);
  assert.equal((shown.junctions[0] as unknown as { x: number }).x, 1);
  assert.equal(displaySnapshot(base, { ...twin, tick: 5 } as never), base);
});
