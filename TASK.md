# TASK.md: progress tracker

One page to see what's done, what's in progress and what's next. **[TEAM.md](TEAM.md)** keeps ownership,
estimates and the reasons behind the split; **[PLAN.md](PLAN.md)** keeps the design. This file only tracks status.

**Keep it current:** update the row in the same PR that changes the work (status, PR number, note).
Statuses: ✅ done · 🟡 in progress / partial · ⏳ to do · ⛔ blocked (say on what) · 💡 extension.

*Last updated: 2026-12-06 (week 1).*

---

## Right now

| Who | Next up | Why it's first |
|---|---|---|
| Ishan | I19: finish FactorySim as the real demo (Control Centre on real sessions, live 4B run + recording), then I18 medium profile (PLAN §17.6) | FactorySim is the main demo; app server, app-aware harness and the I10 builder are in |
| Ishan | then I12 AppForge | |
| Soham | Run live acceptance and tune the prompts (S3–S9), on ShopSim and FactorySim objectives | All four worker roles and controller paths are wired. New for you: the builder subagent and an empty `write_code` now write slots in plain code (`agentos/subagents/builder.py`), `LLMClient.tuned`, `WriteCode.content` defaults to "", `AppRequest.scenario`, `agentos/apps.py` |
| Both | Decide the open questions on PR #10 (FactorySim) | blocks the demo-app plan |

---

## Milestones

| When | Milestone | Status | Proves |
|---|---|---|---|
| Week 1 | **M0 Contracts** | ✅ | fakes exist; 0.8B gives a valid action; `SimEnv` works. Read-only agent solved `shopsim-platinum-maharashtra` on a clean Docker app (verifier PASS) |
| Week 4 | **M1 Read-only** | 🟡 | real harness + real RAG + `api_probe`: 7–9B answers L1. Real RAG ✅; 0.8B and **9B both answer L1 (verifier PASS)** with the read-only harness ✅; waiting on Soham's real harness (S3–S6) |
| Week 6 | **M2 Tool built** | ⏳ | 7–9B solves `shopsim-delay-compensation` (L3) with ≥1 repair; 0.8B solves L1–L2 |
| Week 8 | **M3 Full system** | ⏳ | FSD-M (4B, primary) end to end with subagents + Decision LLM; dashboard replay |
| Week 9 | **M4 Generated apps** | ⏳ | AppForge seeds through the full system; v2 self-heal on ShopSim |
| Week 10 | **M5 Demo rehearsal 1** | ⏳ | frontend only: Launch App → Launch Agent → Run objective → verdict → results; v2 switch |

---

## Foundation (done before the track split)

| Work | Status | Where |
|---|---|---|
| ShopSim app: API v1/v2, admin API, CLI, seeded data, traps, simulated clock | ✅ | `simapp/` |
| ShopSim docs (32 pages, intentional doc drift) = the RAG corpus | ✅ | `simapp/docs/shopsim/` |
| 8 ShopSim objectives + hidden verifiers, reference client and solutions, drift list | ✅ | `simapp/objectives/`, `hidden/shopsim/` |
| SimApp Dockerfile + compose (`simapp-live`, `simapp-staging`) | ✅ | `docker/`, `docker-compose.yml` |
| Design docs: PLAN, AGENT, TEAM, CLAUDE; frontend + control plane design; from-scratch isolation | ✅ | PR #1, #3 |
| Week-1 contracts + fakes (`ToolSpec`/tests/reports, `Workbench` + `ToolLedger`, `DocsIndex` + chunker) | ✅ | PR #2 |
| Hardware split: GPU work on Ishan's laptop, Soham CPU-only | ✅ | PR #6 |
| A1 poster (first version) | ✅ | canvas artifact; FORGE version in `poster/` (not committed yet) |
| CI: GitHub Actions (ruff, bandit, pytest 3.11/3.12, policy checks; Docker integration on container changes), Dependabot for actions, PR template | ✅ | PR #27, `.github/` |

---

## Ishan: Tool Factory, environment and all GPU work

