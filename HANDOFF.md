# HANDOFF.md — FORGE | Factory Control Centre

FactorySim is the live demo app (PLAN §17.6). The Control Centre drives **real, sandboxed agent sessions**. Generated code never runs on the host: tools are tested in the Sandbox Broker against staging, then executed on live. The deterministic hidden verifier judges the result. The scripted pipeline that used to live in `agentos/factory_agent.py` has been removed; it ran generated code with host `exec` and emitted fixed events.

## 1. What is where
- **App server** (`factorysim/`):
  - `engine.py`: the twin. LINE-A M1→M2→M3, LINE-B M4→M5→M6, junctions J1–J4, crossovers, QC-1.
  - `state.py`: `FactoryState`, `fresh_snapshot`, scenario replay.
  - `server.py`: public `/v1/factory/*`. `X-API-Key`, idempotent POSTs, a write advances one tick only if it changes the plant, GETs never advance time.
  - `admin.py`: SimEnv routes plus fault, scenario, tick and clock.
  - `cli.py`: `factorysim serve`.
  - `docs/`: 16-page RAG corpus.
  - `objectives/factorysim.yaml`: 3 answer and 2 recovery objectives with a fault `scenario` and `settle_ticks`.
- **Hidden** (`hidden/factorysim/`): the verifier and reference recovery tools. Never mount, index or import them from `agentos/`.
- **Wiring:**
  - `agentos/apps.py` holds the per-app image, key, docs and objectives.
  - `FactoryProbe` is the agent's GET-only `api_probe`.
  - SimEnv runs a scenario-aware clean start and settles the plant before `verify`.
  - `AppRequest.scenario` sets the fault scenario at launch.
- **Control Centre backend** (`agentos/api/factory.py`, `FactoryControl`):
  - Twin `GET /factory/{env}/state` and SSE `/factory/{env}/stream` come from the live admin snapshot, with layout re-added.
  - Operator actions: `POST /factory/{env}/fault`, which records the fault and mirrors it to staging; `clock`; `reset`. All return 409 during a run.
  - `POST /factory/{env}/chat` maps the message to a public objective and starts a normal session.
  - `GET /factory/{env}/tools` lists the session's registry.
  - Before a run, the clock is stopped and staging is synced to live. During a run, `env.twin` events go into the session log.
