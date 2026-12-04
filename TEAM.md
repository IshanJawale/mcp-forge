# TEAM.md: work split for two people (Ishan and Soham)

How the remaining work in [PLAN.md](PLAN.md) is divided so both of us can build in parallel. The
design is still defined in PLAN.md. This file covers only **who does what and in what order**.

## The idea in one line

Each person owns **one core contribution** end to end, and we agree on the interfaces between them in
week 1:

| | **Ishan: Tool Factory and environment** | **Soham: Agent brain and the demo surface** |
|---|---|---|
| Core contribution | Tool Builder (PLAN §13) | Harness (PLAN §9) |
| Also owns | Docs RAG + corrections memory, sandbox, MCP client, registry, **Env Manager (isolated app + agent Docker environments)**, AppForge, experiment runner | LLM serving, controller (Decision LLM), subagents, naive baseline, events, **Control API + frontend** (launch, live run, results, replay) |
| Why this way | Ishan built SimApp. Everything here touches the app, the network or Docker | Everything here touches the model, the action loop or the event stream |

Estimated load for the remaining work: **~12 person-weeks each** (tables below). SimApp/ShopSim is
already done and isn't counted.

---

## Week 1 (together): contracts first

Neither track may block the other. So in week 1 we write the **shared contracts**, plus a **fake**
implementation of each, then build against the fakes until we integrate.

| Contract | Location | Owner | Fake for the other person |
|---|---|---|---|
| Action union (all actions, per-phase subsets) | `agentos/schemas/actions.py` | Soham | n/a |
| Event envelope + event types, `EventBus.emit()` | `agentos/events/` | Soham | in-memory bus (list) |
| `ToolSpec`, `TestCase`/`Expectation`, `TestReport`, `Diagnosis` | `agentos/schemas/tools.py` | Ishan | n/a ✅ |
| Subagent results: `ResearchNotes`, `CodeDraft`, `TestSuite` | `agentos/schemas/results.py` | Soham | n/a |
| `LLMClient.complete(messages, json_schema) -> LLMResult` | `agentos/llm/` | Soham | `FakeLLM` (scripted replies) |
| `DocsIndex.search(query, k) -> list[Chunk]`, `read(chunk_id)`, `propose_correction(...)` | `agentos/rag/` | Ishan | `FakeDocs` (real heading chunker + keyword ranking) ✅ |
| `Workbench`: `write_spec`, `write_slot`, `write_tests`, `run_tests -> TestReport`, `register`, `call_tool` | `agentos/builder/` | Ishan | `FakeWorkbench` (scripted reports, same rules as the real one via `ToolLedger`) ✅ |
| `SimEnv`: `reset`, `snapshot`, `set_version`, `probe_get`, `verify` | `agentos/env/` | Ishan | thin wrapper over the admin API (already exists) |
| *By week 5:* `EnvManager`: `launch_app`, `launch_agent`, `status`, `logs`, `set_version`, `teardown` | `agentos/env/manager.py` | Ishan | `FakeEnvManager` (instant "ready", canned logs), so the Control API and launch screen can be built first |

**Rules for shared files:**
- `agentos/schemas/` is co-owned. Either of us can change and merge it, but the PR must say what changed and
  the other person must get a heads-up (see Working agreements), because their code depends on it.
- If you change a schema, also update the fakes and the grammar check (CLAUDE.md hard rule).

**Week 1 also:**
- Ishan: `SimEnv` (wrapping the existing admin API) and the sandbox base image.
- Soham: llama.cpp serving for the 0.8B model in compose (`llm-builder`, `llm-decider`) and `config/models.yaml`.
- Exit test: the 0.8B model returns a schema-valid action through `LLMClient` + grammar, and `SimEnv.reset()` / `verify()` work against Docker. ✅ Passed: live `-m llm` tests, `-m docker` tests, and the read-only agent solved `shopsim-platinum-maharashtra` (verifier PASS) on a clean-start Docker app.

---

## Ishan's track: Tool Factory and environment

