# CLAUDE.md

AgentOS (AIP-2 project) studies whether **small local models (~0.8B) can learn an unseen application from its docs and build their own MCP tools**. A fake app (SimApp) runs in Docker with an API, docs (the RAG base) and realistic traps. Our from-scratch harness drives the model through research → spec → build → test → repair → execute. The model can start parallel subagents, and a local Decision LLM controls the workflow. A hidden verifier checks the app's database. We compare ~0.8B vs 4B vs 7–9B, with and without the harness; **Qwen3.5 4B Q3_K_M is the primary model** for development and the demo (PLAN §18.4c).

- **[PLAN.md](PLAN.md)** is the source of truth for architecture, schemas, experiments and roadmap. Read the relevant section first, and update it in the same change when the design moves.
- **[AGENT.md](AGENT.md)** covers the action schema, lead agent, subagent archetypes, controller and naive baseline. Read it before touching agent behaviour or prompts.
- **[TASK.md](TASK.md)** tracks progress: every task with its status (done / in progress / to do / blocked), milestones and open issues. Update its row in the same PR that changes the work.
- **[TEAM.md](TEAM.md)** gives ownership: Ishan = Tool Factory and environment (builder, sandbox, RAG, AppForge, runner, plus all GPU work: model serving, 7–9B runs, recordings, grid, demo); Soham = agent brain and demo surface (`LLMClient`, harness, subagents, controller, static checks, registry, API, dashboard). Shared contracts live in `agentos/schemas/`. All changes go through PRs that either person may merge without approval once tests pass; changes to shared contracts must update the fakes and be flagged to the other person. Build against the other track's fakes, never its half-finished code.

