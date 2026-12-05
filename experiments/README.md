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

## Prompt eval (TEAM I10, PLAN §18.4c)
Scores the builder, test_writer and debugger prompts against hidden reference tools. Needs Docker (sandbox on staging) and a served model.
```bash
uv run python -m experiments.prompt_eval --model builder-small --evals builder,test_writer,debugger --repairs 2 --name run1
uv run python -m experiments.prompt_eval --model builder-large --evals builder --tools count_customers --name part-1  # one chunk
uv run python -m experiments.prompt_eval_table builder-small=run1 builder-large=part-1+part-2                       # compare
```
Output goes to `data/prompt_eval/<model>/<name>/`: `results.json`, `events.jsonl` and `summary.md`. On the laptop, keep each call under ~10 min (one `--evals`, or a few `--tools`) so a low-memory reap loses at most one chunk. `quant-*` and `ollama-coder30b-*` in `config/models.yaml` are the quantization study entries.
