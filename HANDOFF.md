# HANDOFF.md — FORGE | Factory Control Centre

**Branch:** `feature/factory-control-centre` (branched from `soham/control-plane`)  
**Date:** 2026-12-05

## 1. Completed Work

### A. Modular Factory Simulation (`factorysim/`)
- **`factorysim/models.py`**: Pydantic v2 schemas (`Machine`, `LineState`, `Junction`, `ConveyorBelt`, `Batch`, `InventoryState`, `QCState`, `Alarm`, `FactoryMetrics`, `FactorySnapshot`).
- **`factorysim/engine.py`**: Deterministic discrete-tick electronics manufacturing simulation (`FactorySimEngine`, seeded RNG, 48-tick warmup so products move immediately on launch):
  - **Line A (Precision SMT):** `M1-SMT-A` → `M2-REFLOW-A` → `M3-AOI-A`
  - **Line B (Flexible Module):** `M4-SMT-B` → `M5-PRESS-B` → `M6-TEST-B`
  - **Routing Junctions & Crossovers:** `J1-INBOUND` (split), `J2-XOVER-1` + `C-X12` (Stage 1→2 crossover), `J3-XOVER-2` + `C-X23` (Stage 2→3 return/crossover), `J4-QC-MERGE` → `QC-1` → `FINISHED-GOODS`.
  - **Constraints:** `M2-REFLOW-A` (or any machine) fails on fault injection (`overheat`, `jam`, `power_fault`) and stays offline unless explicitly repaired. Unthrottled diversion without `J3-XOVER-2` return overflows `M6-TEST-B` (`max_queue=3`), triggering `CAPACITY_EXCEEDED` and `QC_REJECT`. Throttling feed + enabling both `J2-XOVER-1` and `J3-XOVER-2` recovers throughput cleanly (`>= 70%` baseline, `0` capacity violations, `<= 34.0 kW`, `>= 95%` QC pass rate).
- **`factorysim/api.py` & `factorysim/cli.py`**: Standalone FastAPI router/app (`/v1/factory/...`) with granular inspection & operational endpoints (`GET /state`, `/telemetry`, `/machines`, `/conveyors`, `/junctions`, `/batches`, `/inventory`, `/qc`, `/metrics`; `POST /machines/{id}/fail`, `/machines/{id}/repair`, `/junctions/{id}/route`, `/lines/{id}/throttle`, `/batches/{id}/reroute`, `/sim/tick`, `/sim/reset`, `/sim/control`). No single-endpoint auto-solve exists.
- **`factorysim/docs/*.md`**: 6-page Markdown RAG corpus (`overview.md`, `telemetry-and-alarms.md`, `routing-and-junctions.md`, `capacity-and-quality.md`, `recovery-sop.md`, `api-reference.md`).

### B. FORGE Agent Pipeline & Control API (`agentos/factory_agent.py`, `agentos/api/factory.py`)
- Mounted onto existing `create_app()` in `agentos/api/__init__.py` without altering ShopSim routes or existing tests.
- **`FactoryControlHub`**: Runs background deterministic tick loop, broadcasts `FactorySnapshot` over SSE (`GET /v1/factory/stream`), manages SQLite tool registry (`factory_tools.sqlite`), and runs FORGE chat sessions (`POST /factory/chat`, `GET /factory/chat/{id}/events` SSE, `GET /factory/tools`, `GET /factory/docs`, `POST /factory/reset`).
- **`run_factory_chat()`**:
  1. Probes live `FactorySimEngine` via ASGI `TestClient` (`GET /v1/factory/telemetry`, `/batches?status=blocked`, `/conveyors?jammed=true`).
  2. Retrieves docs via `HybridDocs` (`BM25Okapi` + deterministic `HashEmbedder` fallback on Intel macOS where `onnxruntime==1.32.0` has no wheel).
  3. Discovers 4 built-in read-only MCP tools and detects missing recovery capability (`execute_safe_line_recovery`).
  4. Renders `templates/server.py.j2`, runs real `check_slot()` (AST + Ruff + Bandit), stages against `engine.clone()` shadow twin, repairs `0.1.0 -> 0.1.1` if staging constraints fail, persists revisions in SQLite `Registry`, executes live recovery, and runs an independent deterministic verifier + local LLM-as-a-Judge (`127.0.0.1:8080/v1`, explicitly labeled `live-llm` vs `deterministic-preview` when offline).