| # | Work | PLAN § | Est. (wk) | How it's tested without Soham's parts |
|---|---|---|---|---|
| I1 | `SimEnv` wrapper + sandbox base image (`agentos-sandbox:py311`) ✅ | §6, §14 | 0.5 | against the Docker SimApp |
| I2 | Docs RAG: heading chunker, BM25 + `bge-small`, RRF, metadata | §12.1 | 1.0 | retrieval tests: query → expected page (e.g. "refund COD" → refund-policy) |
| I3 | Corrections memory: evidence check, priority retrieval, per-version store | §12.2 | 0.5 | unit tests with recorded probe events |
| I4 | Template `server.py.j2` + slot rendering + per-slot re-check | §13.3 | 0.75 | render the known-good tools |
| I5 | Static checks: ruff, AST import allowlist, banned calls, bandit | §13.5 | 0.5 | good and bad code fixtures |
| I6 | Sandbox Broker (control plane: fixed profile, bundle volumes, staging reset, timeouts) + MCP client over streamable HTTP | §14.2 | 1.5 | a hand-written MCPServer tool runs against staging through the broker; the harness has no Docker access |
| I7 | Tests-as-data runner + built-in harness tests (schema, fuzz, idempotency) + failure normalisation | §13.4 | 1.25 | the hidden reference tools must pass, and broken variants must fail |
| I8 | Registry (SQLite): versions, provenance, lifecycle, diffs | §13.7 | 0.5 | unit tests |
| I9 | Repair mechanics: frozen tests/spec, slot patching, version bumps, attempt history | §13.6 | 0.5 | scripted repair sequences |
| I10 | Prompts for the `builder`, `test_writer` and `debugger` archetypes | AGENT.md §4 | 0.5 | recorded 0.8B and 7–9B outputs |
| I11 | Reference tool set for "tool validity" (hidden) | §18.3 | 0.5 | they pass the verifier |
| I12 | AppForge: name/convention/trap sampling, data gen, docs render, objectives, solvability check, dev/test seeds | §8 | 3.0 | solvability check on 30+ seeds |
| I13 | Experiment runner: grid configs, budgets, laptop scheduling (0.8B in parallel, 7–9B sequential), resumable overnight batches, aggregation. Reuses the Env Manager headless | §18 | 1.0 | dry run with `FakeLLM` |
| I14 | **Env Manager**: per-session networks (`sim/agent/ctrl_<sid>`), app + harness containers, a fresh environment per trial (clean-start fingerprint, leak check, opt-in carry-over), harness image without `hidden/`, session lifecycle, isolation integration tests | §14.1, §17.2 | 1.0 | Docker integration tests (§14.4): harness can't reach admin, DB or internet; sessions can't see each other |
| | **Total** | | **≈ 12** | |

Stretch (whoever is ahead): ClinicSim via AppForge, the self-healing and reuse task sets.

## Soham's track: Agent brain and the demo surface

| # | Work | PLAN § | Est. (wk) | How it's tested without Ishan's parts |
|---|---|---|---|---|
| S1 | Event bus + JSONL sink + event schemas | §16.1–16.2 | 0.5 | unit tests |
| S2 | LLM serving (llama.cpp CUDA 12.8+ image for the RTX 5060; small/large VRAM profiles in compose) + `LLMClient` (grammar, accounting, response log, local-only URL guard) | §15 | 1.0 | live `@pytest.mark.llm` test + recorded replies |
| S3 | Action union + per-phase schemas + grammar compile check for the 0.8B model | §9.2, AGENT.md §2 | 0.5 | grammar compiles; 0.8B output parses |
| S4 | Agent loop, phase state machine, dispatch | §9.1, §9.3 | 1.0 | `FakeLLM` + `FakeWorkbench` + `FakeDocs` |
| S5 | Context manager (slot budgets) + observation normalisation | §9.4 | 1.0 | budget tests, golden contexts |
| S6 | Parser, repair prompts, guards (repetition, budgets, give-up), `api_probe` (GET-only) | §9.5 | 0.5 | unit tests (tests first) |
| S7 | Lead + `researcher` prompts | AGENT.md §3–4 | 0.5 | recorded outputs |
| S8 | Subagent manager: parallel asyncio, scopes, depth/concurrency limits, typed results, timeouts | §10 | 1.5 | fakes; scope-rule tests |
| S9 | Controller: rule baseline + Decision LLM (D1–D5), decision logging | §11 | 1.5 | recorded decision points |
| S10 | Naive ReAct baseline harness | §9.6 | 0.5 | same fakes |
| S11 | Control API (FastAPI): environments/sessions/results endpoints over the Env Manager, harness ↔ API link, SSE, record/replay | §17.4 | 1.0 | `FakeEnvManager` + a recorded event log |
| S12 | Frontend (Next.js): Launch screen (Launch App / Launch Agent / Run objective + status lights + logs), live run view (Agent Tree, Tool Studio, App State, Docs, Timeline, operator bar), result page, results page (§18 charts), history + replay. Streamlit fallback | §17.3 | 3.0 | runs on `FakeEnvManager` + replayed logs, no live model needed |
| | **Total** | | **≈ 12** | |

