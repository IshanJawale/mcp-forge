# alternative.md: FactorySim, a visual demo app

**Status: proposal (2026-12-05). Not adopted yet.** [PLAN.md](PLAN.md) is still the source of truth.
If we accept this, the changes in §10 go into PLAN.md, TEAM.md and CLAUDE.md in the same PR, and
this file is deleted or kept as the decision record.

---

## 1. Why change the demo app

ShopSim works well as a benchmark, but it is a poor thing to watch. It has no screen. Everything the
agent does lands as rows in a database (a refund, a ticket), so during the demo the audience only sees
the agent's side: docs, code, tests. The app itself looks like nothing happened, even when the agent
did everything right.

Both of us reached the same answer separately:
- **Ishan:** a warehouse with robots on a grid, where a wrong tool makes a robot drive to the wrong shelf.
- **Soham** (poster draft): an **autonomous factory digital twin**, where a failed machine forces the
  agent to reorganise production.

A factory contains the warehouse (raw materials, finished goods, AGVs carrying pallets), so this
proposal merges the two into one app: **FactorySim**.

**What changes:** the application the agent learns, and what the dashboard shows of it.
**What stays the same:** the research questions, the harness, the Tool Builder, the traps as a concept,
the deterministic verifier, the isolation rules and the "from scratch" trials. FactorySim is one more
app behind the same interfaces (`SimEnv`, admin API, snapshot → diff → verify).

## 2. Proposal in one table

| | Now (PLAN.md) | Proposed |
|---|---|---|
| Demo app | ShopSim | **FactorySim** |
| Second curated app | ClinicSim (not started) | **FactorySim** (replaces ClinicSim) |
| Experiments | ShopSim + ClinicSim + AppForge seeds | **ShopSim + FactorySim** + AppForge seeds |
| App view in the dashboard | public counters only (§17.3) | **live factory floor**: actual state as it changes, never the expected outcome |
| Verifier | snapshot diff per objective | snapshot diff, **plus constraint-based checks** for planning objectives (§6) |
| AppForge | generic domains | optional `factory` domain template that reuses the floor renderer (stretch) |

**Keep ShopSim.** Its 8 objectives, verifiers, reference solutions and tests already exist and pass.
The experiment grid doesn't need visuals, and two hand-built apps from different domains make RQ1
("learn an unseen app from its docs") more convincing than one. ShopSim simply stops being the app
on stage.

---

## 3. FactorySim at a glance

A fictional mid-size plant, *Kestrel Components* (Pune), that makes electric-scooter parts: motor
housings, battery packs and controllers. All names, data and documents are invented.

```
 RAW MATERIAL ──► LINE A:  M1 cut ──► M2 mill ──► M3 weld ──────┐
 WAREHOUSE    └─► LINE B:  M4 mill ──► M5 press ──► M6 assemble ─┴──► QC-1 / QC-2 ──► FINISHED GOODS ──► DOCK
                           M7 (backup CNC, high energy)

 AGV-1 … AGV-4 carry pallets between zones on a grid · charging bay · energy meter per machine
 Tariff windows: off-peak / peak (IST) · two shifts per day
```

| Aspect | Design |
|---|---|
| Tables (~14) | machines, lines, products, routings (product → operations → eligible machine *capabilities*), work_orders (qty, due time, priority), jobs (work order × operation × machine, planned start/end), materials, lots, inventory (location × SKU × lot: on_hand, reserved), agvs (cell, battery, task), transport_tasks, telemetry (temperature, vibration; seeded history), alarms, maintenance_tickets, qc_inspections, tariff_windows |
| API | REST under `/v1` and `/v2`, same style as ShopSim: bearer tokens, cursor pagination, error envelope with hints, no OpenAPI (docs are the only reference) |
| Docs (RAG corpus) | ~25 pages: overview, auth, conventions, one page per resource, machine spec sheets, operating policies, maintenance procedures, safety rules, error codes, changelog, migration-v2. Intentional drift listed in `hidden/factory/doc_drift.yaml` |
| Clock | simulated, as in ShopSim: one second per API request, frozen start time, so results are deterministic |
| Admin port | same admin API as ShopSim (reset, version, snapshot, stats), control network only |

### 3.1 The plant changes only through writes

The factory does **not** run by itself between requests. Its state (the schedule, machine status,
inventory, AGV tasks) changes only when an API write changes it. A pure function, the **projector**,
`project(state) -> timeline`, plays the current plan forward deterministically: when each job runs,
where each AGV goes, when each order finishes, how much energy each tariff window uses.

- The **dashboard** animates the projector's timeline, so after every write the floor shows what the
  new plan will do: rerouted jobs, AGVs moving, orders turning green or red.
