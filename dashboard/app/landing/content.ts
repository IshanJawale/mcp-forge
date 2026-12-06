/**
 * Landing page copy and numbers. Every figure comes from the project's own records: PLAN.md §2 (problem), §5
 * (architecture), §18.4c (prompt eval), TASK.md I15 (serving) and I19 (FactorySim runs),
 * tests/fixtures/llm/manifest.json (recordings). Scripted demo runs are labelled as such, never as results.
 */

export const HERO = {
  kicker: "AIP-2 · Plaksha University",
  title: "FORGE",
  line: "Small local models that read an app's docs, build their own tools and fix the plant.",
  sub: "No MCP server exists for the application. The agent studies its documentation, writes a tool, tests it in a sandbox, repairs it, and runs it on the live system. A hidden verifier judges the result.",
};

/** Text for each beat of the pinned 3D story (ids match story.ts). */
export const STORY: Record<string, { index: string; eyebrow: string; title: string; body: string; big?: string }> = {
  hero: {
    index: "00", eyebrow: "FactorySim · Kestrel Electronics, Plant 2",
    title: "Two lines. Six machines. One QC gate.",
    body: "A deterministic digital twin of an electronics plant, served like any business app: a REST API, an admin port and 16 pages of docs.",
  },
  problem: {
    index: "01", eyebrow: "The problem", big: "NO TOOL",
    title: "Agents are capped by the tools someone already built.",
    body: "M2's reflow oven overheats and trips offline. To recover, an agent has to call an API it has never seen. Nobody wrote an MCP server for this plant.",
  },
  pileup: {
    index: "02", eyebrow: "What happens without one", big: "PILE-UP",
    title: "Every tick, the line backs up.",
    body: "Batches queue in front of the dead oven, the belt jams and LINE-A's throughput collapses. The fix exists in the docs, but only as prose.",
  },
  forge: {
    index: "03", eyebrow: "The agent forges a tool", big: "FORGE",
    title: "Research. Spec. Build. Test. Repair. Execute.",
    body: "A 4B model on a laptop GPU reads the docs through hybrid retrieval, writes the tool slot by slot, tests it against a disposable staging copy, and repairs it from the failures.",
  },
  recover: {
    index: "04", eyebrow: "Back on live", big: "REROUTE",
    title: "Throttle both lines, divert LINE-A over C-X12.",
    body: "The registered tool runs on the live plant: M2 stays offline, its work crosses to LINE-B and returns through C-X23. Zero capacity violations.",
  },
  proof: {
    index: "05", eyebrow: "Judged, not claimed", big: "VERIFIED",
    title: "A hidden verifier reads the plant's state.",
    body: "Deterministic and LLM-free. It checks throughput, blocked batches, QC and capacity. The agent never sees it, its database or its admin port.",
  },
};

export const WHY = {
  eyebrow: "Why it matters",
  title: "The harness, not the parameter count.",
  points: [
    { k: "Tools are the ceiling", v: "Agentic systems fail when an objective needs an integration that does not exist yet, especially for software the model has never seen." },
    { k: "Frontier APIs are not an option", v: "Plants, hospitals and labs cannot send their systems to a cloud model. Everything here runs on one laptop with open-weight models and zero API spend." },
    { k: "Scaffolding vs scale", v: "We ask how much of the gap between a ~0.8B and a 9B model a well-built harness closes: structured actions, grammars, retrieval, templates and test-driven repair." },
    { k: "Integrity by construction", v: "Generated code never runs on the host. Tests and spec are frozen during repair, doc corrections need evidence, and the verifier is hidden and deterministic." },
  ],
  questions: [
    "RQ1 · Can a ~0.8B model learn an unseen app from its docs and build a working tool?",
    "RQ2 · How much of the 0.8B → 7–9B gap does the harness close?",
    "RQ3 · Do subagents the model starts itself help, and when?",
    "RQ4 · Is a small local decision model a better controller than fixed rules?",
    "RQ5 · Can the agent repair a tool after the app changes to v2?",
  ],
};

/** Architecture: the run's phases, then the isolated runtime. */
export const PHASES = [
  { id: "RESEARCH", text: "Hybrid RAG over the docs (BM25 + bge-small, RRF) and GET-only API probes. Scoped question subagents run in parallel." },
  { id: "SPEC", text: "A Pydantic ToolSpec: inputs, endpoints, steps and the tests that will judge it. Frozen once written." },
  { id: "BUILD", text: "The model fills a fixed MCP template slot by slot; each slot is statically checked (ruff, bandit rules) as it lands." },
  { id: "TEST", text: "Tests as data, run by the Sandbox Broker in a hardened container against a disposable staging copy of the app." },
  { id: "REPAIR", text: "A debugger subagent reads the failures and patches slots. Tests and spec cannot change; doc corrections need evidence." },
  { id: "EXECUTE", text: "The registered tool runs on live over MCP. Then the agent submits and the hidden verifier decides." },
];