| # | Task | Status | Notes |
|---|---|---|---|
| I1 | `SimEnv` wrapper + sandbox base image | ✅ | PR #5. Clean-start check, GET-only probe, injected verifier; hardened sandbox image. Fixed: health checks moved the sim clock |
| I2 | Docs RAG: BM25 + bge-small + RRF | ✅ | PR #7. `HybridDocs`; 12/12 agent queries hit the right page; vector cache (47 s → 0.2 s); CLI default |
| I3 | Corrections memory: evidence check, priority retrieval, per-version store | ✅ | PR #13. Grounded, deterministic check (PLAN §12.2); per-version store; export/load for carry-over. Harness: wrap the bus sink in `EvidenceLog`, pass `evidence=log.get` |
| I4 | Tool template `server.py.j2` + slot rendering + per-slot re-check | ✅ | PR #14. Error envelope, signature from `input_schema`, slot-level findings; verified under MCP SDK 2.3.0 in the sandbox (PLAN §13.3) |
| I6 | Sandbox Broker + MCP client (streamable HTTP) | ✅ | PR #15. Renders + re-checks bundles itself, fixed hardened profile, session labels + leak check, dev relay; known-good tool returns 13 from staging through MCP; isolation tested. Broker HTTP API + per-session networks come with I14 |
| I7 | Tests-as-data runner + built-in tests + failure normalisation | ✅ | PR #16. Known-good tool 7/7 on staging; 3 broken variants fail the right tests; staging resets + change counts through the broker |
| I9 | Repair mechanics: frozen tests/spec, slot patching, version bumps | ✅ | PR #17. Repair limit (5/spec), attempt history, per-version provenance; real `SandboxWorkbench` (Docker: broken tool → repair → register → live answer 13). Soham: `Workbench.history()` + `repair_limit` are new in the contract |
| I10 | Prompts: `builder`, `test_writer`, `debugger` | ✅ | PR #25. Slot-by-slot plain-code builder with a slot contract, test_writer + debugger prompts, `experiments/prompt_eval.py` on hidden references; 10-model quantization study (PLAN §18.4c). 9B best (14/25 tests), but no tool fully passes yet: the next lever is the repair loop. Soham: `LLMClient` now sends the OpenAI `response_format` shape and has `repeat_penalty` |
| I11 | Hidden reference tool set ("tool validity") | ✅ | PR #21. 8 reference tools, one per objective; every one passes its suite on staging and the hidden verifier on live through the SandboxWorkbench. Timeouts raised to 60 s / 120→300 s (`config/harness.yaml`) for the write rate limit |
| I12 | AppForge: generated apps, docs, objectives, solvability check | ⏳ | 3 weeks; dev/test seeds kept apart |
| I13 | Experiment runner: grid, budgets, laptop scheduling, aggregation | ✅ | PR #20. One size per batch (guarded), resumable atomic per-trial JSON, `--aggregate-only`, bootstrap CI + McNemar; real N-S trial PASS. Harness flags take effect with S3–S9 |
| I14 | Env Manager: per-session networks, fresh containers per trial, leak check | ✅ | PR #18: contract + `FakeEnvManager` + app environment. PR #19: agent environment (internal agent network + LLMs, broker container with the only Docker socket + HTTP API, isolated harness), `run_objective`; 0.8B solves an L1 objective inside the isolated harness |
| I15 | GPU model serving (CUDA llama.cpp, small/large profiles, 9B checkpoint) | ✅ | PR #8, #12. Small 257 tok/s, 3.1 GB; large 58 tok/s, 5.7 GB. VM crash fixed with `--load-mode none` (PLAN §15.1) |
| I16 | Live runs + recordings for both tracks | 🟡 | PR #8, #12. Recorder + replay ✅; 0.8B and 9B recordings ✅ (each: 1 pass, 2 budget-exhausted; 9B replies bit-identical across sessions). Ongoing: milestone live checks |
| I17 | 💡 Laya decision model: dataset, fine-tune, evaluate | ⏳ | PLAN §11.4; weeks 7–9; needs S9 decision logging |
| I19 | FactorySim as the real demo app (PLAN §17.6) | 🟡 | Done: standalone `factorysim serve` (ShopSim contract, 16-page docs, 5 objectives with fault scenarios, hidden verifier + reference recoveries, Docker), app-aware harness/Env Manager/broker/control plane (`agentos/apps.py`), Control Centre on real sandboxed sessions (scripted `factory_agent.py` with host `exec` removed), I10 slot-by-slot builder in the write harness, 4B medium profile (`gpu-medium.env`, `builder-medium`, N-M…FSD-M). Reference recoveries pass end to end in Docker. **Live 4B (FSD-M) recordings** (`tests/fixtures/llm/builder-medium/`, `experiments.record_session`, 40k tokens / 80 steps): answers ✅ `sensor-batches-completed` (33 s), `offline-machine` (30 s), `throughput-gap` (28 s); recoveries ❌ `recover-m5-jam` (468 s, step budget in REPAIR), `recover-m2-overheat` (624 s, wall-time budget in REPAIR): both now research, spec, build every slot, save tests, run them in the sandbox on staging, fail, repair once (v0.1.1) and fail again (verifier partial 0.71). Fixed along the way: lead prompt names actions, rejections list allowed actions, tool actions act on the run's one tool, object/number answer schemas, failing lead code redrafted as plain code, passed slots kept in BUILD, redrafts see their findings, cut-off replies named, state-based next-step hints, Soham's 3232d30 parsing/context fixes ported. **2026-12-06 later:** wrapped `def tool_body` closed with a return; whole-tool checks for undefined names (F821) and redefinitions (F811) attributed to their slot; slots fail only on rules that mean broken code; `code_rules.md` in every builder prompt (API-key auth, use assigned names, no invented endpoints); recorder `--time-s`. M2 compared on 4B, 9B (laptop) and Qwen3-Coder-30B (HPC via Ollama): all fail (9B best: REPAIR 3/8, killed by a redefined `get_token`; 30B never left RESEARCH). The real Control Centre demo failed in RESEARCH on the 12k-token harness default. Fixed: Control API default budgets (120 steps / 60k tokens / 25 min), guided research with scoped question subagents (PLAN §10.4), bounded lead research. **Recorded (2026-12-06, demo playbook, FSD-M 4B):** `recover-m2-overheat` (196 s) and `recover-m5-jam` (230 s), both verifier 1.0: v0.1.0 8/10 → v0.1.1 4/10 → v0.1.2 10/10, live RECOVERED. Marked `playbook: true` in the manifest (scripted demo, not a result; the harness substituted the spec, the plumbing slots and the final tool_body, see PLAN §10.6). **Open:** a passing 4B recovery without the playbook. M5 re-recorded (198 s, verifier 1.0) after its report stated the diversion direction wrong: the tool's live result now carries the `route` it set, and the playbook has the report copy it |
| I18 | Primary model: medium profile (Qwen3.5 4B Q3_K_M) for the lead + subagents | ⏳ | Decided 2026-12-06 (PLAN §18.4c). Measure `-np 4` for 0.8B / 4B / 9B; `gpu-medium.env` + `builder-medium`; drop the temporary `quant-*` / `ollama-coder30b-*` entries; prompt eval under 4 concurrent slots; N-M / FSD-M configs; 4B recordings for Soham |

