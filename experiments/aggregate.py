"""Aggregate trial results into the headline table (PLAN §18). Stdlib only, deterministic."""

from __future__ import annotations

import math
import random
from collections import defaultdict

from experiments.grid import TrialResult

LEVELS = ("L1", "L2", "L3", "L4")


def _rate(passes: int, n: int) -> float | None:
    return passes / n if n else None


def bootstrap_ci(outcomes: list[int], resamples: int = 2000, alpha: float = 0.05) -> tuple[float, float] | None:
    """Percentile bootstrap CI of the mean of 0/1 outcomes, seeded with Random(0)."""
    if not outcomes:
        return None
    rng = random.Random(0)
    n = len(outcomes)
    means = sorted(sum(rng.choices(outcomes, k=n)) / n for _ in range(resamples))
    lo = means[int(resamples * alpha / 2)]
    hi = means[min(resamples - 1, int(resamples * (1 - alpha / 2)))]
    return lo, hi


def aggregate(results: list[TrialResult], levels: dict[str, str]) -> dict:
    by_cfg: dict[str, list[TrialResult]] = defaultdict(list)
    for r in results:
        by_cfg[r.trial.config].append(r)
    out: dict[str, dict] = {}
    for cfg, rs in by_cfg.items():
        valid = [r for r in rs if r.status != "ERROR"]
        outcomes = [1 if r.status == "PASS" else 0 for r in valid]
        per_level: dict[str, float | None] = {}
        for lv in LEVELS:
            sub = [1 if r.status == "PASS" else 0 for r in valid if levels.get(r.trial.objective) == lv]
            per_level[lv] = _rate(sum(sub), len(sub))
        scores = [r.partial_score for r in valid if r.partial_score is not None]
        out[cfg] = {
            "n": len(valid), "passes": sum(outcomes), "errors": len(rs) - len(valid),
            "success_rate": _rate(sum(outcomes), len(outcomes)),
            "ci95": bootstrap_ci(outcomes),
            "levels": per_level,
            "mean_partial_score": sum(scores) / len(scores) if scores else None,
        }
    return out


def mcnemar(results: list[TrialResult], config_a: str, config_b: str) -> dict:
    """Paired by (objective, index) on non-ERROR trials. b: A pass / B fail; c: A fail / B pass."""
    def table(cfg: str) -> dict[tuple[str, int], bool]:
        return {(r.trial.objective, r.trial.index): r.status == "PASS"
                for r in results if r.trial.config == cfg and r.status != "ERROR"}

    a, bb = table(config_a), table(config_b)
    keys = a.keys() & bb.keys()
    b = sum(1 for k in keys if a[k] and not bb[k])
    c = sum(1 for k in keys if not a[k] and bb[k])
    n = b + c
    if n == 0:
        p = 1.0
    else:
        tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2**n
        p = min(1.0, 2 * tail)
    return {"pairs": len(keys), "b": b, "c": c, "p_value": p}


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x * 100:.0f}%"


def to_markdown(agg: dict) -> str:
    lines = ["| config | n | success (95% CI) | L1 | L2 | L3 | L4 | errors |",
             "|---|---|---|---|---|---|---|---|"]
    for cfg, a in agg.items():
        ci = a["ci95"]
        succ = "-" if a["success_rate"] is None else f"{_pct(a['success_rate'])} ({_pct(ci[0])}-{_pct(ci[1])})"
        lv = " | ".join(_pct(a["levels"].get(level)) for level in LEVELS)
        lines.append(f"| {cfg} | {a['n']} | {succ} | {lv} | {a['errors']} |")
    return "\n".join(lines) + "\n"
