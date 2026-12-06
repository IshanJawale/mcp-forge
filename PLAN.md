# AgentOS — Project Plan

> **Small local models that read an unfamiliar application's documentation, build their own MCP tools, break them, and fix them.**
> A from-scratch agent harness lets a ~0.8B model learn an application it has never seen, decide when to run subagents in parallel, build MCP tools, debug them against realistic failures, and complete the objective, all inside a reproducible Docker environment.
> **Primary model (decided 2026-12-06, §18.4c):** Qwen3.5 **4B Q3_K_M** for development, the demo and the main full-system runs; ~0.8B and 9B are the comparison points.

This is the single source of truth for the design. Companion docs:
- [AGENT.md](AGENT.md): runtime agents, the action schema, prompts, subagent and decision rules
- [CLAUDE.md](CLAUDE.md): working guide for coding assistants on this repo

When the design changes, update this file in the same change.

---

## Table of contents
1. [Summary](#1-summary)
2. [Problem and research questions](#2-problem-and-research-questions)
3. [How course concepts are used](#3-how-course-concepts-are-used)
4. [End-to-end walkthrough](#4-end-to-end-walkthrough)
5. [System architecture](#5-system-architecture)
6. [SimApp: the fake application environment](#6-simapp-the-fake-application-environment)
7. [Traps: where real failures come from](#7-traps-where-real-failures-come-from)
8. [AppForge: generating apps from a seed](#8-appforge-generating-apps-from-a-seed)
9. [The harness (built from scratch)](#9-the-harness-built-from-scratch)
10. [Subagents](#10-subagents)
11. [Decision LLM (controller)](#11-decision-llm-controller)
12. [Documentation RAG and the corrections memory](#12-documentation-rag-and-the-corrections-memory)
13. [Tool Builder pipeline](#13-tool-builder-pipeline)
14. [Sandbox and reproducibility](#14-sandbox-and-reproducibility)
15. [Model serving](#15-model-serving)
16. [Events, API and replay](#16-events-api-and-replay)
17. [Frontend and control plane](#17-frontend-and-control-plane-results--live-demo)
18. [Experiments](#18-experiments)
19. [Demo plan](#19-demo-plan)
20. [Technology stack](#20-technology-stack)
21. [Repository layout](#21-repository-layout)
22. [MVP scope and limits](#22-mvp-scope-and-limits)
23. [Roadmap](#23-roadmap)
24. [Risks and mitigations](#24-risks-and-mitigations)
25. [Deliverables, abstract and open decisions](#25-deliverables-abstract-and-open-decisions)

---

## 1. Summary

**Setup.** A fake application (**SimApp**) runs in Docker. It has a REST API, a database, and markdown documentation. The agent gets an objective such as *"Refund every order from Pune customers that was delayed by more than 5 days"*. No MCP tool exists that can do this. The agent must:
1. study the documentation (RAG) and probe the API read-only,
2. design and build an MCP tool,
3. test it against a disposable staging copy of the app,
4. hit real problems built into the app (pagination, expiring tokens, rate limits, documentation that is wrong, ...) and repair the tool,
5. run the tool against the live app, check its own work, and submit.

A hidden **verifier** then inspects the app's database to decide whether the objective was really achieved.

**What's new:**
- **Scaffolding vs scale.** A ~0.8B model inside a carefully engineered harness is compared with a 7–8B model, with and without the harness. We measure how much of the gap the harness closes.
- **Self-directed subagents.** The model itself decides whether to start subagents that work in parallel (research doc sections, build independent tools, write tests). Each subagent has a small, focused context, which suits small models.
- **A separate local decision LLM** (a small Llama model, from a different family than the builder) controls the workflow (phase changes, whether to start subagents, repair vs rebuild, when to stop). It is scored against a rule-based controller.
- **Fully local, zero API cost.** Every model is an open-weight checkpoint served on our own hardware: one laptop runs everything (§15.1). No paid or frontier APIs.
- **Self-healing tools.** If the app changes to "API v2" mid-session, the tool breaks and the agent repairs it.
- **Apps nobody has seen before.** AppForge generates a new app from a seed, so the model cannot have memorised its API. A judge can pick the seed live during the demo.

**Non-goals:** real third-party APIs, paid or frontier LLM APIs (local open-weight models only), general-purpose software generation, training foundation models, any internet access during runs.

---

## 2. Problem and research questions

Agentic systems are capped by the tools developers have already built. They fail when an objective needs an integration that doesn't exist, especially for software the model has never seen. Strong results usually come from large frontier models. It's unclear how much depends on the **model** and how much on the **harness** around it.

**Research questions**

| # | Question | Measured by |
|---|---|---|
| RQ1 | Can a small local model (~0.8B) learn an unseen application from its documentation and build a working MCP tool that completes an objective? | verifier success rate on curated + generated apps |
| RQ2 | How much of the gap between ~0.8B and 7–8B does the harness close? | success / repairs / tokens across the model × harness grid |
| RQ3 | Do subagents that the model starts itself help, and when? | success, wall time, tokens: subagents on vs off |
| RQ4 | Is a local decision LLM a better workflow controller than fixed rules? Does a purpose-built decision model (Laya, fine-tuned on our runs) beat both? | outcome metrics + agreement with hand-labelled decision points |
| RQ5 | Can the agent detect and repair a tool that broke because the app changed? | recovery rate and repairs needed after the v1 → v2 switch |

**Hypothesis.** The harness (structured actions, phase-restricted grammars, retrieval, templates, test-driven repair) explains most of the difference between "fails" and "succeeds" for small models. Model size matters most on the hardest objectives (several traps at once). Subagents help on objectives with independent parts and cost extra tokens on simple ones.

---

## 3. How course concepts are used

| Concept | Role in AgentOS | Evidence it matters |
|---|---|---|
| **MCP** | Every tool the agent builds is a standard MCP server (SDK 2.x `MCPServer`, formerly FastMCP), called through a real MCP client | The generated tools work in any MCP client |
| **Multi-agent systems** | Lead agent plus subagents it starts itself (researcher, builder, test writer, debugger), run in parallel | RQ3: subagents on vs off |
| **RAG** | Documentation as the knowledge base; hybrid retrieval; a corrections memory the agent writes to | Ablation: retrieval vs dumping docs into context; with vs without corrections |
| **Decision LLM** | Local controller for phase changes, starting subagents, repair vs rebuild, stopping | RQ4: LLM vs rules; decision accuracy |
| **Model compression / efficiency** | Sub-1B and 4-bit quantised models running locally; optional study of quantisation level | RQ2 grid; optional Q4 vs Q8 |
| **LLM evaluation** | Deterministic verifier on the database, hidden reference solutions, decision labelling | All metrics come from the verifier and event logs, not an LLM judge |
| **Agentic engineering** | Pydantic action schemas, constrained decoding, loop guards, budgets, event sourcing | Ablations: no grammar, no phases, no repair loop |

---

## 4. End-to-end walkthrough

**App:** ShopSim (curated). **Objective:** *Refund every order from customers in Pune whose delivery was delayed by more than 5 days. Use refund reason `DELAY`.*

| Phase | What happens | Typical events |
|---|---|---|
| 0 Setup | Harness starts the session: app `shopsim@v1` seed 42, a staging clone, model servers, empty tool registry | `session.started` |
| 1 Research | Controller: *start 2 researcher subagents?* → yes. Researcher A reads `orders` + `pagination` docs. Researcher B reads `refunds` + `auth`. Both use `api_probe` (GET only) to confirm field names. Both return `ResearchNotes` | `decision.made`, `subagent.spawned`, `docs.retrieved`, `api.probe` |
| 2 Spec | Lead merges the notes into a `ToolSpec`: `refund_delayed_orders(city, min_delay_days, reason)` | `tool.spec_written` |
| 3 Build ∥ Test | Controller: *start in parallel?* → yes. A builder subagent fills the template; a test-writer subagent writes `TestCase`s from the spec only | `tool.code_written`, `tool.tests_written` |
| 4 Test | Tool runs in the sandbox against **staging**. Test fails: "expected 47 refunds, got 20" | `tool.test_run` (failed) |
| 5 Repair | Debugger subagent diagnoses it: the response has `next_cursor` and the docs mention cursor pagination. The tool is patched (v0.2). Retest: 401 on page 3 (token expired after 50 requests, trap). Patched (v0.3) with token refresh. Tests pass | `tool.repair`, `tool.test_run` |
| 6 Register | Static checks + MCP smoke test pass. Tool registered `shopsim.refund_delayed_orders@0.3` | `tool.registered` |
| 7 Execute | Tool called on the **live** app. Gets 429 (rate limit) and retries with backoff (written into v0.3 after reading the docs' rate-limit section) | `tool.called`, `tool.result` |
| 8 Self-check | `api_probe` confirms no Pune orders delayed >5 days remain un-refunded | `api.probe` |
| 9 Submit | Agent submits. The hidden verifier compares the expected database changes to the actual ones: 47/47 refunds, no stray changes | `run.submitted`, `verifier.result` |
| 10 (Demo) API v2 | Operator switches to v2 (`reason` → `refund_reason`, auth header changes). Tool fails; the agent re-reads the changelog and repairs it to v1.0 | `app.version_changed`, `tool.repair` |

The verifier is **hidden from the agent** by default. The agent must check its own work, as it would in the real world.

---

## 5. System architecture

### 5.1 Component diagram

```
 ┌────────────────────────────── docker compose ───────────────────────────────────────────┐
 │                                                                                          │
 │  ctrl network                                                                            │
 │  ┌──────────────┐   OpenAI-compatible   ┌────────────────────┐  ┌────────────────────┐   │
 │  │  HARNESS     │ ────────────────────► │ llm-builder        │  │ llm-decider        │   │
 │  │ (our code)   │   (+ JSON-schema      │ llama.cpp server   │  │ llama.cpp server   │   │
 │  │              │    grammar)           │ Qwen ~0.8B / 7–8B  │  │ Llama ~1B (local)  │   │
 │  │ agent loop   │ ────────────────────────────────────────────►└────────────────────┘   │
 │  │ phases       │                                                                        │
 │  │ subagent mgr │◄── SSE / REST ──► ┌───────────────┐       ┌─────────────────────────┐  │
 │  │ controller   │                   │ API (FastAPI) │◄────► │ DASHBOARD (Next.js)     │  │
 │  │ context mgr  │                   └───────────────┘       └─────────────────────────┘  │
 │  │ RAG index    │                                                                        │
 │  │ tool builder │── Sandbox Broker ──► starts sandbox containers                        │
 │  │ registry     │                                                                        │
 │  │ MCP client   │── MCP over HTTP ──────────┐                                           │
 │  │ event bus    │── api_probe (GET only) ─┐ │                                           │
 │  └──────────────┘                         │ │                                           │
 │  sim network (internal, no internet)      ▼ ▼                                           │
 │  ┌────────────────────┐   ┌────────────────────┐   ┌──────────────────────────────┐     │
 │  │ simapp-live        │   │ simapp-staging     │   │ tool sandbox containers      │     │
 │  │ spec runtime + DB  │   │ fresh clone / test │◄──│ generated MCP servers        │     │
 │  └─────────┬──────────┘   └────────────────────┘   └──────────────────────────────┘     │
 │            │ admin port (ctrl network only)                                              │
 │  ┌─────────▼──────────┐                                                                  │
 │  │ VERIFIER (hidden)  │  reads DB, compares to expected changes                          │
 │  └────────────────────┘                                                                  │
 └──────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.2 Components

| Component | Responsibility |
|---|---|
| **SimApp runtime** | A single FastAPI service that serves any app defined by an `AppSpec`: endpoints, auth, pagination, traps, versions, seeded SQLite data (§6) |
| **AppForge** | Generates `AppSpec` + docs + objectives + reference solutions + verifiers from a seed (§8) |
| **Verifier** | Hidden. Decides from database changes whether the objective succeeded (§6.5) |
| **Harness** | Our agent runtime, built from scratch: agent loop, phases, action parsing, context manager, budgets, loop guards (§9) |
| **Subagent manager** | Starts subagents in parallel and enforces their limits (§10) |
| **Controller (Decision LLM)** | Workflow decisions with a fixed set of allowed outputs; rule-based baseline (§11) |
| **Docs RAG + corrections memory** | Hybrid retrieval over the app's docs, plus doc corrections the agent has verified (§12) |
| **Tool Builder** | Spec → template → tests → sandbox → validation → register → repair (§13) |
| **Tool registry** | Generated tools, versions, provenance, stats (SQLite) |
| **MCP client** | Official MCP SDK client; calls generated tools over streamable HTTP inside the sandbox network |
| **Sandbox Broker** | Control-plane service that starts tool sandboxes with a fixed profile and resets staging; the harness has no Docker access (§14.2) |
| **Event bus** | Append-only typed events (JSONL) → dashboard, metrics, replay (§16) |
| **Experiment runner** | Runs the grid in §18 with a fresh environment per trial (§14.1), aggregates metrics |
| **Env Manager** | Starts/stops each session's isolated app environment and agent environment through Docker (§17.2); shared by the frontend and the experiment runner |
| **Control API + frontend** | Launch App → Launch Agent → Run objective → live view → verifier verdict → results and replay (§17) |

The diagram above is the logical view. At runtime each session gets its own isolated networks and containers (§17.2): the app environment and the agent environment are separate, and the agent environment can reach only the app's public API.

---

## 6. SimApp: the fake application environment

### 6.1 Two kinds of app: hand-built ShopSim, spec-driven AppForge apps
**ShopSim (built, `simapp/`)** is hand-written domain logic: FastAPI + in-memory SQLite, seeded with Faker (`en_IN`). On top sits a configurable layer (`SimAppConfig`: seed, version, role, trap toggles, limits). Writing it by hand gives a richer and more believable demo app than a generic interpreter can: a state machine, money rules, a wallet ledger, stock reservations and recalls.

| Aspect | ShopSim implementation |
|---|---|
| Scale (seed 42) | 17 tables: 520 customers, 45 sellers, 321 products, 6 warehouses, 1,176 inventory rows, 3,223 orders (Oct 2025 – Mar 2026), 5,506 items, 414 refunds, 277 returns, 828 tickets, 2,400 reviews, 710 wallet transactions |
| API | ~40 endpoints under `/v1` and `/v2`. OpenAPI/Swagger disabled, so the docs are the only reference |
| Clock | simulated: starts 2026-04-01 10:00 IST and advances 1 s per request, so results are deterministic |
| Admin port | `:9000`, `X-Admin-Token`: reset (with config overrides), version switch, snapshot, stats. Bound only on the control network |
| Docs (RAG corpus) | 32 markdown pages in `simapp/docs/shopsim/`, with intentional drift listed in `hidden/shopsim/doc_drift.yaml` |
| Objectives | 8 (L1–L4) in `simapp/objectives/shopsim.yaml`. Verifiers and reference solutions in `hidden/shopsim/` |

**AppForge apps (later, §8)** use the generic, spec-driven runtime below. The verifier interface (snapshot → diff → per-objective `check`) and the admin API are shared, so the harness can't tell the two kinds apart.

```python
class AppSpec(BaseModel):
    app_id: str                        # "shopsim"
    version: str                       # "v1"
    seed: int
    domain: str                        # "e-commerce"
    entities: list[EntitySpec]         # name, fields (name, type, enum values, units), relations
    endpoints: list[EndpointSpec]      # method, path, params, request/response schema, behaviour
    auth: AuthSpec                     # api_key header | bearer token with expiry | login flow
    pagination: PaginationSpec         # page | offset | cursor; page size; response field names
    rate_limit: RateLimitSpec | None   # requests per window (counted in requests, not seconds)
    conventions: ConventionSpec        # date format, timezone, money units, enum casing
    traps: list[TrapSpec]              # §7
    data: DataGenSpec                  # row counts, distributions (Faker, seeded)
    docs: DocsSpec                     # pages to render + intentional drift entries
    versions: dict[str, VersionDelta]  # v2 changes (renames, auth change, new required params)
```

### 6.2 Curated apps

| App | Domain | Example objectives |
|---|---|---|
| **ShopSim** (built) | orders, customers, payments, refunds, returns, inventory, tickets, wallet | see §6.3 |
| **ClinicSim** | patients, doctors, appointments, slots | reschedule a doctor's cancelled-day appointments to the next free slot; list no-show patients |
| **FleetSim** (stretch) | vehicles, trips, maintenance tickets | open maintenance tickets for vehicles over the service mileage; compute idle-time per depot |

### 6.3 Objectives
Each objective comes with a natural-language task, a difficulty level, the traps it involves, a hidden reference solution, and verifier rules.

| Level | Shape | Traps |
|---|---|---|
| L1 | single read endpoint, small result | 0–1 |
| L2 | read across pages / filtered joins | 1–2 |
| L3 | conditional writes (POST/PATCH) | 2–3 |
| L4 | multi-entity workflow with writes | 3–5 |

The public file (`simapp/objectives/shopsim.yaml`) holds only `id`, `level`, `kind` (`answer` | `action`), `title`, `task` and, for answers, `answer_schema`. Trap annotations, verifiers and reference solutions live in `hidden/shopsim/`.

| ID | Level | Kind | Task (short) | Main traps |
|---|---|---|---|---|
| `shopsim-platinum-maharashtra` | L1 | answer | count PLATINUM customers in Maharashtra | state code `MH`, pagination |
| `shopsim-late-pune-march` | L2 | answer | IDs of March orders from Pune customers delivered >5 days late | registered city vs `shipping_city`, IST boundaries, drift `min_delay_days` |
| `shopsim-courier-delays` | L2 | answer | courier with the highest share of >3-day-late deliveries in Q1 | full pagination (~1,700 orders), token expiry |
| `shopsim-delay-compensation` | L3 | action | 10% refund (rounded down to rupee) for Pune customers' >5-day-late orders, skip already compensated | COD → WALLET, existing refunds, paise, 503 + idempotency, 429 |
| `shopsim-recall-x1` | L3 | action | cancel unshipped X1 orders, ticket shipped/delivered ones | look-alike SKU X2, order state machine |
| `shopsim-ticket-escalation` | L3 | action | escalate stale OPEN LOW/MEDIUM tickets of PLATINUM customers | legal hold (423), batch 207, batch max 25 vs docs' 50, IST cutoff |
| `shopsim-rebalance-pune` | L4 | action | transfer 25 units BOM → PNQ where PNQ available < 10 and BOM ≥ 60 | warehouse code vs ID, available = on_hand − reserved, inactive products |
| `shopsim-damaged-returns` | L4 | action | approve and refund DAMAGED returns delivered ≥ 1 Mar IST, reject older ones | approve-before-refund, IST window, COD → WALLET |

Every objective has a reference solution that uses only the public API. A test (`tests/simapp/test_objectives.py`) proves each one passes its verifier, that no-ops fail, and that typical naive solutions fail: first page only, `shipping_city`/UTC, and retrying without idempotency.

### 6.4 What the agent gets
- The objective text and app base URL. The API key (a fake credential belonging to the task) is given to the tool through the sandbox env.
- `search_docs` / `read_doc` over the app's documentation.
- `api_probe`: **GET requests only**, budgeted (default 30 per run), against the live app. Any write must go through a tool the agent built, which is why building a tool is required.
- No access to the admin port, the verifier, reference solutions, or the database.

### 6.5 Verifier
- Before the run, snapshot the DB (`GET /admin/snapshot`). After submit, take the diff of DB changes (`simapp/verifier.py`: per table, inserted, deleted and updated rows with the changed columns).
- Each objective's `verify(before, after, answer)` (`hidden/shopsim/objectives.py`) recomputes the expected outcome from the *before* snapshot in plain Python. It then checks it against the diff, and treats any change outside the objective's `Allowed` side effects (tables, columns, row IDs) as an unexpected change.
- **Score:** `success` = every expected change present and no forbidden change. `partial` = fraction of expected changes present, minus a penalty for forbidden or stray changes.
- Read-only objectives (reports or exports) are checked against the reference solution's output (set or numeric comparison with tolerance).
- The verifier is deterministic and never calls an LLM.

### 6.6 Staging vs live
Tool tests run against **simapp-staging**: the same spec and seed, reset before each test run (by the Sandbox Broker, since the harness has no admin access). Writes made during testing never touch the live app that the verifier checks. The agent sees staging and live as two base URLs.

### 6.7 Versions and the v2 switch
`VersionDelta` defines breaking changes: field renames, a new auth scheme, a newly required parameter, or a changed pagination style. The operator (dashboard button or experiment runner) switches the live app's version through the admin port (`POST /admin/version`). The docs get a `CHANGELOG.md` entry for v2, written realistically, i.e. not perfectly complete.

ShopSim v2:
- `/v1` returns `410 api_version_retired`.
- Token request moves to a JSON body `{client_id, api_key}`, and tokens are bound to a version.
- Order delivery fields are nested under `delivery{promised_date, delivered_at, delay_days}`.
- Refunds use `reason_code` instead of `reason`.
- Refund destination `ORIGINAL` becomes `SOURCE`. This change is **left out of the changelog on purpose**, so it can only be recovered from the 422 hint.

---

## 7. Traps: where real failures come from

Traps make failures happen naturally instead of being scripted. Each trap has a *behaviour*, a *docs hint* (sometimes weak, sometimes wrong) and a *symptom* a careful agent can notice.

| Trap ID | Behaviour | Docs | Symptom if ignored |
|---|---|---|---|
| `TRAP-PAGINATION` | cursor (`data/has_more/next_cursor`, default 20, silently capped at 50) and legacy page-based (`items/total_pages`) on catalogue endpoints | `pagination.md`, not on each endpoint | counts too low |
| `TRAP-AUTH-EXPIRY` | access token expires after 50 authenticated requests; single-use refresh tokens | `authentication.md` | 401 `token_expired` mid-run |
| `TRAP-RATE-LIMIT` | 5 writes per rolling 2 s, `429` + `Retry-After` + `details.retry_after_ms` | `rate-limits.md` | 429 errors, partial writes |
| `TRAP-DOC-DRIFT` | `orders.md` documents `delay_days` / `min_delay_days`; API uses `delivery_delay_days` / `min_delivery_delay_days`. `tickets.md` says batch max 50; real max is 25 | **the docs are wrong**; the changelog has the truth | 400 `unknown_parameter`, KeyError, 422 `batch_too_large` |
| `TRAP-DATE-FORMAT` | filters and body dates are `DD-MM-YYYY`; responses are ISO | `conventions.md` | 400 with a hint |
| `TRAP-ENUM-CASE` | enums case-sensitive; the quickstart example uses `status=delivered` | `getting-started.md` (wrong), `conventions.md` (right) | silently empty results |
| `TRAP-IDEMPOTENCY` + `TRAP-FLAKY-COMMIT` | every 7th refund/transfer commits, then returns 503; `Idempotency-Key` replays the original 201 | `idempotency.md` | duplicate writes → unexpected changes |
| `TRAP-PARTIAL-BATCH` | `POST /tickets/batch-update` returns 207 with per-item 423/409 | `tickets.md` | some items silently fail |
| `TRAP-MONEY-UNITS` | integer paise; decimals → 422 | `conventions.md` | wrong amounts (×100) |
| `TRAP-TIMEZONE` | timestamps UTC; business days, filters and delay in IST | `conventions.md`, `orders.md` | off-by-one boundary cases (seeded edge orders at 18:30Z) |
| Domain rules | COD refunds → WALLET only; warehouse code ≠ ID; available = on_hand − reserved; look-alike recalled SKU; legal hold | resource pages and guides | 422/404/409, or silently wrong targets |

Difficulty comes from how many traps are active and how weak their hints are. Every trap is **deterministic**: token expiry and flaky commits count requests. The rate limit uses a short real-time window, so a client that honours `Retry-After` behaves the same way on every run.

---

## 8. AppForge: generating apps from a seed

`appforge generate --seed 1337` → `AppSpec` + docs + objectives + reference solutions + verifier rules.

1. **Domain sampling:** choose from domain templates (orders, appointments, bookings, inventory, tickets, library loans).
2. **Name randomisation:** entity and field names drawn from synonym sets (`customer/client/account`, `delay/lateness/overdue_by`) and path styles (`/v1/orders`, `/api/order-list`), so APIs differ structurally.
3. **Convention sampling:** pagination style, auth style, date format, units, enum casing.
4. **Trap sampling:** k traps for the target difficulty.
5. **Data generation:** seeded Faker data, including the edge cases that traps depend on (e.g. orders exactly 5 days late).
6. **Docs rendering:** Jinja templates → markdown pages (overview, auth, conventions, one page per resource, pagination, limits, errors, changelog), with any drift entries.
7. **Objective + verifier generation:** from objective templates tied to the domain.
8. **Solvability check (required):** run the hidden reference solution against the generated app. If it fails, or if the objective is trivial (e.g. an empty result set), reject the seed and draw again.

Everything is deterministic given the seed. Generated apps are split into **dev seeds** (used for tuning the harness) and **test seeds** (reported only, never looked at during development).

---

## 9. The harness (built from scratch)

The harness is a main contribution: everything that turns a tiny model into a reliable agent. We use the official MCP SDK only for MCP servers and clients. The agent loop, parsing, context and control are ours.

### 9.1 Agent loop
```
while not done:
    phase      = controller.current_phase(state)              # §11
    schema     = ACTION_SCHEMAS[phase]                         # phase-restricted action union
    context    = context_manager.build(state, phase, budget)  # §9.4
    raw        = llm.complete(context, json_schema=schema)     # constrained decoding
    action     = parse_and_validate(raw, schema)               # Pydantic; on failure → repair prompt (≤2)
    guard.check(action, state)                                 # loop/repetition/budget guards
    observation = dispatch(action)                             # harness tool, MCP tool, subagent op
    state.update(action, observation); events.emit(...)
    controller.maybe_transition(state)                         # rules or Decision LLM
```

### 9.2 Structured actions (Pydantic discriminated union)
Each step, the model produces **exactly one action** as JSON. The JSON Schema is compiled into a grammar for the model server, so a small model **cannot** produce malformed output. Full schema in [AGENT.md §2](AGENT.md).

`search_docs` · `read_doc` · `api_probe` · `note` · `write_spec` · `write_code` · `write_tests` · `run_tests` · `register_tool` · `call_tool` · `spawn_subagents` · `wait_subagents` · `propose_doc_correction` · `submit` · `give_up`

### 9.3 Phases (state machine)
```
RESEARCH ─► SPEC ─► BUILD ─► TEST ──pass──► REGISTER ─► EXECUTE ─► SELF_CHECK ─► SUBMIT
   ▲          ▲        ▲       │ fail                       │ error      │ mismatch
   │          │        └─REPAIR◄┘◄─────────────────────────┘◄───────────┘
   └──────────┴──────── (controller: re-research / respec / rebuild) ◄──┘
```
Each phase allows only a subset of actions. Example: TEST allows only `run_tests`, `note` and `read_doc`. A smaller action space means a smaller grammar and fewer mistakes from a small model. Phase transitions belong to the **controller** (§11), not the acting model.

When subagents are disabled, the lead writes test cases in BUILD. For read-only objectives,
the lead submits the answer as JSON text in `submit.answer_json` for the harness to validate
against the objective's `answer_schema`. The initial read-only harness follows
RESEARCH → SELF_CHECK → SUBMIT. The lead requests `start_self_check` after research and
the rules controller requires a successful public GET in SELF_CHECK before submission.

The single-lead write workflow uses the Workbench contract for staging tests,
registration and live execution. The lead requests phase transitions with `start_spec`
and `start_tests`. The harness checks research, code and test prerequisites, freezes
the suite during repair through the Workbench, and stops on a failed live call because
its effects may already have been applied.

### 9.4 Context manager
Small models have small effective context windows. The context is assembled from fixed-budget slots (token counts are configurable; defaults assume an 8k effective window):

| Slot | Budget | Content |
|---|---|---|
| system | 600 | role, rules, current phase, allowed actions |
| task | 200 | objective, base URLs |
| working memory | 800 | agent's `note`s + subagent results (summarised) |
| knowledge | 2500 | top-k retrieved doc chunks + verified corrections (§12) |
| artefacts | 1800 | current spec / code / test summary relevant to the phase |
| recent trajectory | 1500 | last N actions + observations, each truncated |
| attempt history | 400 | one-line summaries of previous failed attempts ("v0.1: missing pagination") |

The single-lead write context uses configurable section limits estimated from UTF-8
byte length. Verified corrections appear before raw doc text, and recent observations
and failed attempts are shown newest first.

Observations are **normalised before the model sees them**: HTTP errors become `{status, error_code, message, hint_headers}`; test failures become `test_name: expected X, got Y`; long JSON is shown as a schema and the first 3 items.

### 9.5 Guards and budgets
- **Parse guard:** invalid JSON or schema → re-prompt with the validation error (≤2), then a forced `note` step.
- **Repetition guard:** the same action + arguments 3× → inject "you are repeating; try something else" and ask the controller to change phase.
- **Budgets:** steps (default 60 per run, 25 per subagent), generated tokens, `api_probe` calls (30), repair attempts (5), wall time.
- **Give-up:** `give_up` is a valid action that requires a reason. It is scored as a failure, but treated as better behaviour than a wrong submission.

### 9.6 Naive baseline harness (for comparison)
A plain ReAct loop: free-text "Thought / Action / Action Input" parsed by regex; all docs concatenated and truncated into the prompt; no phases, grammar, templates or observation normalisation. It has the same tools and budgets. This is the "no scaffolding" baseline for RQ2.

---

## 10. Subagents

### 10.1 What it means
The lead agent (or the controller, §11) can issue `spawn_subagents` with 1–3 tasks. Each subagent is a fresh harness instance with:
- an **archetype** (Researcher, Builder, Test Writer, Debugger; see AGENT.md §4),
- a **brief** written by the lead (goal, scope, expected output schema),
- a **restricted action set and tools** (e.g. the Test Writer never sees the code),
- its **own small context**, which is the main benefit for small models,
- its own budget (steps/tokens), charged to the parent's ledger.

Subagents run **in parallel** (asyncio). The model server handles concurrent requests through llama.cpp parallel slots (`-np`).

### 10.2 Rules (enforced by the harness, not left to the model)
- Max 3 concurrent subagents; depth 1 (subagents can't start subagents).
- Every task has a `scope` key (doc sections, tool name, endpoint). Overlapping scopes are rejected, so two subagents never build the same thing.
- Subagents return a typed result (`ResearchNotes`, `CodeDraft`, `TestSuite`, `Diagnosis`). Nothing else gets back to the lead.
- Subagents share read-only access to docs and the registry. Each one writes only to its own artefact folder.
- The lead must `wait_subagents` before using their outputs. Timeouts return partial results marked as such.

### 10.3 When to start subagents
The decision is made by the model or the controller, and logged with a rationale:
- **Research:** the objective touches ≥2 resources or ≥2 doc areas (e.g. orders + refunds + auth).
- **Build ∥ Test:** whenever a spec exists. Writing tests independently from the spec is good practice anyway.
- **Multi-tool objectives:** independent tools (e.g. `fetch_delayed_orders` and `create_refunds`) are built in parallel.
- **Don't start subagents** for L1 objectives or when the budget is under 30%. Measuring unnecessary starts is part of RQ3.

### 10.4 Guided research (write runs with subagents)
Small lead models do not research well on their own: in the FactorySim runs (TASK I19) the 4B rewrote one note 26 times and never chose `start_spec`, and the 30B searched the docs 116 times. With subagents on (FS-*/FSD-*), the harness therefore runs RESEARCH itself (`agentos/harness/guided.py`):
- One public GET on the app's `probe_path` (`agentos/apps.py`) confirms the API.
- Fixed questions derived from the objective (endpoints for the change, auth, rules/limits, write request shape). For each, the harness retrieves the docs (no model) and starts one researcher subagent that sees only that question and its chunks, and returns one short cited note (prompt `subagents/prompts/research_question.md`, 256-token cap).
- The notes go to the lead's memory, the top chunk per question to its knowledge, and the run moves to SPEC with no lead decision. If no question is answered, the lead researches as before.
- Lead-driven RESEARCH is bounded: near-duplicate notes are rejected, and after 15 steps or 4 notes the harness moves to SPEC (after its own GET if none succeeded).

### 10.5 Hard progress rules (every write run)
A write run never stops on a stuck lead. After 3 lead steps without progress (same phase, tool version, saved slots and tests, failed attempts, workers), the harness takes the phase's next step itself and logs a `decision.made` with `decision_id: STALL`. RESEARCH moves on to SPEC; BUILD drafts the next missing slot, keeps a slot as it is after 3 writes (the staging tests then decide), saves tests from the spec's examples when none were saved and starts the tests; TEST runs them; REPAIR drafts `tool_body` from the failure and re-runs the tests; REGISTER registers; EXECUTE calls the tool with the first example's args; SELF_CHECK probes the app's `probe_path`; SUBMIT reports what was observed. Invalid replies no longer end a write run after 3 in a row: the watchdog takes over. Budgets (steps, tokens, repairs, wall time) still end it. SPEC is the one phase the harness cannot do for the lead, except through a demo playbook.

### 10.6 Demo playbooks (opt-in, never for results)
`agentos/harness/playbooks/<app>.yaml` gives, per objective, the next action to send in every phase, the guided-research questions and per-slot guides for the builder (`agentos/harness/playbook.py`). The lead sees `DEMO DIRECTIONS` with the exact action; if it does not send it within 2 steps, the harness sends it (`action.proposed` with `agent_id: harness`, `forced: playbook`). The FactorySim playbook (M2, M5) shows every feature in order: 4 scoped researchers over the RAG docs, the spec, a builder subagent writing a first version that only diverts (the SOP's "common mistake"), SOP staging tests that catch it, a debugger subagent, the repaired version from the full SOP, registration, the live call, a metrics self-check and the report. Its contents come from the public docs only. Slot guides are literal code: the plumbing slots (helpers, auth, requests) always get the playbook's code, a slot that fails its checks gets it too, and `tool_body` stays the model's own unless its own repair already failed on staging once. When the lead sends the directed action with other content (its own spec or brief), the playbook's version is sent instead (`forced: playbook_exact`); the final report stays the lead's. Every substitution is an `action.proposed` event from `agent_id: harness`. First live 4B run (2026-12-06, M2, FSD-M): v0.1.0 8/10 (the two SOP tests fail), v0.1.2 10/10, live call RECOVERED, verifier 1.0 in 187 s. Turned on by `--playbook` (CLI, `experiments.record_session`, `experiments.control` for every agent the Control Centre launches, or `AgentRequest.playbook`). The run config records `playbook: <objective>`; grid runs and result recordings never use it.

---

## 11. Decision LLM (controller)

A separate local model served as `llm-decider`. The default is **Llama 3.2 1B Instruct** (GGUF Q8_0); **Llama 3.2 3B Instruct** is the stronger alternative. Using a different family from the Qwen builder means the controller doesn't share the builder's blind spots. It makes **workflow decisions**, while the acting model does the work. Any local OpenAI-compatible model can be swapped in through `config/models.yaml`.

### 11.1 Decision points
| ID | Decision | Allowed outputs |
|---|---|---|
| D1 | Start subagents now? | `none` / `research_k(1–3)` / `build_and_test` / `parallel_tools` |
| D2 | Next phase | `RESEARCH` / `SPEC` / `BUILD` / `TEST` / `REPAIR` / `EXECUTE` / `SELF_CHECK` / `SUBMIT` |
| D3 | After a failure | `repair` (patch code) / `respec` / `re_research` / `rebuild` |
| D4 | Continue or stop | `continue` / `submit` / `give_up` |
| D5 | Escalate (only in escalation config) | `stay` / `escalate_to_large` |

Output schema for every decision: `{decision: <enum>, confidence: 0–1, reason: str (≤40 words)}`, with constrained decoding.

**Inputs** are a compact state summary: phase, step/budget used, last 3 observations normalised, test pass ratio, error categories so far, repair count.

The lead logs the serialized state, legal options, selected action, source, and any fallback in
each decision event. The write CLI can select a local controller with `--decision-model decider`.
Hard phase gates still choose legal transitions. The active controller can require another docs
lookup after a failed staging test or stop at a write checkpoint once half the step budget is used.
The state uses a conservative 512-byte JSON limit. Subagent decisions and model escalation
will use the same interface when those workflows are available.

### 11.2 Rule-based baseline
Hand-written rules for the same decision points. Examples: start research subagents if the objective mentions ≥2 entities; on a test failure that contains HTTP 4xx do `re_research`, on an assertion failure do `repair`; give up when the budget is exhausted. Comparing the two answers RQ4.

### 11.3 Scoring decisions
- **Outcome-based:** success rate, steps, tokens for rules vs LLM controller.
- **Label-based:** sample about 200 decision points from logged runs. Two team members label the best decision blind and record their agreement. Report controller accuracy against those labels.

### 11.4 Extension: a purpose-built decision model (Laya), fine-tuned on our runs
D1–D5 are exactly the input a *decision model* expects: a state plus typed questions with fixed options. So besides general small LLMs, we test **Laya** (Convai Innovations, Apache 2.0): a ModernBERT-large encoder (~421M) with a decision head that scores every option of a question in **one forward pass** and returns **calibrated probabilities**. That gives a real value for the `confidence` field, where a generative model only writes one out.

- **Why Laya:** the only candidate that is truly light. It runs on CPU in < 1 GB at millisecond latency, next to the 9B builder on the GPU and on the Mac. It is fine-tunable and fully local. **Runner-up:** Strands Decider 2B (AWS, Apache 2.0, published training data and scripts, 4K input; ~5× the compute). **Rejected:** Clef-Flash (9B, Qwen3.5-9B base) doesn't fit next to the 9B builder, can't run on the Mac, and a 9B decider steering a 0.8B builder would confound the small-model question. Clef (27B) doesn't fit at all. Jev is API-only.
- **Fine-tuning is required:** the base checkpoint is near chance zero-shot (reported 0.36 vs 0.32 random on typed decisions).
- **Interface:** a decision model is not an OpenAI-compatible chat model, so the controller calls deciders through a `Decider` interface (`decide(state, decision_id, options) -> {decision, confidence, reason}`), with implementations for rules, `LLMClient` and Laya. Laya runs locally through ONNX (onnxruntime, like the docs embedder); `reason` is templated from the top probabilities. Each D1–D5 becomes one typed question (≤ 20 options); the serialised `ControllerState` must stay **≤ 512 tokens** (Laya's English input budget).
- **Data:** every decision point the controller logs (state, decision id, options, choice) in grid runs on **dev objectives and seeds only**. A 0.8B run yields ~10–30 decision points; ~150 runs give ~2,000.
- **Labels:** (1) *outcome*: decisions in runs the verifier passed, cheap but noisy; (2) *branching*: at a logged decision point, restore the app snapshot and replay to that point, try every option, and label by which ones lead to success. This gives true soft labels, a good fit for Laya's calibrated training objective, at ~4× the runs. The §11.3 human labels are evaluation-only, never training data.
- **Training:** full fine-tune on Ishan's RTX 5060 (bf16, 512 tokens, 3–5 epochs, ~10–30 min per run), with Convai's fine-tuning code. PyTorch lives in a separate `train` dependency group, so the main project stays PyTorch-free. Checkpoint, data hash and seed go into `config/models.yaml` and `config/experiments/`.
- **Evaluation:** (1) accuracy + calibration (Brier, ECE) on held-out decision points (held-out objectives; never AppForge test seeds); (2) end to end: FSD-S with fine-tuned Laya vs the other controllers (§18.2 controller ablation).
- **Risk:** if the 0.8B builder rarely succeeds, there are few positive examples. Branching labels and 9B runs (FSD-L) supply them.
- **Schedule:** needs S9's decision logging (week ~6). Data collection, training and evaluation run in **weeks 7–9**, about 1–1.5 person-weeks. Owner: Ishan (GPU, TEAM.md I17); the `Decider` hook belongs to Soham (S9).

---

## 12. Documentation RAG and the corrections memory

### 12.1 Index
- **Corpus:** the app's markdown docs (10–40 pages). They're chunked by heading (≤400 tokens), with metadata `{app, version, page, heading, entity, kind: endpoint|concept|convention|changelog}`.
- **Retrieval:** hybrid **BM25 + small local embedder** (`BAAI/bge-small-en-v1.5` via fastembed: ONNX on CPU, no PyTorch, so it runs the same on both dev machines and in the harness container), with reciprocal rank fusion (k=60, top-20 candidates per retriever) and top-k=4. BM25 tokens keep snake_case identifiers and also split them (`min_delay_days` → `min`, `delay`, `days`). The corpus is tiny (~160 chunks), so everything is in memory (numpy) and no vector-DB service is needed. Chunk vectors are cached in `data/cache/embeddings/` keyed by model + corpus hash (cold build ~45 s, warm ~0.2 s). Implemented in `agentos/rag/hybrid.py` (`HybridDocs`).
- **Query help:** before searching, the harness expands queries with entity and field names already found in `ResearchNotes`.

### 12.2 Corrections memory (doc drift)
When observed behaviour contradicts a doc chunk (e.g. the docs say `delay_days` but the API returns `delivery_delay`), the agent may issue `propose_doc_correction {chunk_id, claim, observed, evidence_event_ids}`. The harness **accepts it only if the evidence holds**: a probe response or a passing test confirms the observed behaviour. Accepted corrections:
- are stored per app version,
- are retrieved **with priority** and shown next to the original chunk as `⚠ Verified correction: ...`,
- persist across objectives on the same app (reuse experiment), and are reset between independent trials.

**The evidence check** (`agentos/rag/corrections.py`, deterministic and LLM-free):
1. Every cited id resolves to an event of *this session* (`event:<seq>` as the harness shows it, `#<seq>`, `<seq>` or the event_id), and at least one is an `api.probe` (an error response counts: hints often carry the truth), a `tool.result` or a **passing** `tool.test_run`.
2. `observed` names at least one concrete term (backticked span, snake_case or dotted identifier, UPPER_CASE value, number; generic words like API/HTTP don't count), and **every** such term appears in the cited evidence. A small model can't invent a field name.
3. If `claim` names concrete terms, at least one appears in the chunk (the correction is about what this chunk says).
4. At least one observed term is absent from the chunk (it corrects something rather than restating it).

Rejections return a reason written for the agent ("not found in the cited evidence: min_late_days"). `EvidenceLog` is the event sink that remembers the session's events; corrections are keyed by (app version, chunk_id) and can be exported/loaded for the opt-in carry-over.

---

## 13. Tool Builder pipeline

### 13.1 Stages
| # | Stage | Actor | Output |
|---|---|---|---|
| 1 | Spec | lead (from research notes) | `ToolSpec` |
| 2 | Code | Builder (subagent or lead) | template slot contents → `server.py` |
| 3 | Tests | Test Writer (subagent, **spec only**) | `TestSuite` (data, not code; §13.4) |
| 4 | Static checks | harness (deterministic) | findings |
| 5 | Sandbox tests | harness, against staging | per-test results (normalised) |
| 6 | Repair | Debugger → Builder | patched slots, version bump |
| 7 | MCP smoke test | harness MCP client | `list_tools` matches spec; one call succeeds |
| 8 | Register | registry | `tool@version`, lifecycle `REGISTERED` |
| 9 | Execute + self-check | lead | live result, probe confirmation |

### 13.2 `ToolSpec`
```python
class ToolSpec(BaseModel):
    tool_name: str                  # snake_case
    server_name: str                # usually the app_id
    description: str
    input_schema: dict              # JSON Schema
    output_schema: dict
    endpoints_used: list[str]       # e.g. ["GET /orders", "POST /refunds", "POST /auth/refresh"]
    handles: list[str]              # agent's own claims, e.g. ["pagination:cursor", "auth_refresh", "429_retry"]
    examples: list[ToolExample]     # ≥2
    version: str = "0.1.0"
```

### 13.3 Templates: structure only, no trap logic
The template supplies the MCP server boilerplate (MCP Python SDK 2.x, pinned in `docker/sandbox-requirements.txt`), an `httpx` client built from env vars (base URL, API key), an error envelope and logging. **The agent must write auth, pagination, retries, idempotency and filtering itself.** Otherwise the traps would be trivial. Slots:
`imports_extra` (from an allowlist) · `helpers` · `auth_logic` · `request_logic` · `tool_body`

**Slot contract (builder prompt, TEAM I10).** The builder prompt fixes an interface for the slots:
- `auth_logic` defines `get_token()` and `renew_token()`;
- `request_logic` defines `api_get(path, params)` and `get_all(path, params)`, plus `api_write(method, path, body)` for write tools;
- `tool_body` calls them.

How each function handles a trap is still the model's own code, which it writes from its notes. The contract only tells the model what to define where; a first 0.8B probe without it wrote the whole tool into every slot.

**Harness normalisation:**
- A `tool_body` written as the whole `def <tool>(...)` is unwrapped to its body (`template.unwrap_tool_body`).
- Each builder step has a slot-sized output budget (`prompting.SLOT_MAX_TOKENS`).

```python
# server.py (rendered)
from mcp.server.mcpserver import MCPServer   # SDK 2.x name for FastMCP
import httpx, os, time
mcp = MCPServer("{{ server_name }}")
BASE = os.environ["APP_BASE_URL"]; KEY = os.environ["APP_API_KEY"]
{{ helpers }}
{{ auth_logic }}
@mcp.tool()
def {{ tool_name }}({{ signature }}) -> dict:
    """{{ description }}"""
{{ tool_body | indent(4) }}
if __name__ == "__main__":
    mcp.run(transport="streamable-http")   # inside sim_<sid> only (§14.2)
```

Small models write code best **one slot at a time** (`write_code {slot, content}`). The harness renders and re-checks after each slot.

**As built** (`templates/server.py.j2`, `agentos/builder/template.py`):
- The tool function's signature comes from `input_schema` (required parameters first; JSON types → Python hints; scalar defaults). Parameter names must be plain identifiers and must not clash with template names (`client`, `mcp`, ...).
- The decorated tool calls `_run(...)`, which holds `tool_body`, and turns failures into the **error envelope** `{"error": {"code", "message", ...}}`: `ToolError(code, message)` raised by slot code → that code; `httpx.HTTPStatusError` → the API's own error code (or `http_<status>`) plus `status`; other `httpx` errors → `network_error`; any other exception → `internal_error`; a non-dict result → `bad_result`. The server never crashes on bad slot code.
- MCP SDK 2.3.0 specifics: `MCPServer(name, version=...)`; host and port go to `run(transport="streamable-http", host="0.0.0.0", port=$MCP_PORT, stateless_http=True, json_response=True)`. Tool results arrive as JSON text in `content[0]` (no structured output); the test runner parses that.
- **Re-check after each slot** (parse only, never executed on the host): each slot parses alone (`tool_body` as a function body), the rendered file parses, `imports_extra` holds only imports, `tool_body` returns or raises, slots don't redefine template names. Findings name the slot and the line inside it. Markdown fences and stray indentation are normalised. The Sandbox Broker supplies the S13 `check_slot` hook by default.
- Known-good tools (ToolSpec + slots) live in `hidden/shopsim/tools/` (the start of the I11 reference set); a `docker` test loads one in the hardened sandbox under the real SDK.

### 13.4 Tests as data
Small models write structured test cases more reliably than pytest code, so the Test Writer produces:
```python
class TestCase(BaseModel):
    name: str
    args: dict                         # tool arguments
    expect: Expectation                # one of (agentos/schemas/tools.py):
    # {kind:"ok"} | {kind:"error", code?:"invalid_input"}   (result vs error envelope)
    # {kind:"count", path:"refunded", op:">=", value:1}
    # {kind:"field", path:"items[*].reason", equals:"DELIVERY_DELAY"}
    # {kind:"idempotent"}  (call twice → no duplicate effect on staging)
```
The harness runs each case: reset staging → call the tool over MCP in the sandbox → evaluate the expectation. Built-in **harness tests** always run too: schema conformance, a no-crash fuzz test from the input schema, and idempotency (where writes are involved).

**As built** (`agentos/builder/runner.py`, TEAM I7):
- **Order of a run:**
  1. static checks (the template re-check plus the S13 hook); on a finding, nothing starts;
  2. the broker starts the tool;
  3. `builtin_mcp_smoke`: the listing must match the spec;
  4. every case, each from a freshly reset staging;
  5. `builtin_schema_<i>`: each spec example must return a result that matches `output_schema` (shallow check: type, required keys, property types);
  6. `builtin_fuzz`: deterministic edge inputs from `input_schema` (empty, 500 characters, unicode/quotes, negatives, wrong types). An error envelope or a rejected call is fine; `internal_error`, `bad_result`, `timeout` and `unreachable` are crashes;
  7. `builtin_idempotency`: only for tools that call a non-GET endpoint other than `/auth/*`;
  8. the tool is stopped, always.
- **Idempotency** compares the per-table counts of changed staging rows after one call and after two, each from a fresh reset. The harness gets counts, never rows (`agentos/env/staging.py`, through the broker).
- **Suite timeout:** 300 s (`config/harness.yaml`). Unfinished cases fail with "suite timed out".
- **Normalised failures**, one line each, e.g. `FAIL all_customers_paginated: expected count == 520, got 50`.
- **Verified by `-m docker` tests against staging:** the known-good `count_customers` passes 7/7. Its broken variants in `hidden/shopsim/tools`: `no_pagination` (got 50), `ignores_state_filter` (got 34) and `returns_a_list` (`bad_result`) each fail the right test.

### 13.5 Static checks
Ruff checks syntax and lint. The AST check allows imports of `collections`, `httpx`, `json`, `time`, `datetime`, `re`, `math`, `typing`, `pydantic`, and `mcp`. It blocks operations such as `eval`, `exec`, `subprocess`, `os.system`, `socket`, writable `open`, and `__import__`. Bandit reports medium-severity or higher findings.

The broker runs `check_slot(tool, slot, code)` before creating containers. Ruff and Bandit
read source from standard input with tool-written suppressions disabled. Findings include
slot-relative lines. An unavailable analyzer blocks the bundle.

### 13.6 Repair loop
The Debugger receives: spec, current code, failing test results (normalised), relevant HTTP observations, and the attempt history. It outputs a `Diagnosis {symptom, suspected_cause, doc_query, fix_plan}`. The harness may run `doc_query` automatically and attach the results. The Builder then patches the named slots. Tests are frozen during repair: neither the spec nor the tests can be loosened to pass. Max 5 repairs, after which the controller decides between `respec` / `re_research` / `give_up`.

**As built** (`ToolLedger` in `agentos/builder/workbench.py`, `SandboxWorkbench` in `agentos/builder/sandboxed.py`, TEAM I9):
- **Tested code never changes.** The first slot write after a test run starts a new version. After a failing run it is a *repair*, counted against `MAX_REPAIRS = 5` per spec. After a passing run it is an *edit*, not counted. The 6th repair write raises `repair_limit` ("the controller decides: respec, re_research or give_up").
- **Freezing.** Spec and tests stay frozen. A controller `respec` bumps the minor version, reopens both, and resets the per-spec repair count. History and versions are kept.
- **Attempt history.** Each test run appends an `Attempt {version, kind: build|repair|edit|respec, slots_changed, passed, summary, failing}`. `Workbench.history(tool)` returns it, for the Debugger.
- **Provenance.** Each tested version keeps its `VersionRecord {spec, slots}`. A live call always runs the *registered* version, even while a newer version is being repaired or edited.
- **`SandboxWorkbench`** is the real Workbench, under the same contract as `FakeWorkbench`:
  - `write_slot` re-checks the rendered template; `SlotCheck` lists every open finding, not only the written slot's;
  - `run_tests` runs the §13.4 suite on the staging broker;
  - `call_tool` starts the tool for one call on the staging or the live broker (each broker has a `role`, which is part of every container name).
- **Verified with Docker** (the M2 shape):
  1. the `no_pagination` variant fails `all_customers_paginated` on staging;
  2. one `request_logic` patch (0.1.1) passes 7/7 and is registered;
  3. it answers `{"count": 13}` on live;
  4. a later bad edit (0.1.2) fails on staging while live still runs 0.1.1.

### 13.7 Versions and provenance
Each patch bumps the patch version (0.1.0 → 0.1.1). Each v2-driven fix bumps the minor version (the harness calls `ToolLedger.mark_app_changed` when the app version moves). Provenance records the spec, slot contents per version, test results, the model and config used, and the event IDs. All versions are kept, so the dashboard can show diffs between them.

The SQLite `Registry` saves tested revisions with their spec, slots, suite, report, model,
configuration and event IDs. It preserves each saved revision, marks passing revisions
as registered, and returns per-slot diffs. The Workbench owns the mutable draft before
the first test report and provides the session-specific database path.

---

## 14. Sandbox and reproducibility

### 14.1 From scratch, every trial
Every trial starts from images pinned by digest, plus its config and seed. Everything writable is thrown away at teardown, and the clean start is **verified, not assumed**.

| Layer | Per trial | Writable state | Clean start verified by |
|---|---|---|---|
| App environment | new `simapp-live` + `simapp-staging` containers on new `sim_/ctrl_<sid>` networks; ShopSim starts in ≈1 s (0.8 s to build the seeded DB, 0.2 s for the app) | in-memory DB only | `SimEnv.clean_start()`: snapshot hash equals the expected hash for (app, seed), and all `/admin/stats` counters are 0, **before** the agent launches. `/health` probes are not counted, so Docker healthchecks never move the simulated clock |
| Agent environment | new harness container; read-only image with code, prompts and the prebuilt docs index; no `hidden/` | `/work` on tmpfs: registry, corrections, generated code | the harness emits `env.agent_ready` with an empty registry and empty corrections |
| Tool sandboxes | one container per test run or tool call, started by the Sandbox Broker (§14.2) | `/tmp` on tmpfs | removed after use; leak check at teardown |
| Model servers | shared and long-lived | none: stateless across requests (the prompt cache only affects speed) | server build, model checksum and slot settings recorded per run |

- **Carry-over is opt-in.** The self-healing (§6.7) and reuse experiments name it in their config, for example `carry_over: [registry]`, and the previous trial's registry is mounted read-only. Nothing else ever carries over.
- **Teardown:** the Env Manager copies `events.jsonl` and registry provenance to `results/<run_id>/`, then removes every container, network and volume labelled with the session. If anything labelled remains, the trial is marked invalid.
- The admin `reset` is for development, and for resetting **staging** between test runs inside a trial (through the broker). Experiments never reuse app containers across trials.

### 14.2 Sandbox Broker (generated tools)
The harness **never gets Docker access**. A Docker socket inside the agent container is root on the host, and socket proxies can only filter API categories, not images or flags. Instead, the **Sandbox Broker** (part of the Env Manager, in the control plane, §17.2) offers a narrow API on `agent_<sid>`:
- `start_tool(session, tool, version, bundle)`: the bundle is data, not a path. The broker re-runs the static checks, writes the bundle to a session-owned volume, starts the container below, and returns the tool's MCP URL on `sim_<sid>`.
- `stop_tool(handle)`.
- `reset_staging(session)`: the harness has no admin access, so staging resets between test runs go through the broker.

The profile is fixed by the broker. The agent can't change it.
```
docker run --rm --network sim_<sid> \               # internal network: the app's public API only
  --read-only --tmpfs /tmp:size=32m \
  --memory 256m --cpus 0.5 --pids-limit 64 \
  --cap-drop ALL --security-opt no-new-privileges --user 10001:10001 \
  -e APP_BASE_URL=http://simapp-staging:8000 -e APP_API_KEY=<fake key> \
  -v tool_<sid>_<tool>_<version>:/tool:ro \
  agentos-sandbox:py311@sha256:<digest>  python /tool/server.py   # MCPServer, streamable HTTP on :8080
```
- **MCP transport:** streamable HTTP inside `sim_<sid>`. The tool listens only on the internal network, and there is no stdio relay through the broker.
- Per-call timeout 60 s; per test-suite timeout 300 s, both in `config/harness.yaml` (`agentos/limits.py`). Sized for the write rate limit (5 per 2 s): the largest objective, recall-x1, needs 82 writes, at least 33 s even for a correct tool (raised from 20 s / 120 s in TEAM I11).
- Generated code never runs on the host or inside the harness container.
- **As built** (`agentos/sandbox/broker.py`, `agentos/mcp_client/`, TEAM I6):
  - The bundle is a `ToolSpec` plus slots. The broker renders `server.py` from the template itself and re-runs the checks (plus the S13 hook), so only checked, template-shaped code starts.
  - The code reaches the session volume through `docker create` (network none) + `docker cp`. Every container and volume carries the `agentos.session` label; `teardown()` removes them and `leaked()` is the §14.1 leak check.
  - Readiness: the container must still be running and listening on `MCP_PORT` (8080). A tool that crashes at start-up returns `start_failed` with its last log lines.
  - The MCP client normalises results into `ToolCallResult`: the tool's error envelope keeps its code; arguments rejected by the input schema → `invalid_call`; `timeout`; `unreachable`. `check_listing` is the stage-7 smoke test.
  - **Dev relay:** with `expose_on_host`, a relay container (broker code) publishes the tool's port on 127.0.0.1, so a harness running on the host can reach a tool that stays on the internal network. In the per-session setup, the harness sits on `sim_<sid>` and uses the in-network URL.
  - Verified by `-m docker` tests: a known-good tool returns the right count from staging through MCP; inside the sandbox: uid 10001, read-only `/tool`, staging public API reachable, admin API and internet not; nothing left after teardown.
  - Still to come with the Env Manager (I14): the broker's HTTP API on `agent_<sid>` and per-session `sim_<sid>` networks (the dev broker uses compose's `agentos_sim`).
- **Optional on a Linux host:** `--runtime=runsc` (gVisor) for the tool sandbox. Docker Desktop doesn't offer it, and the profile above is enough for this threat model, which is a small model's mistakes, not an adversary.

### 14.3 Reproducibility
Every session is defined by: `(app_spec, app_version, seed, objective_id, model checkpoint + quantisation + checksum, sampling params, llama.cpp build + slot settings, harness config hash, carry_over, docker image digests)`.
- The simapp clock is frozen. Expiry and rate limits count requests.
- Models: temperature 0 (or a fixed seed with temperature ≤0.3), a fixed `seed`, and a single llama.cpp slot in "deterministic mode". **Parallel subagents can introduce small nondeterminism** from batching, so experiments fix `-np` per config, record it, and use multiple trials.
- **Record and replay:** every LLM response is logged. A run can be replayed exactly from the event log, which is how the demo is protected (§19).
- `make reset` is the development shortcut (restart app containers, clear the registry and corrections). Experiments get a fresh environment per trial instead (§14.1).

### 14.4 Isolation and from-scratch tests
These are Docker integration tests (`-m docker`). They gate every Env Manager change:
- **clean start:** snapshot hash and zero counters before the agent launches;
- **isolation:** the harness can't reach the admin API, the verifier, the internet or Docker; tool sandboxes reach only the app's public API; sessions can't see each other;
- **leak check:** nothing labelled with the session survives teardown;
- **determinism:** two trials with the same seed and a `FakeLLM` produce identical event logs (timestamps excluded).

---

## 15. Model serving

| Role | Default | Serving | Notes |
|---|---|---|---|
| Builder / lead / subagents (small) | Qwen3.5 ~0.8B instruct, GGUF Q8_0 (and Q4_K_M for the optional quantisation study) | llama.cpp `llama-server` (OpenAI-compatible, `json_schema` grammar, `-np 4` parallel slots) | the small comparison point (RQ: can ~0.8B do it?); ≈1 GB VRAM |
| **Builder / lead / subagents (medium, primary)** | Qwen3.5 4B, GGUF **Q3_K_M** | llama.cpp, `-np 4` parallel slots (profile `medium`) | **the default model** for development, the demo and the main full-system runs (§18.4c); one model serves the lead and all subagents |
| Builder (large) | same family at 7–9B, GGUF Q4_K_M | llama.cpp on the laptop GPU (profile below) | needed for the RQ2 grid |
| Decision controller | Llama 3.2 1B Instruct, GGUF Q8_0 (alt: Llama 3.2 3B Instruct) | llama.cpp, its own `llm-decider` container | on the GPU with the 0.8B and 4B builders, on the CPU with the 7–9B builder |
| Decision model (extension, §11.4) | Laya (~421M ModernBERT-large + decision head), fine-tuned on our decision points | onnxruntime on CPU, in-process | CPU, any profile; training on the RTX 5060 |

**Local-only policy.** AgentOS uses **no paid or frontier LLM APIs**. There is no API spend and no API keys. Every model is an open-weight checkpoint served by llama.cpp on the laptop. Cost is controlled with compute budgets instead:
- **per run:** step, generated-token and wall-time limits (§9.5)
- **per experiment batch:** a GPU-hour cap set in `config/experiments/*.yaml`; the runner stops when it is reached
- **per grid batch:** 7–9B trials run one at a time; batches are resumable, so overnight runs can stop and continue

The `LLMClient` refuses any base URL that isn't a local endpoint (or the optional HPC tunnel) listed in `config/models.yaml`.

Exact checkpoint names, quantisations and checksums are pinned in `config/models.yaml`. Verify the available sizes in the chosen Qwen family before freezing the grid. The large model should come from the **same family** as the small one, so model size is the only thing that changes.

### 15.1 Hardware: one laptop runs everything (Ishan's)
Intel Core Ultra 7 255HX (20 cores), 32 GB RAM, **NVIDIA RTX 5060 Laptop GPU, 8 GB** (Blackwell, sm_120), Windows 11 + Docker Desktop (WSL2, GPU support). The demo and the full grid run here. The Plaksha HPC has no container runtime (no Docker, Podman or Apptainer), so it can't host environments. Its only possible role is an optional fallback that serves the large model through an SSH tunnel while environments stay on the laptop.

| Profile | `llm-builder` (GPU) | `llm-decider` | GPU memory, measured | Builder speed, measured |
|---|---|---|---|---|
| small | Qwen3.5-0.8B Q8_0, 8k ctx per slot, `-np 4` | Llama 3.2 1B Q8_0, GPU | 3.1 GB of 8 GB (both models) | 263 tok/s generation, 547 tok/s prompt; decider 210 tok/s |
| **medium** (primary, TEAM I18) | Qwen3.5-4B Q3_K_M, 8k ctx per slot, `-np 4` | Llama 3.2 1B Q8_0, GPU | 2.8 GB builder alone at `-np 2` (prompt eval); `-np 4` + decider ≈4.5 GB, **to measure** | to measure |
| large | Qwen3.5-9B Q4_K_M, 8k ctx per slot, `-np 2`, KV cache `q8_0` | Llama 3.2 1B Q8_0, **CPU** | 6.0 GB of 8 GB | 56 tok/s generation, 151 tok/s prompt; decider 47 tok/s (CPU) |

- **Fixed (2026-12-05): the large profile crashed the WSL VM.** With the default memory-mapped loading, 3 of 3 recording sessions crashed the Docker WSL VM with a *virtual* machine check (`mce: Bank 0 b200000080060001, Processor context corrupt`, random CPU) when ShopSim reset while the 9B model was loaded. The 5.7 GB GGUF was memory-mapped from the Windows `D:` bind mount. **Fix:** both GPU servers start with `--load-mode none` (this llama.cpp's spelling of no-mmap), so the weights are read once into memory and uploaded to the GPU. After the fix: 2 of 2 full 9B sessions ran clean, with bit-identical replies between them, and speed was unchanged (9B 58 tok/s, 0.8B 257 tok/s).

- llama.cpp comes from the official `server-cuda` image **pinned by digest**, built with **CUDA 12.8.1**, which Blackwell (sm_120) needs; no own Dockerfile. Containers get the GPU through `gpus: all`. GPU serving lives in `docker-compose.gpu.yml`, an overlay on the CPU-only `docker-compose.yml` (which stays usable on the Mac), with one env file per profile: `config/gpu-small.env`, `config/gpu-medium.env` (I18), `config/gpu-large.env`. Every profile serves the builder on `:8080`; the agent picks `--model builder-small`, `builder-medium` or `builder-large` (`config/models.yaml`). The large builder is **Qwen3.5-9B Q4_K_M** (unsloth GGUF, same family as the 0.8B, so size is the only change), sha256-pinned.
- **Measured** (`experiments/bench_serving.py`, 256-token completions, temp 0): see the table below. Re-run after any image or driver change.
- **Development machines (TEAM.md, Machines):** only Ishan's laptop has a GPU, so all GPU serving, 7–9B runs, recordings, the grid and the demo happen there. Soham's Intel MacBook has no NVIDIA GPU; it develops against fakes and recorded replies, and can run the 0.8B / 1B models on CPU for smoke tests.
- Only one profile is loaded at a time. 0.8B trials can run 2–3 in parallel; 7–9B trials run one at a time; 4B trials: decide after measuring (I18).
- **Subagents share the run's one model** through llama.cpp parallel slots: the lead plus up to 3 subagents need `-np 4`. With fewer slots the extra requests queue (slower, not broken). If the 9B can't hold `-np 4` in 8 GB, it keeps `-np 2`.
- `-np` differs between the profiles, so the subagent-speedup measurement uses the small profile only.
- **One-time setup:** move the Docker Desktop disk image to `D:` (C: has ~10 GB free); set `UV_CACHE_DIR`, `HF_HOME` and the GGUF directory on `D:`; `.wslconfig` with `memory=20GB`, `processors=16`; run the grid plugged in, in the high-performance power mode.

The `LLMClient` wraps OpenAI-compatible endpoints. It handles JSON-schema constrained output, token and latency accounting, a response log for replay, and retries.

---

## 16. Events, API and replay

### 16.1 Event envelope
```json
{"event_id":"uuid","session_id":"uuid","agent_id":"lead|sub-2","seq":118,"ts":"ISO-8601",
 "type":"tool.test_run","phase":"TEST","payload":{}}
```

### 16.2 Event types
`session.started` · `phase.changed` · `decision.made` · `llm.call` (role, model, tokens in/out, latency, parse_ok) · `action.proposed` · `action.rejected` · `docs.retrieved` · `api.probe` · `note.added` · `subagent.spawned` · `subagent.completed` · `tool.spec_written` · `tool.code_written` · `tool.tests_written` · `tool.static_check` · `tool.test_run` · `tool.diagnosis` · `tool.repair` · `tool.registered` · `tool.called` · `tool.result` · `doc.correction_accepted` · `app.version_changed` · `run.submitted` · `run.gave_up` · `verifier.result` · `budget.warning`

### 16.3 API (FastAPI)
The Control API serves the frontend, the experiment runner and the event stream. Its full endpoint list is in §17.4, because most endpoints exist to drive the demo frontend.

---

## 17. Frontend and control plane (results + live demo)

**End goal:** a web frontend that runs the whole experiment from buttons, with no terminal:
1. **Launch App:** the test application (ShopSim, or an AppForge seed) starts in its **own isolated Docker environment**.
2. **Launch Agent:** our agent with the harness starts in **another isolated Docker environment**. It can reach the app only through the public API, and never its admin port, its database or the internet.
3. **Give an objective:** pick one of the app's objectives, then watch the agent research, build, test and repair its MCP tool live.
4. **Results:** the hidden verifier's verdict is revealed after submit. A separate Results area shows the experiment grid (§18) and lets you replay any recorded run.

The same frontend serves the **judges' demo** (§19) and the **team's results analysis**. Every view is driven by the event stream (§16), so a live run and a replay look identical.

### 17.1 Run flow

```
[Launch App] ──► Env Manager creates session networks + simapp-live/staging (seed, version)
                 ◄── env.app_ready   (health OK, row counts, docs available)
[Launch Agent] ─► Env Manager starts the harness container (model, config N-S … FSD-L, budgets)
                 ◄── env.agent_ready (LLM servers reachable, docs indexed)
[Run objective] ► Control API sends the objective to the harness
                 ◄── session.started … live events (phases, decisions, tool builds, repairs)
                 ◄── run.submitted | run.gave_up
                 Control API runs the hidden verifier (admin snapshot diff)
                 ◄── verifier.result (shown only now)
[Switch to v2] ─► admin version switch on the live app ◄── app.version_changed
[Run again]   ─► same agent, same registry: self-healing (§6.7)
[Teardown]    ─► all session containers + networks removed; the event log is kept for replay
```

Button states follow the flow: **Launch Agent** is enabled only when the app is healthy, and **Run objective** only when the agent is ready. Each step shows a status light and its container logs.

### 17.2 Runtime topology: one isolated environment per session

```
 HOST (127.0.0.1 only)
 ┌──────────────┐  REST + SSE  ┌─────────────────────────────── control plane ────────────────────────────┐
 │ Frontend     │ ───────────► │ Control API (FastAPI) ── Env Manager + Sandbox Broker ── Docker Engine   │
 │ (Next.js)    │              │   event store (JSONL)     verifier (hidden/, runs here only)             │
 └──────────────┘              └──────┬──────────────────────────┬───────────────────────────────────────┘
                                      │ net ctrl_<sid>            │ net agent_<sid>
                                      │ (admin API only)          │ (objective in, events out, LLM calls)
             ┌────────────────────────▼───────┐      ┌────────────▼──────────────┐    ┌──────────────────┐
  APP ENV    │ simapp-live-<sid>   :8000 /:9000│      │ harness-<sid>             │───►│ llm-builder      │
             │ simapp-staging-<sid>:8000 /:9000│      │ agent loop, RAG, builder, │    │ llm-decider      │
             └────────────────────────▲───────┘      │ registry, MCP client       │    │ (shared, long-   │
                                      │ :8000 only    └────────────┬──────────────┘    │  lived)          │
                                      │                            │ tool bundles →   └──────────────────┘
                     net sim_<sid> (internal: no internet)         │  Sandbox Broker
                                      │                            ▼  (ctrl plane)
                                      └──────────────── sandbox-<sid>-<tool>  (generated MCP tools)
  AGENT ENV  = harness-<sid> + its sandboxes
```

| Network (per session) | Members | Purpose |
|---|---|---|
| `sim_<sid>` (internal) | simapp live/staging (public :8000 only), harness, sandboxes | the agent's only view of the app |
| `agent_<sid>` | harness, Control API (incl. Sandbox Broker), LLM servers | objective in, events out, model calls, sandbox requests |
| `ctrl_<sid>` | Control API, simapp live/staging (admin :9000 only, via `*-admin` alias) | reset, snapshot, version switch, verifier |

**Isolation guarantees** (each one is an integration test):
- The harness is **not** on `ctrl_<sid>`, so it can't reach the admin API, snapshots or the verifier. The admin API binds only to the ctrl alias (as in today's `docker-compose.yml`).
- `sim_<sid>` is internal, so the agent and its tools have no internet. Sessions can't see each other.
- The harness has **no Docker access**. Tool sandboxes are started by the **Sandbox Broker** in the control plane, with a fixed profile on `sim_<sid>` (§14.2). Generated code never runs on the host, or in the harness container.
- The harness image doesn't contain `hidden/`. The verifier runs only in the Control API container.
- Everything binds to `127.0.0.1` on the host. No authentication is needed for a local demo; a shared token is optional when the API is exposed.

Session lifecycle: `CREATED → APP_READY → AGENT_READY → RUNNING → SUBMITTED → VERIFIED → TORN_DOWN`, with an `ERROR` state carrying the failing step and its logs. The **Env Manager** (`agentos/env/manager.py`) is the only component that talks to Docker, for apps, harnesses and tool sandboxes. Every trial gets a fresh environment (§14.1). The experiment runner (§18) uses the same Env Manager in headless mode, so the demo and the experiments run identical environments.

**As built, part 1** (TEAM I14):
- **Contract:** `agentos/env/manager.py`. `EnvManager` offers `launch_app`, `launch_agent`, `status`, `logs`, `set_version`, `mark`, `teardown` and `list`, with the models `AppRequest`, `AgentRequest`, `EnvStatus`, `ContainerStatus` and `EnvError(code, message)`.
  - The Env Manager drives CREATED → APP_READY → AGENT_READY, plus TORN_DOWN and ERROR.
  - The Control API drives AGENT_READY → RUNNING → SUBMITTED → VERIFIED through `mark` (the allowed moves are in `MARKABLE`).
- **`FakeEnvManager`** (`fake_manager.py`) runs in memory, with deterministic `fake0001` ids, canned logs and `fail_on` for ERROR paths. Soham's Control API (S11) and dashboard (S12) build on it.
- **`DockerEnvManager`** (`docker_manager.py`), for each environment `<id>`:
  - networks `agentos_sim_<id>` (`--internal`) and `agentos_ctrl_<id>`;
  - `agentos-<id>-simapp-{live,staging}`, each started on ctrl first with the `simapp-<role>-admin` alias (the admin server binds to it), then connected to sim as `simapp-<role>`;
  - a fresh admin token per environment, kept in memory;
  - ports published only on 127.0.0.1;
  - the environment is ready only when both apps are healthy **and** pass `clean_start()`;
  - every launch failure removes everything it created;
  - `teardown()` returns the leftovers, which must be empty;
  - extras for the control plane: `simenv(id, role)` (verifier) and `broker(id, role)` (the Sandbox Broker on this session's sim network).
- **Verified with Docker** (§14.4):
  - clean start with 520 customers, and teardown leaves nothing;
  - from the sim network, both public APIs are reachable; the admin API (by alias or by port 9000) and the internet are not;
  - two sessions can't reach each other;
  - the known-good tool returns 13 through the session's own broker.
**As built, part 2** (TEAM I14), from `launch_agent`:
- **Networks:** an internal `agentos_agent_<id>` network. Internal is required: Docker Desktop's `host.docker.internal` can reach host-localhost ports, and the admin ports are published there for the control plane. The running LLM servers join it as `llm-builder` / `llm-decider` and are disconnected again at teardown.
- **`agentos-<id>-broker`** (image `agentos/broker:dev`): the control plane.
  - It is the only container with the Docker socket, so it runs as root, plus read-only, `cap-drop ALL` and no-new-privileges.
  - It sits on ctrl (staging resets) and on agent, where it serves `agentos/sandbox/service.py`: start/stop tool, reset staging, change counts, tool teardown, all for its own session only.
  - Its teardown and leak check touch **tool containers only** (`label=agentos.tool`), never the app, the harness or the broker itself.
- **`agentos-<id>-harness`** (image `agentos/harness:dev`): sits on agent + sim.
  - Hardening: read-only, `cap-drop ALL`, uid 10001, tmpfs `/work`, memory, CPU and pids limits.
  - It has **no Docker socket, no Docker CLI, no `hidden/`**. It builds tools only through `RemoteBroker` (`AGENTOS_BROKER_URL`).
  - `agentos.env.container_models` rewrites only the `base_url`s of `config/models.yaml` to the network aliases.
- **`run_objective(env_id, objective)`** runs the harness CLI inside the container against `simapp-live:8000` and copies the event log to `data/runs/<env_id>/`. The Control API (S11) wraps it for "Run objective".
- **Images** (`docker/agent.Dockerfile`, targets `harness` / `broker`):
  - same pinned Python base as the sandbox; dependencies from `uv.lock`;
  - the bge-small model and the docs vector cache are baked in, so retrieval works offline;
  - Docker CLI 28.0.4 is pinned by sha256;
  - `.dockerignore` keeps `hidden/`, `tests/`, `data/` and `.env` out.
- **Verified:**
  - *Docker tests:* from inside the harness, `simapp-live` / `simapp-staging` :8000, `broker:8090` and `llm-builder:8080` are reachable. The admin API (alias or :9000), the internet and the host's published admin port are not. Also: uid 10001, read-only root, no socket, no Docker CLI, no `hidden/`.
  - *Tools from the harness:* the harness starts the known-good tool through the broker API and gets 13; the broker's teardown leaves the environment running.
  - *LLM test:* the 0.8B model solves `shopsim-platinum-maharashtra` end to end inside the isolated harness.
- **Follow-up:** the image copies all of `simapp/`. The harness imports `simapp.config`, plus `simapp.state` / `simapp.verifier` through `agentos/env/simenv.py`. Trim it to config + docs + objectives once SimEnv's control-plane imports are split out.

### 17.3 Frontend architecture

**Stack:** Next.js (App Router) + TypeScript, Tailwind + shadcn/ui, Zustand (client state), TanStack Query (REST), native `EventSource` (SSE), Monaco diff editor (code versions), Recharts (results), React Flow (agent tree). It runs locally (`npm run dev`, or as a container for the demo).

**Core principle: the UI is a pure function of the event stream.** One reducer, `applyEvent(state, event)`, builds the whole session view from events. Live runs feed it from SSE, and replays feed it from the stored JSONL at any speed. The frontend never computes results itself: verifier verdicts and metrics arrive as events or API data.

```
dashboard/
├── app/
│   ├── page.tsx                      # Launch: app + agent + objective (the demo start screen)
│   ├── sessions/page.tsx             # history: all runs, filter, replay
│   ├── sessions/[id]/page.tsx        # live / replay run view
│   ├── sessions/[id]/result/page.tsx # verifier verdict + run metrics
│   ├── results/page.tsx              # experiment results (§18 figures and tables)
│   └── apps/[app]/page.tsx           # app info: docs browser, objectives, env status
├── components/
│   ├── launch/      AppLauncher, AgentLauncher, ObjectivePicker, EnvStatusLight, ContainerLogs
│   ├── run/         RunHeader, AgentTree, ToolStudio (spec · slot code · diff · tests · diagnosis),
│   │                AppStatePanel, DocsPanel, Timeline, OperatorBar (v2 switch, pause, stop, speed)
│   ├── result/      VerdictCard, ChecksList, UnexpectedChanges, RunMetrics, ToolVersions
│   └── results/     SuccessByLevelChart, ScaffoldingVsScale, AblationTable, SubagentSpeedup, ControllerAccuracy
├── lib/
│   ├── api.ts       # typed REST client (types generated from the Pydantic JSON Schemas)
│   ├── events.ts    # SSE client with reconnect + resume from last seq
│   └── reducer.ts   # applyEvent(): event stream → session view state
└── store/session.ts # Zustand store: current session, replay cursor, speed
```

**Screens:**

```
LAUNCH (/)
┌──────────────────────────────┬──────────────────────────────┬──────────────────────────────┐
│ 1 · TEST APPLICATION         │ 2 · AGENT                    │ 3 · OBJECTIVE                │
│ App: ShopSim ▾ | AppForge    │ Model: Qwen 0.8B ▾ | 7–9B    │ ○ L1 Platinum customers MH   │
│ Seed: 42   Version: v1 ▾     │ Harness: full ▾ | naive      │ ● L3 Delay compensation      │
│ [ Launch App ]               │ Subagents: on  Controller:   │ ○ L4 Rebalance Pune stock    │
│ ● live ✓  ● staging ✓        │ Decision LLM ▾  Budget: 60   │   …                          │
│ 520 customers · 32 doc pages │ [ Launch Agent ]  ● ready ✓  │ [ Run objective ]            │
│ ▸ logs                       │ ▸ logs                       │                              │
└──────────────────────────────┴──────────────────────────────┴──────────────────────────────┘

RUN (/sessions/[id]): the layout below, plus OperatorBar: [Switch to v2] [Pause] [Stop] [Replay ×2]
┌───────────────────────────────────────────────────────────────────────────────┐
│ App: shopsim@v1 (seed 42) · Objective · Model: 0.8B · Phase: REPAIR · ⏱ ⛁    │
├───────────────────┬────────────────────────────────┬──────────────────────────┤
│ AGENT TREE        │ TOOL STUDIO                    │ APP STATE                │
│ lead              │ spec · code (diff v0.1→v0.2)   │ live/staging request     │
│ ├ researcher-1 ✓  │ tests ✓✓✗  static ✓  smoke ✓   │ counts, 429s, 503s,      │
│ ├ researcher-2 ✓  │ diagnosis: "cursor pagination" │ token refreshes          │
│ └ debugger    ⟳   │                                │ verifier: hidden 🔒      │
├───────────────────┴────────────────────────────────┴──────────────────────────┤
│ DOCS PANEL: retrieved chunks highlighted · ⚠ verified corrections             │
├───────────────────────────────────────────────────────────────────────────────┤
│ TIMELINE: phases · decisions (controller, confidence) · errors · repairs      │
└───────────────────────────────────────────────────────────────────────────────┘

RESULT (/sessions/[id]/result)
  VERDICT ✓ / ✗ · score · checks (e.g. "18/18 eligible orders compensated") · unexpected changes
  metrics: steps, tokens, wall time, repairs, subagents, parse failures · tool versions + final code

RESULTS (/results)
  scaffolding-vs-scale chart (success by level × config) · ablation table · subagent speedup ·
  controller accuracy vs human labels · trap-handling heatmap · filter by app / config / split
```

What the frontend may show, and when:
- The **verifier verdict and checks** appear only after `run.submitted` or `run.gave_up`.
- The **App State panel** shows only public counters (`/admin/stats`): request counts, 429s, 503s, token refreshes. It never shows DB contents or expected answers during a run.
- The **docs panel** shows only the public docs. Doc drift is shown only after the run, as part of the results.

### 17.4 Control API (FastAPI)
| Method | Path | Purpose |
|---|---|---|
| POST | `/environments` | **Launch App** `{app, seed, version}` → `env_id`; creates networks + simapp live/staging |
| GET | `/environments/{env_id}` | status: containers, health, ports, row counts |
| GET | `/environments/{env_id}/logs?container=` | SSE container logs (launch panel) |
| POST | `/environments/{env_id}/agent` | **Launch Agent** `{model, config, budgets}` → harness container |
| POST | `/environments/{env_id}/version` | switch the live app to v2 (operator only) |
| DELETE | `/environments/{env_id}` | teardown (event logs are kept) |
| POST | `/sessions` | **Run objective** `{env_id, objective_id}` → `session_id` |
| GET | `/sessions` | history (filter by app, config, status) |
| GET | `/sessions/{id}/events?from_seq=` | SSE event stream (live, or replay with `?speed=`) |
| POST | `/sessions/{id}/control` | `pause` / `resume` / `stop` |
| GET | `/sessions/{id}/result` | verifier result + metrics (403 until submit) |
| GET | `/apps`, `/apps/{app}/objectives`, `/apps/{app}/docs/{page}` | catalogue for the launch screen |
| POST | `/apps/generate` | AppForge `{seed, difficulty}` |
| GET | `/tools`, `/tools/{name}/versions` | registry and version diffs |
| GET | `/results`, `/results/{grid}` | aggregated experiment results (§18) |

The harness ↔ Control API link runs on `agent_<sid>`: the harness receives the objective and control commands, and `POST`s event batches that the API appends to the store and fans out over SSE.

### 17.5 Fallbacks
- **Replay mode:** any recorded session plays back through the same UI. This is the demo safety net (§19).
- **Pre-warmed environments:** before the demo, launch the app and agent, so a click shows "ready" immediately.
- **Streamlit fallback** on the same Control API, if the Next.js frontend falls behind schedule.

### 17.6 FactorySim: the demo application
The live demo runs on **FactorySim** (`factorysim/`), a deterministic electronics-plant digital twin: two lines (`LINE-A` M1→M2→M3, `LINE-B` M4→M5→M6), junctions J1–J4, crossover belts and `QC-1` (no bypass). ShopSim stays the experiment-grid app. FactorySim serves **the same contract as ShopSim** (§6), so the Env Manager, SimEnv, Sandbox Broker, harness and verifier wiring are reused unchanged. `agentos/apps.py` is the one table that differs per app: image, fake task credential, docs corpus, objectives.
- **Server:** `factorysim serve --role --seed --version`. Public API on :8000 under `/v1/factory/*`: `X-API-Key`, error envelope, cursor-paginated `/batches`, POSTs need `Idempotency-Key`. Admin API on :9000: the SimEnv routes plus `/admin/fault` (recorded into the scenario), `/admin/scenario`, `/admin/tick` and `/admin/clock`. The clock is the demo-only realtime ticker.
- **Determinism:** GETs never advance time. Each write advances `ticks_per_write` (1). The realtime clock is stopped during a run. The state depends only on the seed, the scenario and the requests.
- **Objectives** (`factorysim/objectives/factorysim.yaml`): 3 answer objectives and 2 action objectives (`factorysim-recover-m2-overheat`, `factorysim-recover-m5-jam`). Each carries a public `scenario` (faults and ticks applied at launch and on every reset, via `AppRequest.scenario`). Action objectives also carry `settle_ticks`, which the control plane advances before the hidden verifier reads the after-snapshot.
- **Hidden verifier** (`hidden/factorysim/objectives.py`, deterministic, LLM-free). A recovery passes only if:
  - the failed machine stays offline and is not repaired;
  - there are 0 capacity violations;
  - the plant stays within the power budget;
  - QC is at least 95 % with no bypass;
  - throughput is at least max(8, 0.7 × baseline);
  - at most 1 batch is blocked.

  Hidden reference tools prove each objective is solvable through the Tool Factory (`tests/factorysim/test_env_docker.py`).
- **Agent view:** the 16-page docs corpus in `factorysim/docs/` (RAG) and `FactoryProbe` (GET-only `api_probe`). The harness image carries only these docs and objectives. It never carries the engine or `hidden/`.
- **Control Centre:**
  - The dashboard twin polls the live app's admin snapshot (control plane only).
  - Operator faults go through the admin API and are mirrored to staging, so sandbox tests see the same faulted plant.
  - A chat message maps to a public objective and starts a normal session (§17.1).
  - `env.twin` events in the session log let replay animate the plant.

---

## 18. Experiments

### 18.1 Configurations
| Config | Builder model | Harness | Subagents | Controller |
|---|---|---|---|---|
| **N-S** | ~0.8B | naive | — | — |
| **N-L** | 7–9B | naive | — | — |
| **F-S** | ~0.8B | full | off | rules |
| **F-L** | 7–9B | full | off | rules |
| **FS-S** | ~0.8B | full | on | rules |
| **FS-L** | 7–9B | full | on | rules |
| **FSD-S** | ~0.8B | full | on | Decision LLM (Llama 1B) |
| **FSD-L** | 7–9B | full | on | Decision LLM (Llama 1B) |
| **N-M** | 4B (primary) | naive | — | — |
| **FSD-M** | 4B (primary) | full | on | Decision LLM (Llama 1B) |

Every config runs only on local models. There is no frontier upper bound; the 7–9B model is the "strong" reference. The medium (4B) configs are the primary model's headline pair (with and without the harness); the 0.8B and 9B configs bracket it.

**Harness ablations** (on FSD-S, then FSD-L if compute allows): no constrained decoding · no phases (all actions always allowed) · docs dumped instead of retrieved · no corrections memory · no observation normalisation · no repair loop (one shot) · verifier feedback `binary` instead of `none`.
**Controller ablation (on FSD-S):** rules vs Llama 3.2 1B vs Llama 3.2 3B vs Qwen ~0.8B as the decision LLM, to see whether controller size or family matters; plus the decision model **Laya, zero-shot and fine-tuned on our runs** (§11.4), to see whether a purpose-built decision model beats a general small LLM. Optional runner-up: Strands Decider 2B.
**Optional:** Q4 vs Q8 quantisation of the 0.8B model; a D5 escalation config (0.8B escalates to 7–9B).

### 18.2 Task suite
- **Curated:** ShopSim + ClinicSim, about 8 objectives each, L1–L4 → ~16 tasks.
- **Generated:** 30 AppForge test seeds × 1 objective (mixed L2–L4).
- **Self-healing set:** 8 tasks where the app switches to v2 after the first success, and the objective is re-run.
- **Reuse set:** 3 objectives in sequence on the same app (tools and corrections persist).
- **Trials:** 3 per task × config (5 for the headline configs if compute allows).

### 18.3 Metrics
| Metric | Definition |
|---|---|
| **Success rate** | verifier `success` / runs |
| Partial score | verifier partial score (mean) |
| Repairs to success | repair count in successful runs |
| Steps / tokens / wall time | from events |
| Parse-failure rate | `llm.call` with `parse_ok=false` / calls |
| Tool validity | share of registered tools whose test suite passes against the reference test set (hidden) |
| Trap handling | share of active traps correctly handled (derived from verifier + probes) |
| Self-heal rate | v2 tasks recovered / v2 tasks; repairs needed |
| Reuse benefit | steps/tokens on objectives 2–3 vs 1 in reuse sets |
| Subagent speedup | wall time FS vs F; token overhead |
| Unnecessary starts | subagent starts on L1 tasks / L1 tasks |
| Decision accuracy | controller vs human labels (§11.3); inter-labeller agreement |
| Wrong-submit rate | `submit` with verifier fail / runs (honesty proxy: `give_up` is better than a wrong submit) |

**Reference tools, as built (TEAM I11).** `hidden/shopsim/tools/` (`REFERENCE`, one `ReferenceTool` per objective).
- **Contents:** a spec, template slots, a reference test set (3–5 cases, with exact counts for seed 42, and an `idempotent` case for every write tool), the live arguments and, for answer objectives, the answer key.
- **Shared client:** `common.py` ports `RefClient` into slot form. It handles v1/v2 auth, refresh, 429 back-off, 503 retries with an Idempotency-Key, and both pagination styles.
- **Solvability:** `tests/agentos/test_reference_tools.py` (`-m docker`) runs every reference tool through the real SandboxWorkbench. Each suite runs on staging, then the tool is registered, called once on live, and the hidden verifier must pass, in a fresh environment. All 8 objectives pass, so the Tool Factory can express a working tool for every trap.
- **Tool validity:** the reference cases are the hidden test set that measures it.
- **Timeouts:** the write rate limit (5 per 2 s) set them. recall-x1 needs 82 writes, at least 33 s even for a correct tool. That is why the timeouts are 60 s per call and 300 s per suite, in `config/harness.yaml` (§14.2).

### 18.4 Analysis
- Main figure: **success by difficulty level for every model × harness config**, i.e. the scaffolding-vs-scale chart.
- Paired comparisons per task: McNemar for success, Wilcoxon for continuous metrics. Report mean ± 95% bootstrap CI.
- An ablation table showing how much each harness feature adds.
- Failure taxonomy: categorise failed runs by trap and phase, and pick qualitative case studies.

### 18.4b Runner, as built (TEAM I13)
- **Configs and grids:**
  - `config/experiments/configs.yaml` defines the 8 configs (model key, size, harness, subagents, controller).
  - A grid file (`smoke.yaml`, `headline.yaml`) names configs, objectives, trials, seed, app version, budgets and `parallel_small`.
  - `experiments/grid.py` holds the contract: `HarnessConfig`, `GridSpec`, `Trial` (with a stable `run_seed`), `TrialResult` (`PASS` / `FAIL` / `ERROR`, where `ERROR` means infrastructure, not the agent), and the `Executor` protocol.
- **`python -m experiments.run --grid G --size small|large`:**
  - Runs **one model size per batch**: only one builder fits the GPU at a time. A real run of a mixed-size grid refuses to start without `--size`.
  - Small trials run `parallel_small` at a time; large ones run one at a time.
  - Writes one JSON per trial, atomically, to `data/experiments/<grid>/trials/`.
  - Resumable; `--retry-errors` reruns only infrastructure errors. An executor exception never stops the batch.
  - `--aggregate-only` combines batches without executing anything.
- **`DockerExecutor`** runs each trial in a fresh environment: launch app (seed, version) → launch agent → before snapshot → `run_objective` → after snapshot → hidden verifier → teardown, with leftovers making the trial `ERROR`. Events go to `data/experiments/<grid>/events/<trial>/`.
- **`aggregate.py`:**
  - success rate per config and per level, with `ERROR` trials excluded and counted separately;
  - mean partial score;
  - 95% bootstrap CI (seeded, 2000 resamples);
  - exact McNemar between paired configs;
  - `summary.md` / `summary.json`.
- **Status:**
  - The CLI harness wires only `model` for now; `harness`, `subagents` and `controller` take effect when the full harness lands (S3–S9).
  - Verified so far: a dry run of the full headline grid with `FakeExecutor`, and one real N-S trial (PASS).

### 18.4c Prompt eval, as built (TEAM I10)
`experiments/prompt_eval.py` evaluates the three Tool Factory prompts in isolation, on hidden ground truth (`hidden/shopsim/prompt_eval.py`: notes, reference tools, 6 seeded debugger cases), with the sandbox on staging:
- **builder:** writes each tool slot by slot from the reference spec and notes, then runs the reference tests with up to `--repairs` debugger-guided repair rounds. Metrics: slot parse, slot check-ok, first-build and after-repair pass.
- **test_writer:** writes cases for the reference spec. Soundness = cases that pass on the reference tool; sharpness = cases that fail on seeded broken variants.
- **debugger:** diagnoses a seeded failure. Metrics: right slot, right cause, and whether it suggests changing tests or spec (it must not).

Output goes to `data/prompt_eval/<model>/<run>/`. `experiments/prompt_eval_table.py` merges chunked runs into one comparison row per model.

Results, 2026-12-05/06: one run per model at temperature 0, 3 tools / 25 tests, current prompts. Coder 30B ran through native Ollama, the rest through llama.cpp. Read small differences as noise.

| model | quant | slots clean | tests passed (best round) | test writer valid / sound | debugger slot / cause |
|---|---|---|---|---|---|
| Qwen3.5 0.8B (`builder-small`) | Q8_0 | 53% | 8/25 | 67% / 50% | 83% / 67% |
| Qwen3.5 0.8B | Q4_K_M | 73% | 6/25 | 67% / 22% | 33% / 33% |
| Qwen3.5 2B | Q4_K_M | 73% | 6/25 | 67% / 83% | 100% / 50% |
| Qwen3.5 2B | Q3_K_M | 60% | 1/25 | 100% / 72% | 83% / 33% |
| Qwen3.5 2B | Q2_K | 47% | 0/25 | 67% / 82% | 67% / 33% |
| Qwen3.5 4B | Q3_K_M | 93% | 8/25 | 67% / 82% | 100% / 100% |
| Qwen3.5 4B | Q2_K | 87% | 6/25 | 100% / 64% | 83% / 67% |
| Qwen3.5 9B (`builder-large`) | Q4_K_M | 93% | **14/25** | 67% / 81% | 100% / 100% |
| Qwen3-Coder 30B-A3B | IQ1_S | 47% | 4/25 | 67% / 39% | 83% / 33% |
| Qwen3-Coder 30B-A3B | Q4_K_M | 93% | 11/25 | 33% / 85% | 83% / 83% |

**Findings:**
- No model yet builds a tool that passes all of its tests, so the next lever is the build/repair loop, not the model. Repairs rarely raise the pass count.
- Quantization hurts code first: on the 2B, Q4→Q3→Q2 gives 6→1→0 tests passed. The structured roles (test writer, debugger) degrade more slowly.
- The 4B at Q3_K_M (2.8 GB VRAM) matches the 9B on clean slots and diagnosis. It is a candidate middle tier.
- Qwen3-Coder 30B at Q4_K_M is no better than the 9B, and it needs ~19 GB of RAM split between CPU and GPU.

**Decision (2026-12-06): Qwen3.5 4B Q3_K_M is the primary model.**
- Why: it matches the 9B on clean slots (93%) and diagnosis (100% / 100%), with 82% sound tests, in 2.8 GB of VRAM. That leaves room for `-np 4` (lead plus 3 subagents) and the decider on the GPU.
- One model serves the lead and every subagent, so model size stays the only variable between configs.
- 0.8B Q8 and 9B Q4_K_M stay as comparison points.
- Dropped: 0.8B Q4_K_M (debugger falls to 33%), 2B and 4B below Q3_K_M (code quality collapses), and Qwen3-Coder 30B (mostly on the CPU at ~19 GB of RAM; too slow for parallel subagents).

Serving note: `LLMClient` sends the OpenAI `response_format` shape `{"type": "json_schema", "json_schema": {...}}`. llama.cpp enforces it, and Ollama only enforces that shape.

### 18.5 Compute estimate (to refine in week 1)
About 46 tasks × 8 configs × 3 trials ≈ 1,100 runs, plus ablations. Everything runs on the laptop (§15.1). 0.8B runs are cheap and run 2–3 in parallel. 7–9B runs are sequential: at an estimated ≈10 min each (measure in week 3), ≈550 large runs are ≈90 h of overnight batches. Run curated tasks and dev seeds first, then cut the grid if time runs short (headline configs: N-S, F-S, FSD-S, N-L, FSD-L).

---

## 19. Demo plan

About 6–7 minutes, everything offline on one laptop, 0.8B model, driven entirely from the frontend (§17): **Launch App → Launch Agent → Run objective**. Pre-warm both environments before the judges arrive.

1. **Opening (30 s).** "This app will be generated in front of you. No model has seen it. A 0.8B model, running offline on this laptop, will read its docs, build its own MCP tool, and complete a task on it." Turn off Wi-Fi.
2. **A judge picks a seed (30 s).** AppForge generates `ordernest@v1` (for example). The docs appear in the docs panel. The judge picks an objective from 3 options.
3. **Research in parallel (1 min).** The controller decides to start 2 researchers. The agent tree branches and the docs panel highlights chunks as they're retrieved.
4. **Build ∥ test (1 min).** Code fills in slot by slot while the test writer adds test cases.
5. **The real failure (1.5 min).** A trap triggers (e.g. pagination: 20 of 47). The diagnosis appears, a doc lookup follows, and the diff from v0.1 to v0.2 is shown. Possibly a second trap (401 token expiry → refresh logic). Tests turn green.
6. **Execute and verify (30 s).** Live call, self-check, submit. The hidden verifier is revealed: ✓ 47/47, no stray changes.
7. **The twist (1 min).** The judge clicks **Switch to v2**. Re-running the objective breaks the tool. The agent reads the changelog, records a verified doc correction, patches to v1.0, and the verifier turns ✓.
8. **Closing (1 min).** The scaffolding-vs-scale chart: the 0.8B model with our harness against 7–9B naive and full. Then subagent speedup and controller accuracy.

**Safety nets:**
- Pre-select seeds that are known to work in rehearsal, but let the judge choose live when confidence is high.
- If the live run stalls, switch to **Replay** of the same seed (recorded during rehearsal) without changing screens.
- Keep a backup video.

---

## 20. Technology stack

| Layer | Choice | Why |
|---|---|---|
| Language / env | Python 3.11+, `uv` | ecosystem; reproducible lockfile |
| Schemas | Pydantic v2 | action union, specs, results; JSON Schema for grammars |
| MCP | official MCP Python SDK (SDK 2.x `MCPServer` servers, `ClientSession` over streamable HTTP inside the sandbox network) | standard protocol |
| Agent harness | **our own** (asyncio) | the core contribution; full control over context and decoding |
| Local inference | llama.cpp `llama-server` (GGUF; JSON-schema grammars; parallel slots); CUDA 12.8+ build for the RTX 5060 | runs offline on a laptop; constrained decoding |
| Fake app runtime | FastAPI + in-memory SQLite (stdlib `sqlite3`) + Faker | ShopSim hand-built; AppForge spec-driven; deterministic |
| Docs rendering | Jinja2 → markdown | AppForge |
| Retrieval | `rank-bm25` + `fastembed` (bge-small, ONNX) + numpy | small corpus, no extra service, no PyTorch |
| Sandbox | Docker (compose; internal network); Docker SDK for Python | isolation and reproducibility |
| Static checks | ruff, bandit, custom AST checker | generated-code safety |
| Registry / events | SQLite + JSONL | simple, replayable |
| Backend | FastAPI + SSE + Docker SDK (Env Manager) | control plane, live streaming, per-session isolated environments |
| Frontend | Next.js (App Router, TS) + Tailwind/shadcn, Zustand, TanStack Query, Recharts, React Flow, Monaco diff | launch screen, live run view, results; one event reducer for live and replay |
| Analysis | pandas, scipy, matplotlib / seaborn, Jupyter | experiment results |
| Compute | one laptop: RTX 5060 8 GB, 32 GB RAM (demo and full grid) | Plaksha HPC only as an optional model-serving fallback |

---

## 21. Repository layout

```
AIP2-project/
├── PLAN.md  AGENT.md  CLAUDE.md  README.md
├── pyproject.toml  uv.lock  Makefile  docker-compose.yml  .env.example
├── config/
│   ├── models.yaml          # checkpoints, quantisation, checksums, sampling params
│   ├── harness.yaml         # budgets, context slot sizes, guards
│   └── experiments/         # N-S.yaml … FSD-L.yaml, ablations/
├── simapp/                  # BUILT
│   ├── config.py state.py db.py seed.py timeutil.py
│   ├── api/                 # app factory, context (auth/limits/idempotency), presenters, routes/
│   ├── admin.py  cli.py     # admin API (:9000); `simapp serve | snapshot`
│   ├── verifier.py          # snapshot diff, Allowed side effects, VerifierResult
│   ├── objectives/          # public objective text (shopsim.yaml)
│   └── docs/shopsim/        # 32-page documentation = RAG corpus (with intentional drift)
├── appforge/                # generator, generic spec runtime, domain templates, solvability check
├── hidden/                  # BUILT for ShopSim: verifiers, reference client + solutions, doc_drift.yaml
│                            # (never mounted into agent/sandbox, never indexed)
├── agentos/
│   ├── harness/             # loop, phases, action schemas, parser, guards, context manager
│   ├── subagents/           # manager, archetypes, briefs, result schemas
│   ├── controller/          # decision LLM, rules baseline
│   ├── rag/                 # chunking, BM25 + embeddings, corrections memory
│   ├── builder/             # spec, templates, slot writer, tests-as-data runner, repair
│   ├── sandbox/             # docker runner, static checks
│   ├── registry/            # tool versions, provenance
│   ├── mcp_client/          # MCP client (streamable HTTP) to sandboxed servers
│   ├── llm/                 # OpenAI-compatible client, grammar, accounting, response log
│   ├── events/              # schemas, bus, JSONL sink, replay
│   ├── naive/               # baseline ReAct harness
│   ├── api/                 # Control API: FastAPI + SSE, sessions, environments, results (§17.4)
│   ├── env/                 # SimEnv (admin wrapper) + Env Manager (per-session Docker environments, §17.2)
│   └── cli.py               # agentos run / replay / reset / generate
├── templates/mcp_tool/      # server.py.j2
├── docker/                  # simapp, harness (no hidden/), sandbox, llama, api, dashboard Dockerfiles
├── experiments/             # runner, aggregation, notebooks, figures
├── dashboard/               # Next.js frontend: launch, live run, result, results, replay (§17.3)
├── data/                    # runs/, registry.db, indices (gitignored)
└── tests/                   # unit + integration tests for everything above
```

---

## 22. MVP scope and limits

**MVP (must work end to end):**
1. ShopSim (curated) with ≥5 traps, docs, verifier, staging/live, and a v2 delta.
2. Full harness: action union + grammar, phases, context manager, guards, rule-based controller.
3. Tool Builder: spec → slot code → tests-as-data → sandbox → register → execute; repair loop.
4. Docs RAG (hybrid) + corrections memory.
5. Subagents (research ∥, build ∥ test).
6. Decision LLM controller (D1–D4).
7. 0.8B and 7–9B served locally, with constrained decoding.
8. Event log + replay + the frontend (§17): **Launch App / Launch Agent / Run objective** buttons with isolated Docker environments, the live run view (Agent Tree, Tool Studio, App State, Docs, Timeline), the verifier verdict and a results page.
9. Experiments: N-S, F-S, FSD-S, N-L, FSD-L on curated tasks.

**Then:** AppForge + generated test seeds, ClinicSim, the full grid and ablations, self-healing set, reuse set, quantisation study.

**Limits:** HTTP/REST apps only; Python tools only; no internet during runs; the agent never gets DB or admin access; generated code runs only in the sandbox.

---

## 23. Roadmap

Twelve weeks; adjust to the term calendar. The order matters more than the dates.

| Phase | Weeks | Deliverables | Exit criterion |
|---|---|---|---|
| **0 Foundations** | 1 | repo, `uv`, compose, llama.cpp serving 0.8B (+ 7–9B where possible), `LLMClient` with JSON-schema output, event bus | 0.8B returns a schema-valid action via grammar; compose up/down works |
| **1 SimApp** | 2–3 | spec runtime, ShopSim spec, traps, docs templates, staging/live, verifier, admin/version switch | a scripted reference solution passes the verifier; ignoring each trap makes it fail |
| **2 Harness core** | 3–5 | action union, phases, parser/guards, context manager, docs RAG, `api_probe`, naive baseline | 7–9B full harness completes an L1 objective (read-only) |
| **3 Tool Builder** | 5–6 | template, slot writing, tests-as-data, sandbox, static checks, registry, repair loop, MCP smoke | 7–9B completes an L3 ShopSim objective with ≥1 repair; 0.8B completes L1–L2 |
| **4 Subagents + controller** | 7–8 | subagent manager, archetypes, rule controller, Decision LLM, corrections memory | FSD-S runs end to end; decisions logged and labelable |
| **5 AppForge + v2** | 8–9 | generator, solvability check, dev/test seeds, v2 deltas, ClinicSim | 30 test seeds generated and validated; self-heal works on ShopSim |
| **6 Frontend + control plane** | 7–10 (in parallel) | Env Manager (isolated app + agent environments), Control API, launch screen, live run view, result + results pages, replay | the demo runs end to end from the buttons: launch app → launch agent → objective → verdict |
| **7 Experiments + write-up** | 10–12 | grid runs (laptop; 7–9B overnight), ablations, decision labelling, analysis, report, demo rehearsal, backup video | all §18.3 metrics with CIs; demo rehearsed ≥5 times |

**Team split (2 people), detailed in [TEAM.md](TEAM.md):**
1. **Ishan: Tool Factory and environment.** SimApp (done), Tool Builder, sandbox + MCP client, docs RAG + corrections memory, Env Manager (isolated app + agent environments), GPU model serving + live runs and recordings (the only GPU machine), AppForge, experiment runner.
2. **Soham: Agent brain and demo surface.** `LLMClient` (CPU profile), harness core, static checks, registry, subagents, controller (rules + Decision LLM), naive baseline, events, Control API + frontend (launch, live run, results, replay).

Week 1 is joint: shared contracts (`agentos/schemas/`, `LLMClient`, `DocsIndex`, `Workbench`, `SimEnv`) plus fakes, so that both tracks can build in parallel. Integration milestones M0–M5 are in TEAM.md.

Tests for every component start in week 1.

---

## 24. Risks and mitigations

| Risk | Mitigation |
|---|---|
| The 0.8B model can't build working tools at all | grammar-constrained actions, phase restriction, one-slot-at-a-time code, tests-as-data, normalised observations; difficulty levels give partial results; the result is still informative (RQ2 curve) |
| Constrained decoding hurts code quality | code slot contents are a JSON string field. If this hurts, use a free-text slot with a strict delimiter and validate afterwards. Measure both as an ablation |
| Traps are too hard or too easy | tune hint strength per trap on dev seeds; the solvability check guarantees every task can be solved |
| Generated apps are unsolvable or trivial | reference-solution check + non-triviality check in AppForge |
| Nondeterminism ruins the demo | fixed seeds, single-slot deterministic mode for the demo, replay fallback, backup video |
| 7–9B too slow or too big for the 8 GB laptop GPU | Q4_K_M + `q8_0` KV cache + ctx 8k + decider on CPU; measure in week 3; cut the grid to the headline configs; last resort: serve only the large model from the HPC through an SSH tunnel |
| Docker friction on Windows | Docker Desktop + WSL2 set up in week 1; `make` targets for everything |
| Scope creep (generator, dashboard polish) | MVP first (§22); Streamlit fallback; FleetSim and the quantisation study are optional |
| Harness needs Docker to start sandboxes | it doesn't: the Sandbox Broker in the control plane starts them with a fixed profile (§14.2); the harness has no Docker access and is never on the ctrl network; checked by integration tests (§14.4) |
| Benchmark leakage | `hidden/` never mounted into harness/sandbox; test seeds untouched during development |
| Agents "game" the tests | the Test Writer sees only the spec; tests frozen during repair; the hidden reference test set measures tool validity |

---

## 25. Deliverables, abstract and open decisions

### 25.1 Deliverables
- **SimApp** runtime + curated apps + **AppForge** generator + verifier: a reusable benchmark for "learn an unseen API from docs and build a tool".
- A from-scratch **agent harness** for small local models (structured actions, phases, context management, guards).
- **Subagents** started by the model, and a **local Decision LLM controller**.
- A **Tool Builder** pipeline producing standard MCP servers, with sandboxed testing and repair.
- Docs **RAG with a verified-corrections memory**.
- A **frontend** that launches the app and the agent in isolated Docker environments, takes an objective, shows the run live, reveals the verifier verdict, and presents the experiment results (live and replay).
- The experimental study: scaffolding vs scale, subagents, controller, self-healing, ablations.

### 25.2 Abstract
*AgentOS: Small Language Models That Learn Unseen Applications and Build Their Own MCP Tools*

Tool-using agents are typically limited to the integrations their developers provide, and strong results usually rely on large frontier models. We study whether a small local language model (~0.8B parameters) can learn an application it has never seen, from its documentation alone, and extend its own capabilities by building the tool it needs. We introduce SimApp, a reproducible Docker environment of fake applications with REST APIs, documentation, and realistic traps such as pagination, token expiry, rate limits and documentation drift, together with AppForge, a generator that creates new applications from a seed so they cannot have been memorised. Our agent harness, written from scratch, combines Pydantic-typed actions with grammar-constrained decoding, phase-restricted action spaces, documentation retrieval with a verified-corrections memory, self-directed parallel subagents, and a local decision LLM that controls the workflow. The agent writes a specification, generates a Model Context Protocol (MCP) server, tests it against a disposable staging copy of the application, diagnoses failures, and repairs the tool until it completes the objective, which a hidden database-level verifier then checks. We compare ~0.8B and 7–9B models with and without the harness, with and without subagents, and with rule-based versus LLM-based control, to measure how much engineering scaffolding can substitute for model scale.

### 25.3 Open decisions (defaults in brackets)
1. **Hardware for 7–9B:** decided. The laptop (RTX 5060 8 GB) runs everything (§15.1); the HPC is only a serving fallback.
2. **Team and timeline** [4 people, 12 weeks].
3. **Exact checkpoints** [Qwen3.5 ~0.8B + same-family 7–9B for the builder; Llama 3.2 1B Instruct (alt 3B) for the decision LLM; confirm sizes and pin checksums in `config/models.yaml`].

**Decided:** local open-weight models only. No paid or frontier APIs and no API keys; cost is controlled by compute budgets (§15).