---

## Integration milestones (both of us demo together)

| When | Milestone | Proves |
|---|---|---|
| End of week 1 | **M0 Contracts** | fakes exist; 0.8B gives a valid action; `SimEnv` works |
| Week 4 | **M1 Read-only** | real harness + real RAG + `api_probe`: 7–9B answers `shopsim-platinum-maharashtra` (L1) |
| Week 6 | **M2 Tool built** | harness + Workbench + sandbox: 7–9B solves `shopsim-delay-compensation` (L3) with ≥1 repair; 0.8B solves L1–L2 |
| Week 8 | **M3 Full system** | FSD-S end to end with subagents + Decision LLM; the dashboard shows a replay |
| Week 9 | **M4 Generated apps** | AppForge seeds run through the full system; v2 self-heal on ShopSim |
| Week 10 | **M5 Demo rehearsal 1** | from the frontend only: Launch App → Launch Agent → Run objective → live run → verdict → results page; then v2 switch (PLAN §17, §19) |

At each milestone, swap the fakes for the real parts. Whoever's part breaks integration fixes it first.

## Weeks 10–12: shared work

| Work | Ishan | Soham |
|---|---|---|
| Grid runs (all on the laptop; 7–9B overnight) | runs the runner, watches jobs | fixes harness issues found in runs |
| **Decision labelling** (PLAN §11.3 needs two independent labellers) | labels ~200 decision points blind | labels the same ~200 blind |
| Analysis | success/trap/tool-validity tables, AppForge results | controller accuracy, subagent speedup, ablation table |
| Report | Methods: SimApp, AppForge, Tool Builder, RAG | Methods: harness, subagents, controller. Plus the demo section |
| Shared report sections | intro, results discussion, related work: split by subsection | |
| Demo | narrates the app, traps and tool building | drives the dashboard, the v2 switch and replay |

---

## Working agreements

- **Branches:** `ishan/<topic>` and `soham/<topic>` → PR into `main`. Keep PRs small, and give each one PLAN §
  reference (CLAUDE.md).
- **Merging:** all code goes through PRs, but **no approval is needed**. Either of us can merge any PR
  ourselves once `pytest` and `ruff` pass. Never merge red.
- **Heads-up for shared files:** if a PR changes `agentos/schemas/`, `config/` or `docker-compose.yml`,
  message the other person when you merge it, and update the fakes in the same PR, so their branch
  doesn't break silently.
- **Authorship:** every commit and push is made by Ishan or Soham, under our own git identities. AI tools
  (Claude, Codex, Copilot or any other) may help write code, but they are **never** listed as authors or
  co-authors: no `Co-Authored-By:` trailers, no "Generated with ..." lines in commits or PR descriptions.
- **Tests:** `uv run pytest` and `uv run ruff check .` must pass before merging. Never commit code
  that only works with a live model: record the responses.
- **Sync:** a 15-minute check-in twice a week. Keep a "blocked on" list at the top of the PR
  description.
- **Hidden assets:** only Ishan edits `hidden/`. Soham never needs it, and the harness must never
  import it.
- **Re-balancing:** if one track slips by more than a week, move a stretch item (ClinicSim, the Streamlit
  fallback, ablations) or I13 (experiment runner) across.
