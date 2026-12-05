# TASK.md: progress tracker

One page to see what's done, what's in progress and what's next. **[TEAM.md](TEAM.md)** keeps ownership,
estimates and the reasons behind the split; **[PLAN.md](PLAN.md)** keeps the design. This file only tracks status.

**Keep it current:** update the row in the same PR that changes the work (status, PR number, note).
Statuses: ✅ done · 🟡 in progress / partial · ⏳ to do · ⛔ blocked (say on what) · 💡 extension.

*Last updated: 2026-12-05 (week 1).*

---

## Right now

| Who | Next up | Why it's first |
|---|---|---|
| Ishan | **Fix the 9B crash** (I15): try `--no-mmap`, then newer WSL / NVIDIA driver | M1 (week 4) needs the 7–9B model answering through the harness |
| Ishan | I3 corrections memory, then I4 → I6 → I7 → I9 (the real Workbench) | M2 (week 6) needs a tool built, tested and repaired in the sandbox |
| Soham | S3–S6: full action union + grammars, agent loop, context manager, guards | the real harness for M1; builds against the fakes |
| Soham | `check_slot` + `Registry` interfaces (S13, S14) | contract due by week 3 |
| Both | Decide the open questions on PR #10 (FactorySim) | blocks the demo-app plan |

---

## Milestones

| When | Milestone | Status | Proves |
|---|---|---|---|
| Week 1 | **M0 Contracts** | ✅ | fakes exist; 0.8B gives a valid action; `SimEnv` works. Read-only agent solved `shopsim-platinum-maharashtra` on a clean Docker app (verifier PASS) |
| Week 4 | **M1 Read-only** | 🟡 | real harness + real RAG + `api_probe`: 7–9B answers L1. Real RAG ✅, 0.8B passes on the GPU ✅; ⛔ 9B crashes the VM (I15) |
| Week 6 | **M2 Tool built** | ⏳ | 7–9B solves `shopsim-delay-compensation` (L3) with ≥1 repair; 0.8B solves L1–L2 |
| Week 8 | **M3 Full system** | ⏳ | FSD-S end to end with subagents + Decision LLM; dashboard replay |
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

---

## Ishan: Tool Factory, environment and all GPU work

| # | Task | Status | Notes |
|---|---|---|---|
| I1 | `SimEnv` wrapper + sandbox base image | ✅ | PR #5. Clean-start check, GET-only probe, injected verifier; hardened sandbox image. Fixed: health checks moved the sim clock |
| I2 | Docs RAG: BM25 + bge-small + RRF | ✅ | PR #7. `HybridDocs`; 12/12 agent queries hit the right page; vector cache (47 s → 0.2 s); CLI default |
| I3 | Corrections memory: evidence check, priority retrieval, per-version store | ⏳ | the boost + display already exist in `HybridDocs`; the evidence check is still "any evidence id" |
| I4 | Tool template `server.py.j2` + slot rendering + per-slot re-check | ⏳ | uses `MCPServer` (MCP SDK 2.x) |
| I6 | Sandbox Broker + MCP client (streamable HTTP) | ⏳ | harness gets no Docker access |
| I7 | Tests-as-data runner + built-in tests + failure normalisation | ⏳ | |
| I9 | Repair mechanics: frozen tests/spec, slot patching, version bumps | ⏳ | `ToolLedger` already enforces the rules (PR #2) |
| I10 | Prompts: `builder`, `test_writer`, `debugger` | ⏳ | tuned with live runs on the laptop |
| I11 | Hidden reference tool set ("tool validity") | ⏳ | |
| I12 | AppForge: generated apps, docs, objectives, solvability check | ⏳ | 3 weeks; dev/test seeds kept apart |
| I13 | Experiment runner: grid, budgets, laptop scheduling, aggregation | ⏳ | |
| I14 | Env Manager: per-session networks, fresh containers per trial, leak check | ⏳ | contract (`EnvManager` + fake) due by week 5 |
| I15 | GPU model serving (CUDA llama.cpp, small/large profiles, 9B checkpoint) | 🟡 | PR #8. Small ✅ (263 tok/s, 3.1 GB). Large serves (56 tok/s, 6.0 GB) but ⛔ **crashes the WSL VM in recordings** (virtual machine check; PLAN §15.1). Next: `--no-mmap` |
| I16 | Live runs + recordings for both tracks | 🟡 | PR #8. Recorder + replay test ✅; 0.8B recordings ✅ (1 pass, 2 budget-exhausted); 9B recordings ⛔ on I15 |
| I17 | 💡 Laya decision model: dataset, fine-tune, evaluate | ⏳ | PLAN §11.4; weeks 7–9; needs S9 decision logging |

## Soham: agent brain and demo surface

| # | Task | Status | Notes |
|---|---|---|---|
| S1 | Event bus + JSONL sink + event schemas | ✅ | PR #4 |
| S2 | `LLMClient` + CPU llama.cpp profile | ✅ | PR #4. GPU serving moved to Ishan (I15) |
| S3 | Action union + per-phase schemas + grammar check | 🟡 | PR #4: `schemas/actions.py` for the read-only phases; build/test/repair actions to do |
| S4 | Agent loop, phase state machine, dispatch | 🟡 | PR #4: read-only harness (RESEARCH → SELF_CHECK → SUBMIT); full loop to do |
| S5 | Context manager + observation normalisation | ⏳ | |
| S6 | Parser, repair prompts, guards, `api_probe` (GET-only) | 🟡 | PR #4: GET-only `ShopProbe`; guards to do |
| S7 | Lead + `researcher` prompts | 🟡 | read-only prompts exist; tune with I16 recordings (2 of 3 objectives run out of budget) |
| S8 | Subagent manager | ⏳ | |
| S9 | Controller: rules + Decision LLM behind a `Decider` interface, decision logging | ⏳ | log the full `ControllerState` (≤ 512 tokens) for I17 (PR #9) |
| S10 | Naive ReAct baseline | ⏳ | |
| S11 | Control API (FastAPI + SSE, record/replay) | ⏳ | against `FakeEnvManager` |
| S12 | Frontend (Next.js) | ⏳ | 3 weeks; runs on replayed logs |
| S13 | Static checks (`check_slot`) | ⏳ | interface due week 3 |
| S14 | Registry (SQLite) | ⏳ | interface due week 3 |

## Shared (weeks 10–12)

| Task | Status |
|---|---|
| Grid runs (Ishan's laptop; 7–9B overnight) | ⏳ |
| Decision labelling: ~200 points, two blind labellers | ⏳ |
| Analysis + report sections | ⏳ |
| Demo (Ishan's laptop) | ⏳ |

---

## Open issues and decisions

| Item | Status | Owner |
|---|---|---|
| 9B profile crashes the Docker WSL VM (3/3 recording sessions) | ⛔ next: `--no-mmap`; each test can briefly stop the other Docker containers | Ishan |
| PR #10: rename to FORGE (decided) + FactorySim demo app (6 open questions in `alternative.md` §11) | ⏳ needs both | Ishan + Soham |
| `poster/` (FORGE poster sources + renders) not committed | ⏳ commit sources, ignore `poster/out/` | Ishan |
| Delete the merged `soham/read-only-harness` branch | ⏳ | Soham |
| PR #9 asks for S9: `Decider` interface + full `ControllerState` logging | ⏳ | Soham |