## Soham: agent brain and demo surface

| # | Task | Status | Notes |
|---|---|---|---|
| S1 | Event bus + JSONL sink + event schemas | ✅ | PR #4 |
| S2 | `LLMClient` + CPU llama.cpp profile | ✅ | PR #4. GPU serving moved to Ishan (I15) |
| S3 | Action union + per-phase schemas + grammar check | 🟡 | Read-only and single-lead write schemas. The 0.8B smoke tests passed for every write phase. |
| S4 | Agent loop, phase state machine, dispatch | 🟡 | The isolated CLI supports read-only and write runs, plus opt-in scoped researchers for writes. Live write acceptance is pending. |
| S5 | Context manager + observation normalisation | 🟡 | Configurable write context sections, priority for verified corrections, normalised probe and test observations |
| S6 | Parser, repair prompts, guards, `api_probe` (GET-only) | 🟡 | Single-lead guards cover invalid replies, repetition, budgets, frozen repairs and live execution |
| S7 | Lead + `researcher` prompts | 🟡 | Scoped researcher prompt and typed notes are wired into the write lead. Both research action grammars passed a local 0.8B smoke test. Live tuning is pending. |
| S8 | Subagent manager | ✅ | Researcher, builder, test writer and debugger dispatch, disjoint scopes, shared budgets, explicit collection and timeouts are wired. |
| S9 | Controller: rules + Decision LLM behind a `Decider` interface, decision logging | 🟡 | Bounded decision traces, legal phase transitions, repair vs. doc research, and stop checkpoints are wired. Research and build D1, D2–D4, opt-in D5 and grid profile wiring are implemented. Multi-model live evaluation is pending. |
| S10 | Naive ReAct baseline | ✅ | Plain-text action parsing, public docs, shared budgets and isolated staging/live execution. Model-written modules use the shared broker envelope. |
| S11 | Control API (FastAPI + SSE, record/replay) | ✅ | Launch, logs, execution, resumable events, replay, gated verdicts, registry history and experiment summaries. AppForge generation awaits I12. |
| S12 | Frontend (Next.js) | ✅ | ShopSim launcher, SSE trace, verdict, Tool Studio, results, and live `FORGE \| Factory Control Centre` (`factorysim/` 2.5D digital twin, SSE streams, RAG/MCP tool generation) are connected. Static fixture replay preserved at `/replay`. |
| S13 | Static checks (`check_slot`) | ✅ | Source-only AST checks, Ruff and Bandit. The Sandbox Broker checks every bundle before starting Docker. |
| S14 | Registry (SQLite) | ✅ | The isolated write CLI saves tested revisions. The Env Manager exports the database and Tool Studio can inspect and diff its versions. |

