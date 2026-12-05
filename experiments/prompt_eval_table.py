"""Compare prompt-eval runs across models (TEAM I10): one markdown row per model.

    uv run python -m experiments.prompt_eval_table [--root data/prompt_eval] RUN [RUN ...]

A RUN is `<model key>=<run dir>[+<run dir>...]` under the root, e.g.
`builder-large=part-debugger+part-test_writer+part-builder-count_customers`: a model evaluated in several
chunks (one `--evals` / `--tools` per call) is merged back into one row. A tool's test count is the most
any compared run saw (a tool whose build never ran reports 0 tests), so every row shares one denominator.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from agentos.llm import ModelsConfig


def merge(root: Path, key: str, runs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"builder": {}, "test_writer": None, "debugger": None}
    for run in runs:
        r = json.loads((root / key / run / "results.json").read_text(encoding="utf-8"))
        out["builder"].update(r["evals"].get("builder") or {})
        for e in ("test_writer", "debugger"):
            if r["evals"].get(e) and r["rates"].get(e):
                out[e] = r["rates"][e]
    return out


def tests_per_tool(merged: list[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for m in merged:
        for tool, t in m["builder"].items():
            totals[tool] = max(totals.get(tool, 0), *(rd["total"] for rd in t["rounds"]), 0)
    return totals


def row(key: str, quant: str, m: dict[str, Any], totals: dict[str, int]) -> str:
    steps = [s for tool in m["builder"].values() for s in tool["slots"]]
    clean = sum(s["check_ok_final"] for s in steps) / len(steps) if steps else 0.0
    best = sum(max((rd["passed"] for rd in t["rounds"]), default=0) for t in m["builder"].values())
    total = sum(totals.get(tool, 0) for tool in m["builder"])
    full = sum(any(rd.get("all_passed") and rd["total"] for rd in t["rounds"]) for t in m["builder"].values())
    t, d = m["test_writer"] or {}, m["debugger"] or {}

    def pct(v: float | None) -> str:
        return "-" if v is None else f"{v:.0%}"

    return (f"| {key} | {quant} | {pct(clean)} | {best}/{total} | {full}/{len(m['builder'])} | "
            f"{pct(t.get('valid'))} / {pct(t.get('soundness'))} | {pct(d.get('slot_hit'))} / {pct(d.get('cause_hit'))} |")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("data/prompt_eval"))
    parser.add_argument("--models", type=Path, default=Path("config/models.yaml"))
    parser.add_argument("runs", nargs="+")
    args = parser.parse_args(argv)
    models = ModelsConfig.load(args.models).models
    specs = [(key, runs.split("+")) for key, _, runs in (spec.partition("=") for spec in args.runs)]
    merged = [merge(args.root, key, runs) for key, runs in specs]
    totals = tests_per_tool(merged)
    print("| model | quant | builder slots clean | tests passed (best round) | tools fully passing | "
          "test writer valid / sound | debugger slot / cause |")
    print("|---|---|---|---|---|---|---|")
    for (key, _), m in zip(specs, merged, strict=True):
        print(row(key, models[key].quantization if key in models else "?", m, totals))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
