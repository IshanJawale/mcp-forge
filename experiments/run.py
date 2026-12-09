"""Grid runner (PLAN §18, TEAM I13): expand, schedule, resume, write one JSON per trial, aggregate.

One GPU profile is loaded at a time, so a batch runs one size (`--size small|medium|large`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from experiments.aggregate import aggregate, to_markdown
from experiments.grid import (
    CONFIG_DIR,
    Executor,
    GridSpec,
    HarnessConfig,
    Size,
    Trial,
    TrialResult,
    expand,
    load_configs,
    load_grid,
)


def trial_path(results_dir: Path, grid: str, trial: Trial) -> Path:
    return results_dir / grid / "trials" / f"{trial.trial_id}.json"


def write_result(path: Path, result: TrialResult) -> None:
    """Atomic: temp file in the same directory, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(result.model_dump_json(indent=2))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_result(path: Path) -> TrialResult | None:
    try:
        return TrialResult.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # unreadable: treat as not done


async def run_grid(grid: GridSpec, configs: dict[str, HarnessConfig], executor: Executor, results_dir: Path, *,
                   size: Size | None = None, resume: bool = True, retry_errors: bool = False,
                   progress: Callable[[TrialResult], None] | None = None) -> list[TrialResult]:
    trials = [t for t in expand(grid) if size is None or configs[t.config].size == size]
    done: dict[str, TrialResult] = {}
    todo: list[Trial] = []
    for t in trials:
        old = load_result(trial_path(results_dir, grid.name, t)) if resume else None
        if old is not None and not (retry_errors and old.status == "ERROR"):
            done[t.trial_id] = old
        else:
            todo.append(t)

    async def one(t: Trial) -> None:
        try:
            res = await executor.execute(t, configs[t.config])
        except Exception as exc:  # noqa: BLE001 - never kill the batch
            res = TrialResult(trial=t, status="ERROR", error=f"executor: {type(exc).__name__}: {str(exc)[-300:]}")
        write_result(trial_path(results_dir, grid.name, t), res)
        done[t.trial_id] = res
        if progress:
            progress(res)

    small = [t for t in todo if configs[t.config].size in {"small", "medium"}]  # 4 parallel slots each
    large = [t for t in todo if configs[t.config].size == "large"]
    sem = asyncio.Semaphore(grid.parallel_small)

    async def guarded(t: Trial) -> None:
        async with sem:
            await one(t)

    await asyncio.gather(*(guarded(t) for t in small))
    for t in large:  # strictly one at a time
        await one(t)
    return [done[t.trial_id] for t in trials]


def validate(grid: GridSpec, configs: dict[str, HarnessConfig], known_objectives: set[str]) -> list[str]:
    problems = [f"unknown config {c!r} (see config/experiments/configs.yaml)" for c in grid.configs
                if c not in configs]
    problems += [f"unknown objective {o!r}" for o in grid.objectives if o not in known_objectives]
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m experiments.run", description=__doc__)
    ap.add_argument("--grid", required=True)
    ap.add_argument("--size", choices=["small", "medium", "large"])
    ap.add_argument("--results", type=Path, default=Path("data/experiments"))
    ap.add_argument("--dry-run", action="store_true", help="use the FakeExecutor (no Docker, no LLM)")
    ap.add_argument("--retry-errors", action="store_true")
    ap.add_argument("--no-resume", action="store_true")
    ap.add_argument("--aggregate-only", action="store_true",
                    help="summarise the results already on disk; execute nothing")
    args = ap.parse_args(argv)

    from hidden.shopsim.objectives import objectives

    objs = objectives()
    try:
        configs = load_configs()
        grid = load_grid(args.grid, CONFIG_DIR)
    except (OSError, ValueError) as exc:
        print(f"error: cannot load grid {args.grid!r}: {exc}", file=sys.stderr)
        return 2
    problems = validate(grid, configs, set(objs))
    if problems:
        print(f"error: grid {grid.name!r} is invalid:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2

    sizes = {configs[c].size for c in grid.configs}
    if not (args.dry_run or args.aggregate_only) and args.size is None and len(sizes) > 1:
        # Only one builder model is loaded on the GPU at a time: running both sizes in one batch would
        # silently run the other size's trials on the wrong model.
        print(f"error: grid {grid.name!r} mixes sizes {sorted(sizes)}; pass --size small|large "
              "(and start the matching GPU profile), or --aggregate-only to summarise", file=sys.stderr)
        return 2

    if args.aggregate_only:
        found = [load_result(trial_path(args.results, grid.name, t)) for t in expand(grid)
                 if args.size is None or configs[t.config].size == args.size]
        results = [r for r in found if r is not None]
        print(f"{len(results)} of {len(found)} trials have results", flush=True)
        return _summarise(results, objs, args.results / grid.name)

    if args.dry_run:
        from experiments.executors import FakeExecutor

        executor: Executor = FakeExecutor()
    else:
        from experiments.executors import DockerExecutor

        executor = DockerExecutor(results_dir=args.results / grid.name)

    count = 0

    def progress(r: TrialResult) -> None:
        nonlocal count
        count += 1
        print(f"[{count}] {r.trial.trial_id}: {r.status} ({r.duration_s:.1f}s)" + (f" {r.error}" if r.error else ""),
              flush=True)

    results = asyncio.run(run_grid(grid, configs, executor, args.results, size=args.size,
                                   resume=not args.no_resume, retry_errors=args.retry_errors, progress=progress))
    return _summarise(results, objs, args.results / grid.name)


def _summarise(results: list[TrialResult], objs: dict, out: Path) -> int:
    agg = aggregate(results, {oid: o.level for oid, o in objs.items()})
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(agg, indent=2), encoding="utf-8")
    md = to_markdown(agg)
    (out / "summary.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