## Shared (weeks 10–12)

| Task | Status |
|---|---|
| Grid runs (Ishan's laptop; 7–9B overnight; adds N-M / FSD-M for the 4B primary model) | ⏳ |
| Decision labelling: ~200 points, two blind labellers | ⏳ |
| Analysis + report sections | ⏳ |
| Demo (Ishan's laptop) | ⏳ |

---

## Open issues and decisions

| Item | Status | Owner |
|---|---|---|
| PR #10: rename to FORGE (decided) + FactorySim demo app (6 open questions in `alternative.md` §11) | ⏳ needs both | Ishan + Soham |
| `poster/` (FORGE poster sources + renders) not committed | ⏳ commit sources, ignore `poster/out/` | Ishan |
| Delete the merged `soham/read-only-harness` branch | ✅ | Soham |
| PR #9 asks for S9: `Decider` interface + full `ControllerState` logging | 🟡 Interface and lead traces are wired into write runs, including configured grid trials. Multi-model validation is pending. | Soham |
| Primary model is now 4B Q3_K_M: develop against `builder-medium` recordings once I18 lands; subagent limit (3) must match the profile's `-np` | ⏳ tell Soham | Ishan → Soham |
| PR #25 changed `LLMClient` (OpenAI `response_format` shape, `repeat_penalty`) | ⏳ tell Soham | Ishan → Soham |
| `feature/factory-control-centre` is superseded by `ishan/forge-factory` (real sandboxed sessions; `agentos/factory_agent.py` host `exec` removed). Soham's 3232d30 4B SPEC/BUILD fixes are ported there (1b6d4c6). Don't merge that branch; build on `ishan/forge-factory` | ⏳ tell Soham | Ishan → Soham |
| Harness change in Soham's area: hard progress rules (stall watchdog, PLAN §10.5: after 3 steps without progress the harness takes the phase's next step; slot kept after 3 writes; tests from spec examples; write runs no longer end on 3 invalid replies) and opt-in demo playbooks (PLAN §10.6, `agentos/harness/playbook.py`, `--playbook`, `AgentRequest.playbook`, `WorkInput.guides`, `LeadSession.rejections`); `WriteHarness` action handling moved into `_apply` | ⏳ tell Soham | Ishan → Soham |
| Harness change in Soham's area: guided research (`agentos/harness/guided.py`, PLAN §10.4) runs RESEARCH as fixed scoped researcher subagents when subagents are on; lead RESEARCH capped (15 steps / 4 notes, near-duplicate notes rejected); `AppProfile.probe_path`; `WriteHarness(research_probe_path=...)`; Control API default agent budgets | ⏳ tell Soham | Ishan → Soham |
| Shared contracts changed on `ishan/forge-factory`: `env.twin` event type, `AppRequest.scenario`, `WriteCode.content` default `""`, `LLMClient.tuned`, `agentos/apps.py`, `Sessions.ingest` seq renumbering, write-harness next-step hints and tool coercion | ⏳ tell Soham | Ishan → Soham |