## Priorities
1. End-to-end on ShopSim first (PLAN §22 MVP), then AppForge, the grid and polish.
2. The harness and the Tool Builder are the core contributions. The frontend serves the demo; don't over-polish it early.
3. **End goal (PLAN §17):** a frontend with **Launch App** (test app in its own isolated Docker environment), **Launch Agent** (harness in a separate isolated Docker environment that reaches only the app's public API), **Run objective**, a live run view, the verifier verdict, and a results page. Demo and experiments use the same Env Manager.
4. Reproducibility matters as much as the features: anything that affects a run must be in the config or the seed.

## Status
- **Built:** `simapp/` (ShopSim app, admin API, CLI, verifier utils, 32-page docs, 8 objectives), `hidden/shopsim/` (verifiers, reference client + solutions, doc drift list), `tests/simapp/`, `docker/simapp.Dockerfile`, `docker-compose.yml` (SimApp + `inference` profile).
- **Built (`factorysim/` + Factory Control Centre, PLAN §17.6):** FactorySim, the demo app: a deterministic electronics-plant twin served like ShopSim (`factorysim serve`, public `/v1/factory/*` + admin API, 16-page docs, 5 objectives with fault `scenario`, hidden verifier + reference recovery tools in `hidden/factorysim/`). `agentos/apps.py` makes the harness, Env Manager, broker and control plane app-aware. The Control Centre (`agentos/api/factory.py`, `dashboard/app/factory-control-centre.tsx`) runs real sandboxed sessions through the Env Manager; `env.twin` events let replay animate the plant. See **[HANDOFF.md](HANDOFF.md)**.
- **Built in `agentos/`:** contracts + fakes (`schemas/tools.py`, `builder/`, `rag/`), `rag/hybrid.py` HybridDocs (BM25 + bge-small + RRF, the real docs index; `--docs hybrid` is the CLI default), `env/` SimEnv (reset, snapshot, version, GET probe, clean-start check, injected verifier) + Env Manager (`manager.py` contract, `FakeEnvManager`, `DockerEnvManager`: per-session app + agent environments, `run_objective`), `sandbox/service.py` broker HTTP API + `RemoteBroker`, `docker/agent.Dockerfile` (harness + broker images), `rag/corrections.py` (evidence-checked corrections), `builder/template.py` + `templates/server.py.j2` (tool template, per-slot re-check), `sandbox/` Sandbox Broker + `mcp_client/` (generated tools run hardened on `agentos_sim`, reached over MCP), `builder/runner.py` (tests-as-data runner + built-in tests), `builder/sandboxed.py` SandboxWorkbench (the real Workbench: repair limit, attempt history, per-version provenance), `docker/sandbox.Dockerfile` (locked deps), `subagents/prompts/` + `subagents/prompting.py` (builder/test_writer/debugger prompts, slot contract; scored by `experiments/prompt_eval.py`, PLAN §18.4c), and Soham's `llm/`, `events/`, `schemas/actions.py`, read-only harness, write harness, subagent workers, naive baseline, and controller traces.
- **Planned:** AppForge (`appforge/`), a live 4B FactorySim run + recording for replay, FactorySim recoveries for more machines, and experiment grid runs.
- See `simapp/README.md` before changing ShopSim. Never "fix" the intentional doc drift.

## FactorySim & Control Centre Guide (for continuing work)
Read **[HANDOFF.md](HANDOFF.md)** before modifying the factory digital twin or frontend. Key entrypoints:
- **Simulation engine:** `factorysim/engine.py` (`FactorySimEngine`) models two interconnected lines (`LINE-A`: `M1-SMT-A` → `M2-REFLOW-A` → `M3-AOI-A`; `LINE-B`: `M4-SMT-B` → `M5-PRESS-B` → `M6-TEST-B`), junctions `J1`–`J4`, crossover belts `C-X12`/`C-X23`, and `QC-1` (`bypass_allowed=False`). Unthrottled diversion without `J3-XOVER-2` return overflows `M6-TEST-B`; throttling + crossover balancing restores throughput with 0 capacity violations and `M2-REFLOW-A` kept offline.
- **Sessions:** a FactorySim session is a normal session: `POST /environments {app: factorysim, scenario}` → agent → `/sessions` (or `/factory/{env}/chat`, which maps the message to a public objective). The real write harness researches the docs, writes the tool slot by slot, tests it in the sandbox on staging, repairs, registers and executes on live; the control plane settles `settle_ticks` and runs the hidden verifier (`experiments/control.py`). No generated code runs on the host.
- **Control Centre backend** (`agentos/api/factory.py`, `FactoryControl`): twin view/SSE from the live app's admin snapshot (control plane only), operator fault/clock/reset (faults mirrored to staging; locked during a run), clock stopped and staging synced to live before a run.
- **Frontend:** `factory-control-centre.tsx` + `isometric-factory.tsx` + `factory-twin.ts` use `/control/factory/{env}/stream` (850 ms `/state` poll fallback for proxy buffering) and the session SSE. Two surfaces: Mission Control `:3100` (`/`: agent chat + step stream only, no plant view) and FactorySim Plant Operations `:3200` (`/plant`, 3D twin); `/operator` (ShopSim) and `/replay` (fixture replay) stay on :3100.
- **Intel macOS (`x86_64`) note:** `uv sync` fails on `onnxruntime==1.32.0` (no x86_64 macOS wheel); `.venv/bin/python` and `.venv/bin/pytest` are already provisioned with the working dependencies.

## Stack
Python 3.11+, `uv`, Pydantic v2, official MCP Python SDK 2.x (`MCPServer`, formerly FastMCP; streamable HTTP inside the sandbox network), our own asyncio harness (no LangGraph/LangChain), llama.cpp `llama-server` (GGUF, JSON-schema grammars, parallel slots, CUDA 12.8+ build), FastAPI + SQLite (SimApp, API), rank-bm25 + fastembed (bge-small, ONNX), Docker Compose, Next.js dashboard, pytest, ruff, bandit.

## Repo map
```
simapp/        ShopSim app (api/, seed, admin, cli), verifier utils, objectives/, docs/shopsim/ (RAG corpus)
factorysim/    FactorySim digital twin (engine.py, models.py, api.py, cli.py, docs/ RAG corpus)
appforge/      seed → AppSpec + docs + objectives + reference solutions
hidden/        reference solutions/tests — NEVER mount into harness or sandbox, NEVER index
agentos/       harness/ subagents/ controller/ rag/ builder/ sandbox/ registry/ mcp_client/ llm/ events/ naive/ api/ apps.py
templates/     MCP tool template (server.py.j2)
docker/        Dockerfiles; docker-compose.yml at root
config/        models.yaml, harness.yaml, experiments/
experiments/   grid runner, aggregation, control.py (Control API launcher)
dashboard/     Next.js frontend: Factory Control Centre (/), ShopSim Operator (/operator), Replay (/replay)
tests/         tests for simapp, factorysim, agentos, experiments
```

## Commands
Working now:
```bash
uv sync
uv run pytest                                  # all tests (no Docker/LLM needed), ~1 min
uv run ruff check .
uv run bandit -r agentos simapp experiments appforge factorysim -ll -q   # security scan; reviewed exceptions: `# nosec <id>  # reason`
uv run simapp serve                            # ShopSim: API :8000, admin :9000 (X-Admin-Token)
uv run simapp snapshot --out data/seed42.json
docker compose up -d simapp-live simapp-staging
docker compose --profile inference up -d      # CPU llama.cpp (any machine): llm-builder :8080, llm-decider :8081
docker compose -f docker-compose.yml -f docker-compose.gpu.yml --env-file config/gpu-medium.env --profile inference up -d  # GPU, Ishan's laptop: 4B primary (gpu-small.env 0.8B, gpu-large.env 9B)
uv run python -m experiments.bench_serving    # tokens/s + VRAM of the running builder
uv run python -m experiments.record --model builder-small   # recording session → tests/fixtures/llm/ (GPU laptop)
uv run python -m experiments.run --grid smoke --size small  # experiment grid (one model size per batch; --dry-run, --aggregate-only)
docker build -f docker/sandbox.Dockerfile -t agentos/sandbox:dev .
docker build -f docker/agent.Dockerfile --target harness -t agentos/harness:dev .   # + --target broker -t agentos/broker:dev
AGENTOS_RUN_DOCKER=1 uv run pytest -m docker  # SimEnv vs compose + sandbox hardening
AGENTOS_RUN_LLM=1 uv run pytest -m llm        # live model tests
uv run python -m agentos run --objective shopsim-platinum-maharashtra   # read-only agent run
uv run factorysim serve                                               # FactorySim: API :8000, admin :9000 (docker compose --profile factorysim up -d: 8100/9100, 8101/9101)
docker build -f docker/factorysim.Dockerfile -t agentos/factorysim:dev .
uv run python -m agentos run --objective factorysim-recover-m2-overheat   # FactorySim objective (inside the isolated harness)
uv run python -m experiments.control --port 8765                        # Control API on real Docker sessions (--replay-demo: recordings; --playbook: scripted demo directions, demo only)
cd dashboard && npm run dev -- -p 3100                                 # FORGE | Factory Control Centre UI
```
Planned:
```bash
uv run pytest -m "docker or llm"               # integration tests
docker compose up -d                           # + llm-builder, llm-decider, api
make reset                                     # fresh app state + empty registry/corrections
uv run agentos run --app shopsim@v1 --seed 42 --objective shopsim-refund-delayed --config FSD-S
uv run agentos generate --seed 1337 --level L3 # AppForge
uv run agentos replay <session_id>
cd dashboard && npm install && npm run dev
```

## Environment
- **Two dev machines (TEAM.md, Machines).** Ishan's Windows laptop runs everything, demo and full grid (PLAN §15.1): Core Ultra 7 255HX, 32 GB RAM, RTX 5060 Laptop 8 GB (Blackwell: llama.cpp needs CUDA ≥12.8), Docker Desktop + WSL2 with GPU support.
- Soham's Intel MacBook has **no NVIDIA GPU**: CPU-only development against fakes and recorded replies (0.8B / 1B on CPU for smoke tests only). **Never assign GPU, CUDA, 7–9B, grid or timing work to Soham**; it belongs to Ishan or runs on Ishan's laptop.
- C: is nearly full. Keep the Docker Desktop disk image, `UV_CACHE_DIR`, `HF_HOME` and GGUF files on D:.
- The Plaksha HPC has no container runtime. It is only an optional fallback for serving the large model (Slurm jobs, never the login node).
- Model checkpoints, quantisation, checksums and sampling params live only in `config/models.yaml`.
- `.env` is gitignored. The SimApp API key is a fake task credential. No real API keys are used anywhere in the project.

## Hard rules
- **Local models only, zero API spend, by default.** Never add paid or frontier LLM APIs, their SDKs, or API-key configs to the harness, `LLMClient` or the experiment grid. The one exception (Ishan's decision, 2026-12-06): an **opt-in, off-by-default Baseten cloud toggle** in Mission Control for demos when the GPU is busy. It is not an SDK: `agentos/llm/gateway.py` is a stdlib relay in its own container that holds `BASETEN_API_KEY` (from the gitignored `.env`), so the harness stays on the internal network and never sees the key; `AgentRequest.provider` (`local` default | `baseten`) selects it. Experiment grids and recordings stay local-only so results remain reproducible and free. `LLMClient` talks only to local OpenAI-compatible servers (llama.cpp; the optional HPC fallback) listed in `config/models.yaml`. Builder = Qwen3.5 (4B Q3_K_M primary; ~0.8B and 9B for comparison); decision LLM = Llama 3.2 1B (alt 3B); extension: the local decision model Laya, fine-tuned on our decision points (PLAN §11.4, onnxruntime in-process). Cost is controlled through step/token/GPU-hour budgets.
- **Generated code never runs on the host.** Only in sandbox containers on the session's internal sim network (no internet), started by the Sandbox Broker. The harness never gets Docker access.
- **Every trial starts from scratch:** fresh app, harness and sandbox containers, with the clean start verified (PLAN §14.1). Carry-over happens only when the experiment config names it.
- The agent must never access the SimApp DB, admin port, verifier or `hidden/`. Keep it that way in compose files, mounts and RAG indexing.
- `api_probe` stays GET-only. Writes to the live app happen only through registered tools; tests run only against staging.
- Don't weaken integrity mechanisms to make runs pass: tests and spec are frozen during repair, doc corrections need evidence, and the verifier is deterministic and LLM-free.
- Every LLM call, action, decision and tool event goes through the event bus (PLAN §16), never `print`. Replay depends on it.
- All model-facing structures are Pydantic models; their JSON Schemas drive the grammars. If you change a schema, check that the grammar still compiles and that the 0.8B model still produces valid output.
- Determinism: SimApp limits count requests, not seconds; fixed seeds everywhere; no wall-clock or randomness without a seed.
- AppForge test seeds are not used during development.
- Consistent terms: phases (`RESEARCH … SUBMIT`), configs (`N-S … FSD-L`), trap IDs (`TRAP-*`), archetypes (`researcher/builder/test_writer/debugger`), decisions (`D1–D5`).

## Conventions
- **Git authorship:** commits and pushes belong to Ishan or Soham only. Never add `Co-Authored-By:` trailers or "Generated with" lines for Claude, Codex or any other AI tool, in commit messages or PR descriptions.
- Type hints everywhere; async for I/O; small pure functions in the harness so it can be unit-tested with fake LLM responses.
- Tests first for: action parsing/guards, context budgeting, verifier, traps, tests-as-data runner, sandbox static checks, subagent scope rules.
- LLM-dependent tests use recorded responses (replay log); live-model tests are marked `@pytest.mark.llm`.
- Prompts live in `agentos/**/prompts/*.md`, follow the AGENT.md skeletons, and stay short (small-model budget).
- Keep changes small, and reference the PLAN.md section they implement.
- **CI (GitHub Actions):** `ci.yml` runs ruff, bandit, pytest (3.11 + 3.12) and policy checks (no `hidden` imports or mounts, no LLM SDKs in `uv.lock`, no AI co-author lines) on every PR; `docker.yml` builds the images and runs the `docker` tests when container-related paths change (or by hand). Keep both green before merging.