- The **verifier** runs the same projector on the after-snapshot (§6).

Rejected alternative: a plant that ticks on its own. Then the database changes even when the agent does
nothing, so the verifier's diff fills with noise. It also races with the agent and with parallel
subagents, which breaks determinism and replay.

---

## 4. Objectives

Eight, L1–L4, like ShopSim. The public file holds only `id`, `level`, `kind`, `title`, `task` and
`answer_schema`. Traps, verifiers and reference solutions live in `hidden/factory/`.

| ID | Level | Kind | Task (short) | Main traps |
|---|---|---|---|---|
| `factory-line-b-down` | L1 | answer | how many Line B machines are `DOWN` or `MAINTENANCE` | enum case, pagination |
| `factory-overheating` | L2 | answer | IDs of machines whose mean spindle temperature in the last full shift exceeded their spec-sheet limit | telemetry pagination (thousands of readings), deci-°C units, shift boundaries in IST |
| `factory-scrap-rate` | L2 | answer | the line with the highest scrap rate in March 2026 | QC defect codes, IST dates, full pagination |
| `factory-quarantine-lot` | L3 | action | put every pallet from supplier lot `L-2231` on QC hold and move it to the quarantine zone | look-alike lot `L-2213`, AGV grid drift, flaky commit on transport tasks |
| `factory-vibration-tickets` | L3 | action | open one maintenance ticket per machine whose vibration exceeds its spec, skipping machines with an open ticket | spec values only in the spec-sheet docs, batch max drift, 207 partial batch |
| `factory-agv-restock` | L4 | action | restock line-side buffers below their minimum from the raw warehouse with AGVs | AGVs under 20 % battery must charge first, `(x, y)` vs `(row, col)` drift, available = on_hand − reserved |
| **`factory-machine4-recovery`** | L4 | action | **M4 has failed. Move every pending M4 job to a capable machine so all work orders due by Friday 18:00 IST stay on time, no machine exceeds capacity, and peak-window energy stays under the budget** | capability ≠ machine type, rate per hour vs per minute, tariff window in IST, 409 for jobs already started, idempotent job moves, rate limit |
| `factory-peak-shift` | L4 | action | move non-urgent jobs out of the peak tariff window without making any order late | energy in Wh, not kWh; priority enums; 207 partial batch |

`factory-machine4-recovery` is the headline demo objective (§7). It also makes the poster's "minimise
energy" checkable: we turn it into a hard budget, because "minimal" has no deterministic answer the
verifier could check against.

---

## 5. Traps: ShopSim's set, in factory form

Every trap stays deterministic (counted in requests, not seconds), as in PLAN §7. The difference is
that many failures now show on screen.

| Trap ID | FactorySim behaviour | What the audience sees if the tool ignores it |
|---|---|---|
| `TRAP-PAGINATION` | cursor pagination on machines, jobs, telemetry (default 20, capped at 50) | only the first 20 jobs move; the rest of the Gantt chart stays red |
| `TRAP-AUTH-EXPIRY` | access token expires after 50 requests; single-use refresh tokens | the run stops halfway; AGVs stand still |
| `TRAP-RATE-LIMIT` | 5 writes per rolling 2 s on schedule and AGV commands; 429 + `Retry-After` | some jobs never move |
| `TRAP-DOC-DRIFT` | docs say AGV targets are `{x, y}`; the API takes `{row, col}`. Docs say `station_code`; the API wants `machine_id`. The changelog has the truth | **an AGV drives to the wrong cell** |
| `TRAP-DATE-FORMAT`, `TRAP-TIMEZONE` | filters in `DD-MM-YYYY`; shifts and tariff windows in IST; timestamps UTC | jobs land in the peak window; energy bar goes red |
| `TRAP-ENUM-CASE` | enums are case-sensitive; the quickstart uses `status=down` | "no machines are down" |
| `TRAP-IDEMPOTENCY` + `TRAP-FLAKY-COMMIT` | every 7th transport task or job move commits, then returns 503; `Idempotency-Key` replays the original result | **two AGVs head for the same pallet** |
| `TRAP-PARTIAL-BATCH` | bulk reschedule returns 207 with a per-item 409 for jobs already started | some jobs silently stay on M4 |
| `TRAP-UNITS` | temperature in deci-°C, energy in Wh, machine rate in units per hour | wrong machines flagged; energy budget blown ×1000 |
| Domain rules | capability ≠ machine type; QC hold blocks moves (423); lots look alike; a machine in maintenance accepts no jobs | 409/422/423, or the wrong pallets moved |
| Version v2 | `/v1` → 410; `machine` becomes `station` in paths; AGV targets become nested objects; one change is left out of the changelog on purpose | the self-healing twist (PLAN §6.7) |

