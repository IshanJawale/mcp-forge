"""Public objective definitions (task text only; verification logic lives in hidden/)."""

from __future__ import annotations

from pathlib import Path

import yaml


def load_objectives(app: str = "shopsim") -> dict[str, dict]:
    data = yaml.safe_load(Path(__file__).with_name(f"{app}.yaml").read_text(encoding="utf-8"))
    return {o["id"]: o for o in data["objectives"]}
