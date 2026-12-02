# SimApp: ShopSim

ShopSim is the simulated application that AgentOS agents have to learn and operate (PLAN.md §6–7).
It is a deterministic, seeded Indian e-commerce marketplace with a realistic partner API,
31 pages of documentation (some of it deliberately wrong), and traps that make naive tools fail.

## Run it

```bash
uv run simapp serve                       # public API :8000, admin API :9000 (seed 42, v1, live)
uv run simapp serve --seed 7 --version v2 --role staging --port 8001 --admin-port 9001
uv run simapp snapshot --out data/shopsim_seed42.json
docker compose up -d simapp-live simapp-staging   # live :8000/:9000, staging :8001/:9001 on 127.0.0.1
```

Admin API (operator only; header `X-Admin-Token`, env `SIMAPP_ADMIN_TOKEN`, default `admin-dev-token`):

| Endpoint | Purpose |
|---|---|
| `GET /admin/health` | liveness, no token |
| `GET /admin/config` | current `SimAppConfig` |
| `POST /admin/reset` | fresh state; optional overrides, e.g. `{"seed": 7, "traps": {"rate_limit": false}}` |
| `POST /admin/version` | `{"version": "v2"}`: the demo's "deploy v2" switch |
| `GET /admin/snapshot` | full DB snapshot for the verifier |
| `GET /admin/stats` | request counters, 503s injected, replays, 429s, expired-token hits |

## Layout

| Path | What |
|---|---|
| `config.py` | `SimAppConfig` / `TrapConfig`: every knob that affects a run |
| `seed.py` | deterministic data generator, including the planted scenario rows behind each objective |
| `db.py` | schema (17 tables), ID formats, snapshot |
| `state.py` | per-instance state: DB, simulated clock, tokens, rate-limit window, idempotency store |
| `api/` | public FastAPI app: context (auth, limits, idempotency, pagination), presenters (v1/v2), routes |
| `admin.py`, `cli.py` | admin API and the `simapp` command |
| `verifier.py` | snapshot diff + allowed-side-effect checking |
| `objectives/shopsim.yaml` | the 8 public objectives (task text only) |
| `docs/shopsim/` | the documentation and RAG corpus |

Verifiers, reference solutions and the drift list live in `hidden/shopsim/`. They are never
mounted into the harness or sandbox, and never indexed.

## Rules for changing ShopSim

- Determinism: same seed, same data. `tests/simapp/test_seed.py` checks this.
- Every objective must stay solvable through the public API: `tests/simapp/test_objectives.py`
  runs each reference solution against the hidden verifier.
- Don't "fix" the intentional doc drift (`hidden/shopsim/doc_drift.yaml`, guarded by
  `tests/simapp/test_docs.py`).
- Docs must not mention the admin API, the verifier or trap internals.
