import assert from "node:assert/strict";
import { test } from "node:test";
import { formatTime, movedJobs, orderStatus, schedulePercent, shift, snapshots } from "../app/factory-data.ts";

test("fixture distinguishes a blocked schedule, staging budget failure, and applied revision", () => {
  const [base, failure, staging, applied] = snapshots;
  assert.deepEqual(base.down, []);
  assert.deepEqual(failure.down, ["M4"]);
  assert(failure.jobs.filter((job) => job.blocked).every((job) => job.machine === "M4"));
  assert.equal(failure.jobs.filter((job) => job.blocked).length, 3);
  assert(failure.orders.every((order) => orderStatus(order) === "At risk"));
  assert(staging.peakWh > shift.energyBudgetWh);
  assert(applied.peakWh < shift.energyBudgetWh);
  assert(applied.orders.every((order) => orderStatus(order) === "On time"));
  assert.deepEqual([...movedJobs(failure, staging)], ["J-114", "J-117", "J-121"]);
  assert.deepEqual([...movedJobs(staging, applied)], ["J-117", "J-121"]);
});

test("schedule uses stable shift coordinates and displays IST clock values", () => {
  assert.equal(schedulePercent(shift.start), 0);
  assert.equal(schedulePercent(shift.peakStart), 60);
  assert.equal(schedulePercent(shift.end), 100);
  assert.equal(formatTime(shift.start), "08:00");
  assert.equal(formatTime(shift.end), "18:00");
  for (const frame of snapshots) {
    for (const job of frame.jobs) {
      assert(job.start >= shift.start && job.start < job.end && job.end <= shift.end);
    }
  }
});
