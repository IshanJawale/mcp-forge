"""Grid runner, scheduling, resume and aggregation (PLAN §18). No Docker or LLM except the opt-in test."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from experiments.aggregate import aggregate, bootstrap_ci, mcnemar, to_markdown
from experiments.executors import DockerExecutor, FakeExecutor
from experiments.grid import GridSpec, HarnessConfig, Trial, TrialResult, expand, load_configs
from experiments.run import main, run_grid

CONFIGS = load_configs()


def make_grid(configs=("N-S", "N-L"), objectives=("o1", "o2"), trials=2, parallel_small=2) -> GridSpec:
    return GridSpec(name="t", configs=list(configs), objectives=list(objectives), trials=trials,
                    parallel_small=parallel_small)


class Instrumented(FakeExecutor):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.inflight = 0
        self.max_by_size: dict[str, int] = {}
        self.sizes_in_order: list[str] = []

    async def execute(self, trial: Trial, config: HarnessConfig) -> TrialResult:
        self.inflight += 1
        self.max_by_size[config.size] = max(self.max_by_size.get(config.size, 0), self.inflight)
        self.sizes_in_order.append(config.size)
        await asyncio.sleep(0.01)
        try:
            return await super().execute(trial, config)
        finally:
            self.inflight -= 1


def run(coro):
    return asyncio.run(coro)


def test_expand_order_and_count():
    trials = expand(make_grid())
    assert len(trials) == 8
    assert [t.trial_id for t in trials[:3]] == ["N-S__o1__t0", "N-S__o1__t1", "N-S__o2__t0"]
    assert trials[-1].trial_id == "N-L__o2__t1"


def test_size_filter(tmp_path):
    ex = FakeExecutor()
    res = run(run_grid(make_grid(), CONFIGS, ex, tmp_path, size="small"))
    assert len(res) == 4 and {r.trial.config for r in res} == {"N-S"}
    assert len(ex.calls) == 4


def test_concurrency_limits_and_small_before_large(tmp_path):
    ex = Instrumented()
    grid = make_grid(configs=("N-L", "N-S"), parallel_small=2, trials=3)
    run(run_grid(grid, CONFIGS, ex, tmp_path))
    assert ex.max_by_size["small"] == 2
    assert ex.max_by_size["large"] == 1
    assert ex.sizes_in_order == ["small"] * 6 + ["large"] * 6


def test_resume_skips_finished(tmp_path):
    grid = make_grid()
    first = FakeExecutor()
    r1 = run(run_grid(grid, CONFIGS, first, tmp_path))
    second = FakeExecutor()
    r2 = run(run_grid(grid, CONFIGS, second, tmp_path))
    assert second.calls == [] and [r.status for r in r1] == [r.status for r in r2]
    third = FakeExecutor()
    run(run_grid(grid, CONFIGS, third, tmp_path, resume=False))
    assert len(third.calls) == 8


def test_retry_errors_reruns_only_errors(tmp_path):
    grid = make_grid()
    r1 = run(run_grid(grid, CONFIGS, FakeExecutor(error_every=3), tmp_path))
    errors = [r.trial.trial_id for r in r1 if r.status == "ERROR"]
    assert errors
    ex = FakeExecutor()
    run(run_grid(grid, CONFIGS, ex, tmp_path, retry_errors=True))
    assert sorted(ex.calls) == sorted(errors)
    ex2 = FakeExecutor()
    run(run_grid(grid, CONFIGS, ex2, tmp_path))
    assert ex2.calls == []


def test_executor_exception_becomes_error_and_batch_continues(tmp_path):
    class Boom(FakeExecutor):
        async def execute(self, trial, config):
            if trial.index == 0 and trial.objective == "o1":
                raise RuntimeError("kaput")
            return await super().execute(trial, config)

    res = run(run_grid(make_grid(), CONFIGS, Boom(), tmp_path))
    assert len(res) == 8
    errs = [r for r in res if r.status == "ERROR"]
    assert len(errs) == 2 and "kaput" in (errs[0].error or "")


def test_atomic_writes_leave_no_temp_files(tmp_path):
    run(run_grid(make_grid(), CONFIGS, FakeExecutor(), tmp_path))
    files = list((tmp_path / "t" / "trials").iterdir())
    assert len(files) == 8 and all(f.suffix == ".json" and not f.name.startswith(".") for f in files)


def _res(cfg, obj, idx, status, score=None):
    t = Trial(grid="g", config=cfg, objective=obj, index=idx, seed=1, app_version="v1")
    return TrialResult(trial=t, status=status, partial_score=score)


LEVELS = {"a": "L1", "b": "L2"}


def hand_results():
    return [_res("X", "a", 0, "PASS", 1.0), _res("X", "a", 1, "FAIL", 0.0), _res("X", "b", 0, "PASS", 1.0),
            _res("X", "b", 1, "ERROR"), _res("Y", "a", 0, "FAIL", 0.5), _res("Y", "a", 1, "FAIL", 0.0)]


def test_aggregate_numbers():
    agg = aggregate(hand_results(), LEVELS)
    x = agg["X"]
    assert (x["n"], x["passes"], x["errors"]) == (3, 2, 1)
    assert x["success_rate"] == pytest.approx(2 / 3)
    assert x["levels"]["L1"] == 0.5 and x["levels"]["L2"] == 1.0 and x["levels"]["L3"] is None
    assert x["mean_partial_score"] == pytest.approx(2 / 3)
    lo, hi = x["ci95"]
    assert lo <= x["success_rate"] <= hi
    assert aggregate(hand_results(), LEVELS) == agg
    assert agg["Y"]["success_rate"] == 0 and agg["Y"]["ci95"] == (0.0, 0.0)
    assert bootstrap_ci([]) is None
    md = to_markdown(agg)
    assert "| X | 3 |" in md and md.count("\n") == 4


def test_mcnemar_pair():
    rs = []
    for i in range(8):  # A passes all, B fails all: b=8, c=0, p = 2/2^8
        rs += [_res("A", "a", i, "PASS"), _res("B", "a", i, "FAIL")]
    rs += [_res("A", "a", 99, "ERROR"), _res("B", "a", 99, "PASS")]  # excluded
    m = mcnemar(rs, "A", "B")
    assert (m["pairs"], m["b"], m["c"]) == (8, 8, 0)
    assert m["p_value"] == pytest.approx(2 / 256)
    assert mcnemar(rs, "A", "A")["p_value"] == 1.0


def test_dry_run_cli_writes_summary(tmp_path, capsys):
    assert main(["--grid", "smoke", "--dry-run", "--results", str(tmp_path)]) == 0
    assert (tmp_path / "smoke" / "summary.md").read_text(encoding="utf-8").startswith("| config")
    assert (tmp_path / "smoke" / "summary.json").exists()
    assert "N-S__shopsim-platinum-maharashtra__t0" in capsys.readouterr().out


@pytest.mark.docker
@pytest.mark.llm
@pytest.mark.skipif(os.getenv("AGENTOS_RUN_DOCKER") != "1" or os.getenv("AGENTOS_RUN_LLM") != "1",
                    reason="set AGENTOS_RUN_DOCKER=1 and AGENTOS_RUN_LLM=1 (Docker + GPU model servers)")
def test_docker_executor_one_trial(tmp_path: Path):
    t = Trial(grid="it", config="N-S", objective="shopsim-platinum-maharashtra", index=0, seed=42,
              app_version="v1", budgets={"steps": 40})
    res = run(DockerExecutor(results_dir=tmp_path).execute(t, CONFIGS["N-S"]))
    assert res.status == "PASS", (res.error, res.answer, res.verifier)
    assert res.events_path and Path(res.events_path).exists()


def test_a_real_run_of_a_mixed_size_grid_needs_size(tmp_path, capsys):
    from experiments.run import main

    assert main(["--grid", "smoke", "--results", str(tmp_path)]) == 2  # N-S + N-L, no --size, not dry
    assert "--size" in capsys.readouterr().err


def test_aggregate_only_executes_nothing(tmp_path):
    from experiments.run import main

    assert main(["--grid", "smoke", "--dry-run", "--size", "small", "--results", str(tmp_path)]) == 0
    trials = sorted((tmp_path / "smoke" / "trials").glob("*.json"))
    assert trials and all("N-S" in p.name for p in trials)
    assert main(["--grid", "smoke", "--aggregate-only", "--results", str(tmp_path)]) == 0
    assert sorted((tmp_path / "smoke" / "trials").glob("*.json")) == trials  # no N-L trial was run
    assert (tmp_path / "smoke" / "summary.md").exists()
