export type MachineStatus = "RUNNING" | "IDLE" | "FAILED" | "OVERLOADED" | "MAINTENANCE";

export type Machine = {
  id: string;
  name: string;
  role: string;
  line_id: "LINE-A" | "LINE-B";
  stage: number;
  status: MachineStatus;
  failure_mode: string | null;
  failure_reason: string | null;
  compatible_skus: string[];
  max_wip: number;
  max_queue: number;
  cycle_ticks: number;
  nominal_temp_c: number;
  temperature_c: number;
  temp_limit_c: number;
  vibration_mm_s: number;
  nominal_power_kw: number;
  power_kw: number;
  active_batches: string[];
  queue: string[];
  processed_batches: number;
  overloaded_ticks: number;
  x: number;
  y: number;
};

export type LineState = {
  id: "LINE-A" | "LINE-B";
  name: string;
  feed_rate: number;
  active: boolean;
  bottleneck: boolean;
  throughput_upm: number;
  wip_count: number;
};

export type Junction = {
  id: string;
  name: string;
  kind: "split" | "crossover" | "merge";
  line_a_share: number;
  divert_a_to_b: boolean;
  divert_b_to_a: boolean;
  return_a_ratio: number;
  return_b_ratio: number;
  x: number;
  y: number;
};

export type ConveyorBelt = {
  id: string;
  from_node: string;
  to_node: string;
  line_id: string;
  speed: number;
  capacity: number;
  jammed: boolean;
  active_route: boolean;
  batch_ids: string[];
};

export type Batch = {
  id: string;
  sku: "PCB-CTRL" | "SENSOR-MOD" | "PWR-BOARD";
  units: number;
  origin_line: "LINE-A" | "LINE-B";
  target_line: "LINE-A" | "LINE-B";
  route: string[];
  route_index: number;
  location_type: "conveyor" | "queue" | "machine" | "qc" | "finished" | "scrapped";
  location_id: string;
  progress: number;
  remaining_process_ticks: number;
  status: "moving" | "queued" | "processing" | "blocked" | "rerouted" | "inspecting" | "completed" | "scrapped";
  rerouted: boolean;
  quality_score: number;
  created_tick: number;
  completed_tick: number | null;
  wait_ticks: number;
};

export type Alarm = {
  id: string;
  severity: "INFO" | "WARNING" | "CRITICAL";
  code: string;
  source: string;
  message: string;
  tick: number;
};

export type FactorySnapshot = {
  seed: number;
  tick: number;
  running: boolean;
  speed_multiplier: number;
  lines: LineState[];
  machines: Machine[];
  junctions: Junction[];
  conveyors: ConveyorBelt[];
  batches: Batch[];
  inventory: {
    raw_units: Record<string, number>;
    wip_units: number;
    wip_batches: number;
    finished_units: Record<string, number>;
    scrapped_units: number;
  };
  qc: {
    id: string;
    status: "ACTIVE" | "DEGRADED";
    bypass_allowed: boolean;
    min_quality_score: number;
    max_wip: number;
    max_queue: number;
    active_batches: string[];
    queue: string[];
    passed_batches: number;
    failed_batches: number;
    pass_rate_pct: number;
  };
  metrics: {
    factory_status: "NORMAL" | "DEGRADED" | "CRITICAL" | "RECOVERED";
    throughput_upm: number;
    baseline_throughput_upm: number;
    active_machines: number;
    failed_machines: number;
    total_machines: number;
    queued_batches: number;
    blocked_batches: number;
    completed_batches: number;
    completed_units: number;
    total_power_kw: number;
    energy_budget_kw: number;
    cumulative_energy_kwh: number;
    qc_pass_rate_pct: number;
    capacity_violations: number;
  };
  alarms: Alarm[];
};

export type SessionEvent = {
  event_id: string;
  seq: number;
  ts: string;
  type: string;
  phase: string | null;
  agent_id: string;
  payload: Record<string, unknown>;
};

export type EnvStatus = {
  env_id: string;
  state: string;
  app: { app: string; seed: number; scenario: Array<Record<string, unknown>> };
  agent: { model: string; config: string; provider?: "local" | "baseten" } | null;
  clean_start: boolean | null;
  error: string | null;
};

export type ObjectiveEntry = {
  id: string;
  level: string;
  kind: "answer" | "action";
  title: string;
  task: string;
  scenario?: Array<Record<string, unknown>>;
};

export type SessionInfo = {
  session_id: string;
  env_id: string;
  objective_id: string;
  status: "RUNNING" | "VERIFIED" | "STOPPED" | "ERROR";
  error: string | null;
};

export type VerifierCheck = { name: string; passed: boolean; detail?: string };

export type SessionResult = {
  outcome: string;
  answer: unknown;
  verifier: { success: boolean; score?: number; checks?: VerifierCheck[]; unexpected_changes?: string[] } | null;
  metrics: { steps: number; generated_tokens: number; repairs: number; subagents: number };
};

export type ChatReply = {
  matched: string | null;
  session: SessionInfo | null;
  objectives: Array<{ id: string; title: string; kind: string }>;
};

export type FactoryToolsResponse = {
  generated: Array<{
    name: string;
    revisions: Array<{
      version: string;
      lifecycle: string;
      model: string;
      passed: boolean;
      passed_count: number;
      total: number;
      results: Array<{ name: string; passed: boolean; message: string }>;
      findings: Array<{ rule: string; message: string }>;
      slots: Record<string, string>;
    }>;
  }>;
};
