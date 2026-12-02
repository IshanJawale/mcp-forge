"""Operator/admin API. Served on a separate port that agents must never reach.

Used by the harness, experiment runner and dashboard to reset state, switch the live
API version (the demo's "Deploy API v2" button), and take DB snapshots for the verifier.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ValidationError

from simapp.config import SimAppConfig
from simapp.state import SimState


class VersionBody(BaseModel):
    version: str


def create_admin_app(state: SimState, admin_token: str | None = None) -> FastAPI:
    token = admin_token or os.environ.get("SIMAPP_ADMIN_TOKEN", "admin-dev-token")
    app = FastAPI(title="ShopSim Admin", docs_url=None, redoc_url=None, openapi_url=None)

    def check(x_admin_token: str | None = Header(default=None)) -> None:
        if x_admin_token != token:
            raise HTTPException(status_code=401, detail="invalid admin token")

    @app.get("/admin/health")
    async def health():
        return {"status": "ok", "app": state.config.app_id, "role": state.config.role}

    @app.get("/admin/config", dependencies=[Depends(check)])
    async def get_config():
        return state.config.model_dump()

    @app.post("/admin/reset", dependencies=[Depends(check)])
    async def reset(overrides: dict[str, Any] | None = None):
        merged = state.config.model_dump()
        for key, value in (overrides or {}).items():
            if key == "traps" and isinstance(value, dict):
                merged["traps"].update(value)
            else:
                merged[key] = value
        try:
            cfg = SimAppConfig.model_validate(merged)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=e.errors()) from None
        state.reset(cfg)
        counts = {t: len(rows) for t, rows in state.snapshot().items()}
        return {"config": cfg.model_dump(), "row_counts": counts}

    @app.post("/admin/version", dependencies=[Depends(check)])
    async def set_version(body: VersionBody):
        if body.version not in ("v1", "v2"):
            raise HTTPException(status_code=422, detail="version must be v1 or v2")
        state.config = state.config.model_copy(update={"version": body.version})
        return {"version": state.config.version}

    @app.get("/admin/snapshot", dependencies=[Depends(check)])
    async def snapshot():
        return state.snapshot()

    @app.get("/admin/stats", dependencies=[Depends(check)])
    async def stats():
        return {"request_seq": state.request_seq, "sim_now": state.now_iso(), "stats": dict(state.stats),
                "flaky_counts": dict(state.flaky_counts)}

    return app
