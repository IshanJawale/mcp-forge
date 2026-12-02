from __future__ import annotations

import warnings

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)

from fastapi.testclient import TestClient  # noqa: E402

from simapp.api.app import create_app  # noqa: E402
from simapp.config import SimAppConfig, TrapConfig  # noqa: E402
from simapp.state import SimState  # noqa: E402

API_KEY = SimAppConfig().api_key


def fast_config(**overrides) -> SimAppConfig:
    """Default config with a short rate-limit window so tests run quickly."""
    traps = overrides.pop("traps", {})
    overrides.setdefault("rate_limit_window_s", 0.05)
    return SimAppConfig(traps=TrapConfig(**traps), **overrides)


@pytest.fixture
def make_app():
    def _make(**overrides):
        state = SimState(fast_config(**overrides))
        return state, TestClient(create_app(state))
    return _make


@pytest.fixture
def app(make_app):
    return make_app()


def login(client, version: str = "v1") -> dict:
    if version == "v1":
        r = client.post("/v1/auth/token", headers={"X-API-Key": API_KEY})
    else:
        r = client.post("/v2/auth/token", json={"client_id": "shopsim-sandbox", "api_key": API_KEY})
    assert r.status_code == 200, r.text
    return r.json()


def auth(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}
