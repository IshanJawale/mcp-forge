# experiments

Ishan: grid runner, aggregation, notebooks (PLAN §18).

- `grid.py`: contract (configs, grids, trials, results, `Executor`).
- `executors.py`: `DockerExecutor` (fresh app + agent env per trial, hidden verifier, always teardown) and `FakeExecutor` (deterministic, tests and `--dry-run`).
- `run.py`: scheduling, resume, atomic per-trial result files `<results>/<grid>/trials/<trial_id>.json`.
- `aggregate.py`: per-config success rate (ERRORs excluded, counted separately), per-level rates, bootstrap 95% CI, McNemar.

```bash
uv run python -m experiments.run --grid smoke --dry-run --results data/experiments   # fake executor
uv run python -m experiments.run --grid headline --size small                        # real, one size per batch
uv run python -m experiments.run --grid headline --size large --retry-errors         # resume; rerun ERRORs only
```
Flags: `--no-resume` reruns everything; `--aggregate-only` summarises what is on disk and executes nothing (use it to combine the small and large batches). Writes `<results>/<grid>/summary.json` and `summary.md`. A real run of a grid with both sizes refuses to start without `--size`.

One size per batch: only one builder model fits the GPU at a time (`config/gpu-small.env` or `gpu-large.env`), so start the matching model servers, then run `--size small` or `--size large`. Small trials run `parallel_small` at a time, large ones one at a time.

The CLI harness currently uses only `config.model`; harness/subagents/controller settings take effect once the full harness lands.
