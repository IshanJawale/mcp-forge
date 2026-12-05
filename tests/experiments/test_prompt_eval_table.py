"""experiments.prompt_eval_table: chunked runs merge into one row with a shared test denominator."""

from __future__ import annotations

import json
from pathlib import Path

from experiments.prompt_eval_table import main


def _write(root: Path, key: str, run: str, results: dict) -> None:
    out = root / key / run
    out.mkdir(parents=True)
    (out / "results.json").write_text(json.dumps(results), encoding="utf-8")


def _tool(passed: int, total: int, ok: list[bool]) -> dict:
    return {"slots": [{"check_ok_final": v} for v in ok],
            "rounds": [{"passed": passed, "total": total, "all_passed": passed == total}]}


def test_merges_chunks_and_shares_denominator(tmp_path: Path, capsys) -> None:
    models = tmp_path / "models.yaml"
    models.write_text(
        "models:\n"
        "  a:\n    model: a\n    base_url: http://127.0.0.1:8080/v1\n    checkpoint: a.gguf\n    quantization: Q8_0\n"
        "  b:\n    model: b\n    base_url: http://127.0.0.1:8080/v1\n    checkpoint: b.gguf\n    quantization: Q2_K\n",
        encoding="utf-8")
    root = tmp_path / "pe"
    _write(root, "a", "dbg", {"evals": {"debugger": [1]}, "rates": {"debugger": {"slot_hit": 1.0, "cause_hit": 0.5}}})
    _write(root, "a", "b1", {"evals": {"builder": {"x": _tool(3, 7, [True, False])}}, "rates": {}})
    _write(root, "a", "b2", {"evals": {"builder": {"y": _tool(8, 8, [True, True])}}, "rates": {}})
    # b never got a build of y to run its tests: total 0 there, but the row still counts y's 8 tests
    _write(root, "b", "all", {"evals": {"builder": {"x": _tool(1, 7, [False, False]), "y": _tool(0, 0, [False, True])},
                                        "test_writer": {"x": {}}},
                              "rates": {"test_writer": {"valid": 1.0, "soundness": None}}})

    assert main(["--root", str(root), "--models", str(models), "a=dbg+b1+b2", "b=all"]) == 0
    rows = capsys.readouterr().out.strip().splitlines()[2:]
    assert rows[0] == "| a | Q8_0 | 75% | 11/15 | 1/2 | - / - | 100% / 50% |"
    assert rows[1] == "| b | Q2_K | 25% | 1/15 | 0/2 | 100% / - | - / - |"
