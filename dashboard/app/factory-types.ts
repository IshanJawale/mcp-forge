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

export type ChatEvent = {
  event_id: string;
  seq: number;
  ts: string;
  type: string;
  phase: string | null;
  agent_id: string;
  payload: Record<string, unknown>;
};

export type ChatSessionState = {
  session_id: string;
  message: string;
  status: "RUNNING" | "COMPLETED" | "ERROR";
  execution_mode: string;
  model_name: string;
  reply: string;
  error?: string | null;
  components_used: string[];
  retrieved_docs: Array<{ chunk_id: string; page: string; heading: string; kind: string; excerpt: string }>;
  api_calls: Array<{ method: string; path: string; status: number; summary: string }>;
  generated_tool?: {
    name: string;
    version: string;
    spec: Record<string, unknown>;
    source: string;
    static_ok: boolean;
    findings: Array<{ rule: string; message: string; slot?: string; line?: number }>;
    test_report: {
      tool: string;
      version: string;
      static_ok: boolean;
      results: Array<{ name: string; source: string; passed: boolean; message: string }>;
    };
  } | null;
  verdict?: {
    success: boolean;
    checks: Record<string, boolean>;
    throughput_before: number;
    throughput_after: number;
    blocked_before: number;
    blocked_after: number;
    power_kw: number;
    qc_pass_rate_pct: number;
    llm_judge?: Record<string, unknown>;
  } | null;
};

export type FactoryToolsResponse = {
  builtin: Array<{ name: string; kind: string; access: string; description: string; endpoint: string }>;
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