export const RUNTIME = [
  { name: "Harness", where: "agent environment", text: "Our own asyncio agent loop: phases, JSON-schema grammars, context budgets, subagent manager, event bus. No LangChain." },
  { name: "llama.cpp", where: "local GPU", text: "Qwen3.5 4B Q3_K_M builder (2.8 GB VRAM) with parallel slots for the lead and its subagents; Llama 3.2 1B decides." },
  { name: "Sandbox Broker", where: "control plane", text: "Starts generated MCP servers in locked-down containers on an internal network with no internet. The harness never touches Docker." },
  { name: "App environment", where: "isolated", text: "Live and staging copies of the app. The agent reaches only the public API; the admin port and database stay on the control plane." },
  { name: "Hidden verifier", where: "control plane", text: "Reads the live database or plant state after the run. Never mounted, indexed or imported by the agent." },
  { name: "Mission Control", where: "this site", text: "Launch an environment, ask in plain words, and watch every step stream in as it happens. The plant runs as its own app." },
];

/** Prompt eval, PLAN §18.4c: 3 tools / 25 tests, temperature 0, one run each (2026-12-05/06). */
export const PROMPT_EVAL = {
  caption: "Tool Factory prompts in isolation: build each tool slot by slot, run its 25 hidden tests with debugger-guided repair. One run per model at temperature 0; read small differences as noise.",
  columns: ["Model", "Quant", "Clean slots", "Tests passed", "Debugger slot / cause"],
  rows: [
    { model: "Qwen3.5 0.8B", quant: "Q8_0", slots: 53, tests: 8, debugger: "83% / 67%" },
    { model: "Qwen3.5 2B", quant: "Q4_K_M", slots: 73, tests: 6, debugger: "100% / 50%" },
    { model: "Qwen3.5 4B", quant: "Q3_K_M", slots: 93, tests: 8, debugger: "100% / 100%", primary: true },
    { model: "Qwen3.5 9B", quant: "Q4_K_M", slots: 93, tests: 14, debugger: "100% / 100%" },
    { model: "Qwen3-Coder 30B-A3B", quant: "Q4_K_M", slots: 93, tests: 11, debugger: "83% / 83%" },
  ],
  total: 25,
};

/** Headline numbers (each with its source). */
export const STATS = [
  { value: "2.8 GB", label: "VRAM for the primary 4B model", note: "Matches the 9B on clean slots (93%) and diagnosis (100%)" },
  { value: "3 / 3", label: "FactorySim answer objectives solved live by the 4B", note: "28–33 s each, verifier-checked" },
  { value: "257 tok/s", label: "0.8B on the laptop GPU", note: "9B: 58 tok/s in 5.7 GB · RTX 5060 Laptop, 8 GB" },
  { value: "$0", label: "API spend", note: "Open-weight models only, served locally with llama.cpp" },
];

export const FINDINGS = [
  { title: "Quantization hurts code first", text: "On the 2B, Q4 → Q3 → Q2 drops tests passed 6 → 1 → 0, while the test writer and debugger degrade slowly." },
  { title: "4B is the sweet spot", text: "Qwen3.5 4B at Q3_K_M matches the 9B on clean slots and diagnosis in 2.8 GB, leaving room for 3 parallel subagents." },
  { title: "Bigger is not automatically better", text: "Qwen3-Coder 30B at Q4_K_M is no better than the 9B and needs ~19 GB split across CPU and GPU." },
  { title: "Repair is the next lever", text: "No model yet builds a tool that passes all its tests first time; repairs rarely raise the pass count. That is where the work is now." },
];

/** FactorySim live runs, TASK.md I19. */
export const RUNS = [
  { objective: "Sensor batches completed", kind: "answer", result: "pass", detail: "4B · 33 s" },
  { objective: "Which machine is offline", kind: "answer", result: "pass", detail: "4B · 30 s" },
  { objective: "Throughput gap", kind: "answer", result: "pass", detail: "4B · 28 s" },
  { objective: "Recover M2 overheat", kind: "recovery", result: "partial", detail: "4B unscripted: full research → repair loop, verifier 0.71" },
  { objective: "Recover M5 jam", kind: "recovery", result: "partial", detail: "4B unscripted: tests fail after one repair" },
  { objective: "Recover M2 / M5 (demo playbook)", kind: "demo", result: "scripted", detail: "Verifier 1.0 in 196 s / 198 s. Scripted directions, shown as a demo, not counted as a result" },
];

export const CTA = {
  title: "Watch it work.",
  body: "Launch an isolated plant, ask the agent to recover it, and follow every step. The plant runs as its own app beside it.",
  primary: { label: "Open Mission Control", href: "/mission" },
  secondary: { label: "Open the plant", href: "/plant" },
};
