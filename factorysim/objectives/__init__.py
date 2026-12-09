"""Public FactorySim objective definitions (task text, scenario, settle ticks; no verification logic)."""

from __future__ import annotations

from pathlib import Path

import yaml


def load_objectives(app: str = "factorysim") -> dict[str, dict]:
    data = yaml.safe_load(Path(__file__).with_name(f"{app}.yaml").read_text(encoding="utf-8"))
    return {o["id"]: o for o in data["objectives"]}
