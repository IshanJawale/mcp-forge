"""The applications a session can run (PLAN §6, §17.5): ShopSim and FactorySim.

One place that knows, per app, its server image, the fake task credential the sandboxed tools use, the docs
corpus the agent may read (RAG) and the public objectives. Both apps serve the same contract (public API on
:8000, admin API on :9000, `serve --role --seed --version`, the `/admin/*` routes SimEnv uses), so the Env
Manager, broker, harness and verifier wiring are app-agnostic beyond this table. Never point anything here
at hidden/: verifiers are injected by the control plane (experiments/, the Control API launcher).

Owner: Ishan (environment, TEAM.md); shared by the harness CLI, Env Manager and Control API.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

AppName = Literal["shopsim", "factorysim"]
ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class AppProfile:
    name: AppName
    title: str
    image: str
    api_key: str  # the fake task credential the sandbox passes to tools as APP_API_KEY
    docs_dir: Path
    objectives_file: Path
    probe_path: str = "/orders"  # a public GET the guided research confirms before the spec (PLAN §8)


APPS: dict[str, AppProfile] = {
    "shopsim": AppProfile("shopsim", "ShopSim", "agentos/simapp:dev", "sk_test_shopsim_5f2c9a71",
                          ROOT / "simapp" / "docs" / "shopsim", ROOT / "simapp" / "objectives" / "shopsim.yaml"),
    # must equal factorysim.config.API_KEY (tests/agentos/test_apps.py checks it)
    "factorysim": AppProfile("factorysim", "FactorySim", "agentos/factorysim:dev", "sk_test_factorysim_7d41c2e9",
                             ROOT / "factorysim" / "docs", ROOT / "factorysim" / "objectives" / "factorysim.yaml",
                             probe_path="/machines"),
}


def app_profile(name: str) -> AppProfile:
    try:
        return APPS[name]
    except KeyError:
        raise ValueError(f"Unknown app {name!r}; choose one of {', '.join(APPS)}") from None


def load_objectives(app: str) -> dict[str, dict[str, Any]]:
    """The public objective catalogue of one app (what the agent is handed), by id."""
    data = yaml.safe_load(app_profile(app).objectives_file.read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in data["objectives"]}


def find_objective(objective_id: str) -> tuple[AppName, dict[str, Any]]:
    """The app an objective belongs to, and its public entry."""
    for name in APPS:
        if not APPS[name].objectives_file.exists():
            continue
        catalogue = load_objectives(name)
        if objective_id in catalogue:
            return APPS[name].name, catalogue[objective_id]
    raise ValueError(f"Unknown objective: {objective_id}")


def expected_snapshot_hash(app: str, seed: int, scenario: list[dict[str, Any]] | None = None) -> str:
    """Hash of a fresh app state for the clean-start check (PLAN §14.1). Control plane only."""
    from agentos.env.simenv import snapshot_hash

    if app == "factorysim":
        from factorysim import fresh_snapshot

        return snapshot_hash(fresh_snapshot(seed, scenario or None))
    from simapp.config import SimAppConfig
    from simapp.state import SimState

    return snapshot_hash(SimState(SimAppConfig(seed=seed)).snapshot())