### C. Frontend (`FORGE | Factory Control Centre` in `dashboard/`)
- **`dashboard/app/page.tsx` & `dashboard/app/factory/page.tsx`**: Render `<FactoryControlCentre />`.
- **`dashboard/app/operator/page.tsx` & `dashboard/app/replay/page.tsx`**: Preserve ShopSim `<Operator />` and static `<FactoryReplay />`.
- **`dashboard/app/isometric-factory.tsx`**: 2.5D isometric SVG factory floor with animated conveyor belts, moving SKU-colored batches, red overheating/fault indicators, upstream queue stacks, glowing blue crossover belts (`C-X12`, `C-X23`), and clickable machine telemetry.
- **`dashboard/app/factory-control-centre.tsx`**: Top KPI strip, Start/Pause/Reset/Speed/Trigger Overheat controls, machine inspector, conversational chat + live SSE execution trace with expandable technical details, and bottom tabs (Agent Architecture with live active-component highlighting, MCP Registry & Generated Tools, Testing & Evaluation).

## 2. Startup, Reset & Demo Instructions

### Prerequisites
- Python `.venv` with project deps (`fastapi`, `uvicorn`, `pydantic`, `httpx`, `jinja2`, `numpy`, `rank-bm25`, `mcp==2.3.0`, `ruff`, `bandit`, `pytest`). Note: on Intel macOS (`macosx_14_0_x86_64`), `uv sync` fails on `onnxruntime==1.32.0`; use `.venv/bin/python` directly or `uv` on Apple Silicon / Linux.
- Optional local LLM: `docker compose up -d llm-builder` (`127.0.0.1:8080`, verified working with `Qwen3.5-0.8B-Q8_0.gguf`). If offline, FORGE runs in explicitly labeled `Deterministic Preview Mode`.

### Run the Demo (2 Terminals)
1. **Terminal 1 — Control API + FactorySim + FORGE Harness:**
   ```sh
   .venv/bin/python -m experiments.control --replay-demo --port 8765
   ```
   *(Or omit `--replay-demo` if Docker ShopSim environments are also desired.)*
2. **Terminal 2 — Dashboard Frontend:**
   ```sh
   cd dashboard && npm run dev -- -p 3100
   ```
   Open `http://localhost:3100` (or use `npm run build && ./node_modules/.bin/next start -p 3100`).
3. **Standalone FactorySim API (optional):**
   ```sh
   .venv/bin/python -m factorysim.cli --port 8090
   ```

### Live Presentation Script
1. Point out continuous normal flow on Line A & Line B (`Tick #` advancing, `19.2 u/min`, `100% QC`).
2. Click **Trigger M2 Overheat** (or click `M2-REFLOW-A` -> **Inject Overheat**). Observe `M2` turn red (`104.4°C`), `C-A2` jam, upstream queues grow, and Line B keep running.
3. Click `"What's happening in the factory?"` in chat -> watch live telemetry probe + RAG doc retrieval + diagnosis.
4. Click `"Recover production without exceeding machine capacity or compromising product quality."` -> watch live SSE steps (discovery -> tool generation -> static checks -> staging shadow tests -> SQLite registration -> live crossover execution -> verifier + LLM Judge).
5. Observe `M2-REFLOW-A` stay `FAILED` while `C-X12` & `C-X23` glow blue, blocked queues drain to `0`, throughput recovers, and inspect the bottom **Agent Architecture**, **MCP Registry**, and **Testing & Evaluation** tabs.
6. Click **Reset** in the floor toolbar to restore `seed=42` and clear generated tools for another run.

## 3. Verification Results (Latest)
- `tests/factorysim/test_factorysim.py`: 5/5 passed.
- `tests/agentos/test_factory_control.py` + `tests/agentos/test_control_api.py`: 4/4 passed.
- `dashboard`: `npm run typecheck`, `npm test` (4/4), and `npm run build` passed.
- Headless Chrome verification (`localhost:3100` + `127.0.0.1:8765` + `llm-builder` `:8080`): verified batch motion (`batchMotionDetected: true`), `DEGRADED` state on `M2` overheat (`4` blocked batches), `live-llm` chat diagnosis & recovery (`RECOVERED`, `21.6 u/min`, `0` blocked, `22.1 kW`, `100.0%` QC), SQLite tool registration, and `0` browser console errors.

## 4. Remaining / Future Integration Items for Codex
- Connect `agentos/factory_agent.py` tool execution optionally to the Docker `SandboxBroker` container when Docker sandbox image (`agentos/sandbox:dev`) is built on the demo machine (currently runs static `check_slot()` + restricted in-process ASGI sandbox against `engine.clone()` for zero-Docker portability).
- Optionally enable full `WriteHarness` multi-turn `builder-large` (9B) execution on Ishan's GPU laptop by passing `FactorySim` docs + probe into `WriteHarness`.
- Populate `inspo.txt` if additional visual references are desired later.
