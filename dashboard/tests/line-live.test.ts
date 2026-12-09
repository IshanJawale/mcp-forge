import assert from "node:assert/strict";
import { test } from "node:test";
import {
  beltMotion,
  beltPath,
  floorStatus,
  lampOf,
  machineLabel,
  palletSlot,
  placeBatch,
  pointAlong,
  QUEUE_GAP,
  QUEUE_SLOTS,
  type P2,
} from "../app/plant/line-live.ts";
import type { Batch, ConveyorBelt, FactorySnapshot, Machine } from "../app/factory-types.ts";

const near = (actual: number, expected: number) =>
  assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} is not ${expected}`);

const machine = (id: string, status: string, over: Record<string, unknown> = {}) =>
  ({ id, status, failure_mode: null, temperature_c: 60, temp_limit_c: 90, queue: [], active_batches: [], ...over }) as unknown as Machine;

const belt = (id: string, over: Record<string, unknown> = {}) =>
  ({ id, to_node: "", line_id: "LINE-A", jammed: false, active_route: false, batch_ids: [], ...over }) as unknown as ConveyorBelt;

const batch = (id: string, location_type: string, location_id: string) =>
  ({ id, location_type, location_id, progress: 0 }) as unknown as Batch;

const plant = (over: Record<string, unknown> = {}) =>
  ({
    running: true,
    tick: 10,
    machines: [],
    conveyors: [],
    metrics: { factory_status: "DEGRADED", blocked_batches: 0 },
    qc: { queue: [], active_batches: [] },
    ...over,
  }) as unknown as FactorySnapshot;

test("pointAlong walks the polyline by length and clamps t to [0, 1]", () => {
  const path: P2[] = [[0, 0], [3, 0], [3, 4]]; // 3 m, then 4 m: 7 m in total
  assert.deepEqual(pointAlong(path, 0), [0, 0]);
  assert.deepEqual(pointAlong(path, 1), [3, 4]);
  assert.deepEqual(pointAlong(path, 0.5), [3, 0.5]); // 3.5 m in: half a metre past the corner
  assert.deepEqual(pointAlong(path, -1), [0, 0]);
  assert.deepEqual(pointAlong(path, 2), [3, 4]);
});

test("beltPath: C-X12 runs LINE-A to LINE-B, reversed when fed to M2; C-A2 stops QUEUE_SLOTS * QUEUE_GAP short of M2", () => {
  const down = beltPath({ id: "C-X12", to_node: "M5-PRESS-B" });
  assert.equal(down[0][1], 4.5);
  assert.equal(down[down.length - 1][1], -4.5);

  const up = beltPath({ id: "C-X12", to_node: "M2-REFLOW-A" });
  assert.equal(up[0][1], -4.5);
  assert.equal(up[up.length - 1][1], 4.5);

  const a2 = beltPath({ id: "C-A2", to_node: "M2-REFLOW-A" });
  assert.equal(a2[0][0], -10); // out of M1's mouth (-12 + 2)
  const end = a2[a2.length - 1][0];
  near(end, -4.4); // 0 - 2 - 3 * 0.8
  near(-2 - end, QUEUE_SLOTS * QUEUE_GAP); // the free queue zone in front of M2's mouth
});

test("placeBatch: belt batches sit at their progress; queues line up front-first and pile up in layers; finished is hidden", () => {
  const p = plant({
    conveyors: [belt("C-A2", { to_node: "M2-REFLOW-A" })],
    machines: [
      machine("M2-REFLOW-A", "RUNNING", { queue: ["b1", "b2", "b3", "b4"], active_batches: ["b9"] }),
    ],
  });

  const onBelt = placeBatch({ ...batch("c1", "conveyor", "C-A2"), progress: 0.5 } as Batch, p);
  assert.equal(onBelt.belt, "C-A2");
  assert.equal(onBelt.visible, true);
  near(onBelt.at[0], -7.2); // midpoint of C-A2: (-10 + -4.4) / 2
  near(onBelt.at[1], 4.5);

  const front = placeBatch(batch("b1", "queue", "M2-REFLOW-A"), p);
  near(front.at[0], -2.5); // half a metre in front of M2's mouth (-2)
  assert.equal(front.layer, 0);

  const second = placeBatch(batch("b2", "queue", "M2-REFLOW-A"), p);
  near(second.at[0], -3.3); // one QUEUE_GAP further back
  assert.equal(second.layer, 0);

  const piled = placeBatch(batch("b4", "queue", "M2-REFLOW-A"), p);
  near(piled.at[0], -2.5); // same slot as b1, one layer up
  assert.equal(piled.layer, 1);

  const inMachine = placeBatch(batch("b9", "machine", "M2-REFLOW-A"), p);
  near(inMachine.at[0], 0); // M2 sits at x = 0
  near(inMachine.at[1], 4.5);
  assert.equal(inMachine.visible, true);

  assert.equal(placeBatch(batch("f1", "finished", "PALLET-1"), p).visible, false);
});

test("beltMotion: belts stop when the clock is stopped, jammed, unrouted, or under a machine that is not working", () => {
  const stopped = plant({
    running: false,
    conveyors: [belt("C-A2"), belt("C-X12", { line_id: "XOVER", active_route: true, to_node: "M5-PRESS-B" })],
    machines: [machine("M2-REFLOW-A", "RUNNING")],
  });
  assert.equal(beltMotion("A2", stopped), 0);
  assert.equal(beltMotion("A3", stopped), 0);
  assert.equal(beltMotion("CX12", stopped), 0);

  assert.equal(beltMotion("A2", plant({ conveyors: [belt("C-A2")] })), 1);
  assert.equal(beltMotion("A2", plant({ conveyors: [belt("C-A2", { jammed: true })] })), 0);

  const idleX12 = belt("C-X12", { line_id: "XOVER", active_route: false, to_node: "M5-PRESS-B" });
  assert.equal(beltMotion("CX12", plant({ conveyors: [idleX12] })), 0);

  const toM5 = belt("C-X12", { line_id: "XOVER", active_route: true, to_node: "M5-PRESS-B" });
  const toM2 = belt("C-X12", { line_id: "XOVER", active_route: true, to_node: "M2-REFLOW-A" });
  assert.equal(beltMotion("CX12", plant({ conveyors: [toM5] })), 1);
  assert.equal(beltMotion("CX12", plant({ conveyors: [toM2] })), -1);

  assert.equal(beltMotion("A3", plant({ machines: [machine("M2-REFLOW-A", "FAILED")] })), 0);
  assert.equal(beltMotion("A3", plant({ machines: [machine("M2-REFLOW-A", "RUNNING")] })), 1);
});

test("lampOf maps machine status to the stack light", () => {
  assert.equal(lampOf(machine("M2-REFLOW-A", "FAILED")), "red");
  assert.equal(lampOf(machine("M2-REFLOW-A", "OVERLOADED")), "amber");
  assert.equal(lampOf(machine("M2-REFLOW-A", "RUNNING")), "green");
  assert.equal(lampOf(machine("M2-REFLOW-A", "IDLE")), "off");
});

test("machineLabel: a failed overheat M2 is OFFLINE and bad", () => {
  const label = machineLabel(machine("M2-REFLOW-A", "FAILED", { failure_mode: "overheat", temperature_c: 300 }));
  assert.equal(label.tone, "bad");
  assert.ok(label.text.includes("OFFLINE"));
  assert.ok(label.text.includes("overheat"));
});

test("floorStatus: no plant, batches piling up, rerouting, and recovered", () => {
  assert.deepEqual(floorStatus(null), { label: "No plant attached", tone: "warn" });

  const m2Down = machine("M2-REFLOW-A", "FAILED", { failure_mode: "overheat" });
  const jammed = belt("C-A2", { jammed: true });
  const xover = belt("C-X12", { line_id: "XOVER", active_route: true, to_node: "M5-PRESS-B" });

  const piling = floorStatus(plant({ machines: [m2Down], conveyors: [jammed] }));
  assert.equal(piling.tone, "bad");
  assert.equal(piling.label, "M2 overheat · batches piling up");

  const rerouted = floorStatus(plant({ machines: [m2Down], conveyors: [jammed, xover] }));
  assert.equal(rerouted.tone, "info");
  assert.equal(rerouted.label, "M2 overheat · rerouting via C-X12");

  const recovered = floorStatus(
    plant({ metrics: { factory_status: "RECOVERED", blocked_batches: 0 }, conveyors: [jammed, xover] }),
  );
  assert.equal(recovered.tone, "ok");
  assert.equal(recovered.label, "Recovered: rerouted via C-X12");
});

test("palletSlot: 18 totes per pallet in two layers of six", () => {
  const first = palletSlot(0);
  assert.equal(first.pallet, 0);
  assert.equal(first.layer, 0);
  near(first.dx, -0.72);
  near(first.dy, -0.36);

  const layerTwo = palletSlot(6);
  assert.equal(layerTwo.pallet, 0);
  assert.equal(layerTwo.layer, 1);

  const second = palletSlot(18);
  assert.equal(second.pallet, 1);
  assert.equal(second.layer, 0);
});
