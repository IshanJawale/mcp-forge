"""Trial executors (PLAN §18, TEAM I13): the Docker one for real runs, a deterministic fake for tests."""

from __future__ import annotations

import random
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentos.env.docker_manager import DockerEnvManager
from agentos.env.manager import AgentRequest, AppRequest
from experiments.grid import HarnessConfig, Trial, TrialResult
from simapp.objectives import load_objectives


def _hidden_verify(objective_id: str, before: Any, after: Any, answer: Any = None) -> Any:
    from hidden.shopsim.objectives import verify  # experiments may import hidden; agentos never does

    return verify(objective_id, before, after, answer)


class DockerExecutor:
    """Runs one trial in a fresh app + agent environment and verifies it with the hidden verifier.

    Each trial selects the CLI harness and enables the configured write controller and researchers.
    Read-only tasks retain the same public answer workflow.

    Events: the manager copies the run log to `<manager results_dir>/<env_id>/<objective>.jsonl`; it is then
    moved to `results_dir/events/<trial_id>/` (the manager's directory is not mutated, so concurrent small
    trials sharing one manager cannot race).
    """

    def __init__(self, manager: DockerEnvManager | None = None, *, verify: Callable[..., Any] = _hidden_verify,
                 results_dir: Path) -> None:
        self._results_dir = results_dir
        self._mgr = manager or DockerEnvManager(results_dir=results_dir / "events" / "_raw")
        self._verify = verify

    async def execute(self, trial: Trial, config: HarnessConfig) -> TrialResult:
        start = time.monotonic()
        res = TrialResult(trial=trial, status="ERROR")
        mgr, env, step = self._mgr, None, "launch_app"
        try:
            st = await mgr.launch_app(AppRequest(seed=trial.seed, version=trial.app_version))
            env = st.env_id
            if st.state == "ERROR":
                raise RuntimeError(st.error or "launch failed")
            step = "launch_agent"
            st = await mgr.launch_agent(env, AgentRequest(model=config.model, config=config.name,
                                                          budgets=trial.budgets))
            if st.state == "ERROR":
                raise RuntimeError(st.error or "launch failed")
            step = "snapshot_before"
            before = await mgr.simenv(env, "live").snapshot()
            step = "run_objective"
            is_write = load_objectives()[trial.objective]["kind"] == "action"
            run = await mgr.run_objective(env, trial.objective, model=config.model, mode=config.harness,
                                          decision_model=is_write and config.controller == "llm",
                                          research_subagents=is_write and config.subagents)
            res.run_status, res.answer = run.status, run.answer
            if run.events_path:
                dest = self._results_dir / "events" / trial.trial_id / Path(run.events_path).name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(run.events_path, dest)
                res.events_path = str(dest)
            if run.error:
                raise RuntimeError(run.error)
            step = "verify"
            after = await mgr.simenv(env, "live").snapshot()
            v = self._verify(trial.objective, before, after, run.answer)
            res.verifier, res.partial_score = v.model_dump(), v.score
            res.status = "PASS" if v.success else "FAIL"
        except Exception as exc:  # noqa: BLE001 - any failure is an infrastructure ERROR result
            res.status, res.error = "ERROR", f"{step}: {str(exc)[-300:]}"
        finally:
            if env is not None:
                try:
                    left = await mgr.teardown(env)
                    if left and res.status != "ERROR":
                        res.status, res.error = "ERROR", f"teardown leftovers: {', '.join(left)[:200]}"
                except Exception as exc:  # noqa: BLE001
                    if res.status != "ERROR":
                        res.status, res.error = "ERROR", f"teardown: {str(exc)[-300:]}"
            res.duration_s = round(time.monotonic() - start, 3)
        return res


class FakeExecutor:
    """Deterministic, no I/O. Status comes from `Random(trial.run_seed)` against the config's pass rate."""

    def __init__(self, pass_rate: dict[str, float] | None = None, *, error_every: int = 0) -> None:
        self.pass_rate = pass_rate or {}
        self.error_every = error_every
        self.calls: list[str] = []

    async def execute(self, trial: Trial, config: HarnessConfig) -> TrialResult:
        self.calls.append(trial.trial_id)
        n = len(self.calls)
        if self.error_every and n % self.error_every == 0:
            return TrialResult(trial=trial, status="ERROR", error="fake: injected error")
        ok = random.Random(trial.run_seed).random() < self.pass_rate.get(config.name, 0.5)
        return TrialResult(trial=trial, status="PASS" if ok else "FAIL", run_status="submitted",
                           partial_score=1.0 if ok else 0.0, duration_s=0.0)