- **Launcher** (`experiments/control.py`): runs the objective in the isolated harness, settles the plant, then calls the hidden verifier. `--replay-demo` plays recordings (`tests/fixtures/llm/manifest.json`), and `env.twin` events animate the plant.
- **Frontend, two independent surfaces** (same `dashboard/` code, separate servers and build dirs):
  - **FORGE landing page** `:3100`, route `/`: `app/landing/`. A scroll-pinned story over the exported line model (`line-stage.tsx` scrubs the GLB's M2 film and a blueprint-to-render reveal; beats in `story.ts`), then why it matters, the architecture, results and a CTA. All copy and numbers live in `content.ts`; keep them in step with TASK.md/PLAN results. A light/dark toggle (`app/theme.tsx`, tokens in `app/theme.css`, `forge-theme` in localStorage) applies only under `.forge` roots (landing page and Mission Control); the plant app keeps its own palette.
  - **FORGE Mission Control** `:3100` (`npm run dev -- -p 3100`), route `/mission`: `app/mission/`. The agent side only: a chat, and under each request the run as a step stream, one line per step (docs scanned, subagents launched and what they found, the MCP tool designed and what it is for, each slot written with its static check, sandbox test results with the failing test and why, repairs, rejected actions, live calls, the verifier verdict). `steps.ts` derives the lines purely from real events (tests in `tests/steps.test.ts`); click a line for details. It never draws or polls the plant: the plant is a separate app in its own isolated environment, and `/plant` and `/factory` on :3100 redirect to :3200 (`FORGE_PLANT_URL`).
  - **FactorySim Plant Operations** `:3200` (`npm run dev:plant -- -p 3200`), route `/plant`: the application alone (machines, clock, fault injection, alarms). Uses only `/control/factory/*` and `/environments`; no agent/session/chat code.
    - Floor view "3D model" (default): `plant/line-model.tsx` shows the Blender model (`blender/`, exported to `public/models/`) driven live by the snapshot. `plant/line-live.ts` (pure, tested in `tests/line-live.test.ts`) maps engine conveyors, queues, machines and QC onto the model. Totes move along the belts, queue and pile up in front of a stopped machine; belts stop when jammed or the clock stops; a failed machine freezes with a red stack light and alarm glow (overheat also smokes and raises the M2 OVERHEAT board); crossovers light up and the reroute sign rises while C-X12 is in use. "Schematic" is the older `Factory3D`.
    - Controls: Launch plant (no plant attached), Start/Pause sim, speed, Create issue (machine + overheat/jam/power fault), Reset.
    - No Docker needed to try it: `uv run python -m experiments.control --port 8765 --replay-demo` runs the plant in-process.
  - Old combined UI kept at `/factory`; also `/operator` (ShopSim), `/replay`.

## 2. Run the demo (Ishan's laptop)
```sh
docker build -f docker/factorysim.Dockerfile -t agentos/factorysim:dev .
docker build -f docker/sandbox.Dockerfile -t agentos/sandbox:dev .
docker build -f docker/agent.Dockerfile --target harness -t agentos/harness:dev .
docker build -f docker/agent.Dockerfile --target broker -t agentos/broker:dev .
docker compose -f docker-compose.yml -f docker-compose.gpu.yml --env-file config/gpu-medium.env --profile inference up -d
uv run python -m experiments.control --port 8765        # real Docker sessions (add --replay-demo for recordings)
cd dashboard && npm run dev -- -p 3100                   # open http://localhost:3100
```
Flow:
1. Pick an objective card. This launches an isolated environment with its fault, then the agent.
2. Ask in chat, or click the objective, to start a session.
3. Watch the real event timeline: research, spec, slot-by-slot build, sandbox tests, repair, register, execute.
4. Read the verifier verdict and the tools tab.

One session per environment: tear down and launch again for another run.

## 3. Verification
- `tests/factorysim/`: server, docs, verifier, Docker. `test_env_docker.py` runs both reference recoveries end to end in fresh environments, ending with a hidden verifier PASS.
- `tests/agentos/test_apps.py`, `tests/agentos/test_factory_control.py`: app-awareness, twin view, mirrored faults, operator locks, staging sync, chat mapping, `env.twin` events, replay.
- `dashboard`: `npx tsc --noEmit`, `npm test`, `npm run build`.

## 3b. Cloud models (Baseten, opt-in)
- Mission Control launch screen has a **Local GPU / Baseten cloud** toggle (remembered in the browser). Default is local; the cloud option is disabled until a key is configured.
- Setup: put `BASETEN_API_KEY` (and optionally `BASETEN_MODEL`, `BASETEN_MAX_CONCURRENCY`, `BASETEN_MIN_INTERVAL_S`) in the gitignored `.env` (template: `.env.example`), then **restart the Control API**. List usable slugs with `uv run python -m agentos.llm.gateway --list-models`.
- How it works: `AgentRequest.provider="baseten"` makes `DockerEnvManager.launch_agent` start a per-session **gateway** container (`agentos/llm/gateway.py`, stdlib only, harness image, read-only, no caps) on the default bridge, and attach it to the internal agent network as `llm-builder` / `llm-decider` instead of the llama.cpp containers. The key reaches only that container (`-e BASETEN_API_KEY`, by name); the harness, `LLMClient` and `config/models.yaml` are unchanged. The gateway pins the host to `https://*.baseten.co`, forwards an allow-list of fields, overrides `model` with `BASETEN_MODEL`, spaces and retries calls (429/5xx, Retry-After) and falls back to a prompt-level schema if the model rejects `response_format`.
- Cloud models are wordier and chattier than the 4B the harness was tuned for, so the gateway multiplies `max_tokens` (`BASETEN_MAX_TOKENS_FACTOR`, default 2, ceiling 8192) and keeps only the first JSON value of a structured reply (the model otherwise appends a second action, which the harness rejects as invalid JSON). Cloud runs need bigger budgets than the defaults (pass `budgets`, e.g. tokens 250000, steps 160); at 60k tokens a gpt-oss-120b run is cut off in REPAIR.
- First cloud runs (factorysim-recover-m2-overheat, gpt-oss-120b, FSD-S): research, spec, build and test all work; no run has passed the hidden verifier yet. Failure modes seen: invented token-refresh auth that retried 401 forever; a tool that only returns a plan; the lead rewriting `tool_body` over and over in REPAIR without calling `start_tests`. The last one is lead/prompt behaviour (agent side).
- To test harness changes without retagging the shared image: `docker build -f docker/agent.Dockerfile --target harness -t agentos/harness:<tag> .` then start the Control API with `AGENTOS_HARNESS_IMAGE=agentos/harness:<tag>`.
- Not verified: Baseten's free tier and rate limits (third-party sources disagree; billing is per token). Use a slug your plan covers and tune the two throttle variables. Cloud runs are for demos only; grids and recordings stay local.
- Shared contract: `AgentRequest.provider` (agentos/env/manager.py) is new. Soham: `FakeEnvManager` just stores it.

## 4. Mission Control: remaining integration
- No LLM-judge events exist in the backend yet; when a judge emits events, add a line kind for them in `steps.ts`.
- Routine `continue` decisions are hidden from the step stream; other decisions show with their `source` (rules today, LLM later).
- Replay recordings are failed 4B runs (budget_exhausted); a successful live recording would make the best demo.

## 5. Next
- A live 4B (`builder-medium`) run on `factorysim-recover-m2-overheat`, recorded into the replay manifest.
- Recoveries for more machines: M6 has no safe recovery in the engine today.
- `SimEnv.fault()` / `clock()` helpers, so `FactoryControl` doesn't call `_admin_call` directly.