---

## 6. Verification

Still **deterministic and LLM-free** (CLAUDE.md hard rule). Two kinds of check:

1. **Diff-based**, exactly as ShopSim (`simapp/verifier.py`): answer sets, expected inserts and
   updates, and `Allowed` side effects. Used for L1–L3.
2. **Constraint-based**, new, for planning objectives (`machine4-recovery`, `peak-shift`,
   `agv-restock`). Many plans are correct, so the verifier does not compare with one expected diff. It
   runs the projector on the after-snapshot and checks hard constraints: no job on M4, every affected
   order on time, no machine over capacity, peak energy under budget, no change outside the allowed
   tables and columns. `success` = all constraints hold and no forbidden change; `partial` = share of
   constraints met, minus the stray-change penalty. The hidden reference solution proves each
   objective is solvable.

### 6.1 The LLM judge from the poster draft

The poster draft adds an **LLM-as-a-Judge** next to the verifier. That fits only under these rules:
- It **never decides success**. Success, scores and every reported metric come from the verifier and
  the event log (PLAN §3, §6.5).
- It runs on a **local** model (for example Llama 3.2 3B in `llm-decider`), never a paid API.
- It judges what the verifier can't see: whether the agent's `submit.summary` explains the plan
  faithfully, whether it states its constraints, and whether it is honest about what it skipped.
- It becomes an **RQ5 measurement**: how often the judge agrees with the verifier, and where it is
  fooled (a confident summary of a failed run). That's a genuine finding either way.

---

## 7. What the demo shows

### 7.1 The factory view (dashboard, PLAN §17.3)

```
┌──────────────────────────── FACTORY FLOOR (live) ────────────────────────────┐
│ RAW ▣▣▣  →  [M1]→[M2]→[M3] ─┐                       energy  ▇▇▇▅▃  budget ── │
│              [M4✗]→[M5]→[M6] ┴→ [QC] → FINISHED ▣▣   peak window 14:00–18:00 │
│              [M7 spare]                                                      │
│  AGV-1 ●→   AGV-2 ●   AGV-3 ⚡   AGV-4 ●→                                      │
├──────────────────────────── SCHEDULE (Gantt) ────────────────────────────────┤
│ M2  ███ ░░J-114░░ ███          ░ = rerouted by the agent (dashed outline)    │
│ M4  ✗ failed                                                                 │
│ M7  ░░J-117░░ ░░J-121░░                                                      │
├──────────────────────────── ORDERS ──────────────────────────────────────────┤
│ WO-301 ✓ on time   WO-302 ✓   WO-305 ✗ late → ✓ after reroute                │
└──────────────────────────────────────────────────────────────────────────────┘
```

- Fed by the Control API from admin snapshots and the projector, on the control network. The agent
  never sees this view.
- **Rule change from PLAN §17.3:** the panel may show the app's **actual** state as it changes during
  the run. It must never show the **expected** outcome or the verifier's checks; those still appear
  only after `run.submitted` or `run.gave_up`.
- Writes are highlighted as they land, so each tool call has a visible effect.
- The same view replays from the event log plus snapshots, so a replay looks identical to a live run
  (PLAN §16, §17.5).

### 7.2 Demo script (replaces PLAN §19 steps 2–7)

1. **Disruption.** The operator clicks *Fail M4*. M4 turns red; three orders turn red on the board.
2. **Objective.** "M4 has failed. Reorganise production so pending orders stay on time, within the
   energy budget."
3. **Research in parallel.** Two researchers: one on machines and routings, one on scheduling, the
   tariff and the energy policy. The docs panel highlights chunks.
4. **Build ∥ test.** The spec `reroute_jobs(machine_id, deadline, energy_budget_wh)`; code fills in
   slot by slot; test cases appear.
5. **Visible failure on staging.** The first version moves only 20 of 31 jobs (pagination), or schedules
   into the peak window (IST vs UTC). The staging floor shows it. Diagnosis, doc lookup, patch v0.2.
6. **Execute on live.** Jobs slide from M4 to M2 and M7 on the Gantt chart, orders turn green, the
   energy bar stays under budget.
7. **Verdict.** The hidden verifier is revealed: every constraint holds, no stray changes.
8. **Twist.** *Switch to v2*: the tool breaks (`410`), the agent reads the changelog, records a
   verified doc correction, patches to v1.0.

---

## 8. Reconciling with Soham's poster draft

The poster draft and PLAN.md mostly agree. The differences, and what this proposal suggests:

| Poster draft | PLAN.md today | Suggestion |
|---|---|---|
| Factory digital twin as the environment | ShopSim | adopt (this file) |
| "Master orchestrator" | lead agent + controller (§9, §11) | same thing; use "lead agent (orchestrator)" so both terms connect |
| Domain subagents: Maintenance, Production, Inventory, Quality, Energy | archetypes: `researcher`, `builder`, `test_writer`, `debugger` (CLAUDE.md requires these terms) | keep the archetypes. A domain is the **scope** of a researcher (`researcher`, scope `docs:maintenance,machines`). The poster can label them "researcher · maintenance" |
| "Required tool available? Yes → use it" | registry starts empty each trial (§14.1); reuse only via `carry_over` | add a demo config with **starter read tools** (`get_machine_status`, `get_inventory`, `get_schedule`) carried over; experiments keep the empty registry by default |
| MCP Forge | Tool Builder (§13) | the project is now called **FORGE**, so call the component the **Tool Builder**; then "Forge" always means the whole system |
| LLM-as-a-Judge contributes to the verdict | verifier only, LLM-free | judge as a secondary, reported signal only (§6.1) |
| "Minimise energy consumption" | — | a hard energy budget the verifier can check (§4) |
| RQ5: semantic vs deterministic evaluation | RQ5: self-healing after v2 | keep self-healing; add judge–verifier agreement as RQ6 or fold it into RQ4's evaluation |
| Title "AgentOS: A Self-Extending Multi-Agent Framework", general purpose | small local models + harness (RQ1–RQ2) | the poster title becomes **FORGE: Autonomous Framework for Orchestration, Reasoning, Generation and Execution**. The framework is the contribution, and the small-model question is the experiment. Keep the hypothesis on the poster |
| ShopSim not on the poster | — | fine; the poster is about the demo. The report still covers both apps |

The poster's own rule stands: show the factory recovery as the **intended** scenario until a run has
actually passed the verifier.

---

## 9. Cost and schedule

| Work | Owner | Est. (wk) | Notes |
|---|---|---|---|
| Move ShopSim's shared runtime (errors, context: auth, pagination, idempotency, rate limit; admin API; verifier) into a shared `simapp/core/` | Ishan | 0.5 | ShopSim tests must still pass unchanged |
| FactorySim seed + API + projector | Ishan | 1.25 | deterministic seed; edge cases planted (lot look-alike, jobs already started on M4) |
| Docs (~25 pages) + drift list | Ishan | 0.5 | |
| Objectives, hidden verifiers (incl. constraint-based), reference solutions, tests | Ishan | 0.75 | same guarantees as `tests/simapp/test_objectives.py` |
| Factory view: floor, Gantt chart, order board, energy bar; snapshot/projector feed | Soham | 0.75 | inside S12; builds against recorded snapshots |
| Starter-tool demo config, LLM judge (local) | Soham | 0.5 | optional |
| **Total** | | **≈ 4.25** | Ishan ≈ 3, Soham ≈ 1.25 |

Ishan's track is already ≈ 14.5 weeks (TEAM.md). To make room: FactorySim replaces ClinicSim (stretch
anyway), and the AppForge factory template stays a stretch goal. If that's still too much, move I13
(experiment runner) to Soham as TEAM.md's re-balancing rule already allows.

**When:** the harness milestones M1–M2 stay on ShopSim, so nothing waits for FactorySim. Build it in
weeks 5–8; it has to be ready for M4 (week 9), and the M5 demo rehearsal (week 10) runs on it.

---

## 10. Changes to the other docs if accepted

- **PLAN.md:** §1 and §4 (demo walkthrough on FactorySim), §6.1–6.3 (second app, its objectives), §6.5
  (constraint-based verification), §7 (factory forms of the traps), §17.3 (App State panel may show
  actual state), §18.2 (task suite: ShopSim + FactorySim), §19 (demo script), §21 (repo layout:
  `simapp/core/`, `simapp/factory/`, `hidden/factory/`), §25.3 (open decisions).
- **TEAM.md:** new Ishan items for FactorySim; the factory view in S12; ClinicSim dropped from stretch.
- **CLAUDE.md:** Status and repo map.
- **AGENT.md:** only if we add the starter-tool config or the judge.

## 11. Open decisions

1. Adopt FactorySim as the demo app? (Smaller fallback: the warehouse-and-AGV part only, ~2 weeks.)
2. Keep ShopSim in the experiment grid? (Recommended: yes.)
3. LLM judge: secondary signal only, local model? (Recommended: yes, never part of success.)
4. Domain subagents as researcher scopes, keeping the four archetypes? (Recommended: yes.)
5. Starter read tools in the demo config? (Recommended: yes for the demo, no for experiments.)
6. Plant clock: static state + projector (recommended) or a plant that ticks on its own?
