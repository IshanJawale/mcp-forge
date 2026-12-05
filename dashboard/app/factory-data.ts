export type MachineId = "M1" | "M2" | "M3" | "M4" | "M5" | "M6" | "M7";

export const machines = [
  { id: "M1", name: "Cut", line: "A" },
  { id: "M2", name: "Mill", line: "A" },
  { id: "M3", name: "Weld", line: "A" },
  { id: "M4", name: "Mill", line: "B" },
  { id: "M5", name: "Press", line: "B" },
  { id: "M6", name: "Assemble", line: "B" },
  { id: "M7", name: "Backup CNC", line: "Backup" },
] as const;

export type Job = {
  id: string;
  machine: MachineId;
  start: number;
  end: number;
  blocked?: boolean;
};

export type Snapshot = {
  id: string;
  event: string;
  description: string;
  down: MachineId[];
  jobs: Job[];
  orders: { id: string; product: string; due: number; projected: number | null }[];
  peakWh: number;
  agvs: { id: string; location: string; battery: number; status: "Moving" | "Idle" | "Charging" }[];
};

export const shift = { start: 8 * 60, end: 18 * 60, peakStart: 14 * 60, peakEnd: 18 * 60, energyBudgetWh: 24_000 };

const fixedJobs: Job[] = [
  { id: "J-091", machine: "M1", start: 495, end: 610 },
  { id: "J-109", machine: "M1", start: 650, end: 770 },
  { id: "J-093", machine: "M2", start: 505, end: 650 },
  { id: "J-111", machine: "M2", start: 780, end: 855 },
  { id: "J-096", machine: "M3", start: 575, end: 685 },
  { id: "J-118", machine: "M3", start: 890, end: 975 },
  { id: "J-101", machine: "M5", start: 550, end: 715 },
  { id: "J-123", machine: "M5", start: 815, end: 940 },
  { id: "J-106", machine: "M6", start: 620, end: 760 },
  { id: "J-125", machine: "M6", start: 965, end: 1045 },
];

const blockedJobs: Job[] = [
  { id: "J-114", machine: "M4", start: 665, end: 765 },
  { id: "J-117", machine: "M4", start: 775, end: 855 },
  { id: "J-121", machine: "M4", start: 870, end: 975 },
];

const agvs: Snapshot["agvs"] = [
  { id: "AGV-1", location: "Raw materials", battery: 78, status: "Moving" },
  { id: "AGV-2", location: "Line B", battery: 56, status: "Idle" },
  { id: "AGV-3", location: "Charging bay", battery: 18, status: "Charging" },
  { id: "AGV-4", location: "Finished goods", battery: 82, status: "Moving" },
];

const orders = (projected: [number | null, number | null, number | null]): Snapshot["orders"] => [
  { id: "WO-301", product: "Motor housings", due: 1020, projected: projected[0] },
  { id: "WO-302", product: "Battery packs", due: 1050, projected: projected[1] },
  { id: "WO-305", product: "Controllers", due: 1080, projected: projected[2] },
];

export const snapshots: Snapshot[] = [
  {
    id: "baseline", event: "Baseline",
    description: "Line B is operating normally. Three work orders are scheduled to finish before their deadlines.",
    down: [], jobs: [...fixedJobs, ...blockedJobs], orders: orders([965, 992, 1025]), peakWh: 18_400, agvs,
  },
  {
    id: "failure", event: "M4 failure",
    description: "The operator marks M4 down. Three scheduled jobs are blocked and their work orders are at risk.",
    down: ["M4"], jobs: [...fixedJobs, ...blockedJobs.map((job) => ({ ...job, blocked: true }))],
    orders: orders([null, null, null]), peakWh: 16_200, agvs,
  },
  {
    id: "staging", event: "Staging repair",
    description: "The staging schedule clears M4, but the projected peak energy exceeds the budget.",
    down: ["M4"], jobs: [...fixedJobs,
      { id: "J-114", machine: "M2", start: 655, end: 755 },
      { id: "J-117", machine: "M7", start: 840, end: 921 },
      { id: "J-121", machine: "M7", start: 927, end: 1030 },
    ],
    orders: orders([975, 1012, 1060]), peakWh: 26_100, agvs,
  },
  {
    id: "applied", event: "Applied schedule",
    description: "In this fixture, the repaired schedule moves the M7 jobs ahead of the peak window. All three work orders are projected on time.",
    down: ["M4"], jobs: [...fixedJobs,
      { id: "J-114", machine: "M2", start: 655, end: 755 },
      { id: "J-117", machine: "M7", start: 602, end: 683 },
      { id: "J-121", machine: "M7", start: 701, end: 804 },
    ],
    orders: orders([975, 990, 1018]), peakWh: 22_800,
    agvs: agvs.map((agv) => agv.id === "AGV-2" ? { ...agv, location: "Backup CNC", status: "Moving" } : agv),
  },
];

export function movedJobs(previous: Snapshot | undefined, current: Snapshot): Set<string> {
  const earlier = new Map(previous?.jobs.map((job) => [job.id, job]));
  return new Set(current.jobs.filter((job) => {
    const old = earlier.get(job.id);
    return old && (job.machine !== old.machine || job.start !== old.start || job.end !== old.end);
  }).map((job) => job.id));
}

export function orderStatus(order: Snapshot["orders"][number]) {
  if (order.projected === null) return "At risk";
  return order.projected <= order.due ? "On time" : "Late";
}

export function formatTime(minutes: number) {
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}

export function schedulePercent(minute: number) {
  return 100 * (minute - shift.start) / (shift.end - shift.start);
}
