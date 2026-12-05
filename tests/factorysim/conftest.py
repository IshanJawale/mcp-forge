"""Shared helpers: an in-process FactorySim (public + admin apps over one state), no Docker needed."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient

from factorysim.admin import create_admin_app
from factorysim.config import API_KEY, FactoryConfig
from factorysim.server import create_app
from factorysim.state import FactoryState

TOKEN = "test-admin-token"
PREFIX = "/v1/factory"

M2_OVERHEAT = [{"action": "fault", "machine_id": "M2-REFLOW-A", "mode": "overheat", "at_tick": 0},
               {"action": "tick", "steps": 12}]
M5_JAM = [{"action": "fault", "machine_id": "M5-PRESS-B", "mode": "jam", "at_tick": 0},
          {"action": "tick", "steps": 12}]


@dataclass
class Plant:
    state: FactoryState
    api: TestClient
    admin: TestClient
    keys: Any = field(default_factory=itertools.count)

    def get(self, path: str, **params: Any):
        return self.api.get(PREFIX + path, params=params or None)

    def post(self, path: str, body: dict | None = None, key: str | None = None):
        return self.api.post(PREFIX + path, json=body if body is not None else {},
                             headers={"Idempotency-Key": key or f"key-{next(self.keys)}"})

    def snapshot(self) -> dict:
        return self.admin.get("/admin/snapshot").json()

    def settle(self, ticks: int) -> dict:
        self.admin.post("/admin/tick", json={"steps": ticks})
        return self.snapshot()


def make_plant(scenario: list[dict] | None = None, seed: int = 42, **config: Any) -> Plant:
    state = FactoryState(FactoryConfig(seed=seed, scenario=scenario or [], **config))
    api = TestClient(create_app(state), headers={"X-API-Key": API_KEY})
    admin = TestClient(create_admin_app(state, TOKEN), headers={"X-Admin-Token": TOKEN})
    return Plant(state, api, admin)


@pytest.fixture
def plant() -> Plant:
    return make_plant()


@pytest.fixture
def broken_plant() -> Plant:
    return make_plant(M2_OVERHEAT)
