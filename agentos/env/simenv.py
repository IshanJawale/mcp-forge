"""SimEnv: the operator's handle on one running SimApp (PLAN §6, §14.1; TEAM.md I1).

Control-plane only. The Env Manager, experiment runner and Control API use it; the harness never
gets one (it has no admin access). It wraps the admin API (reset, snapshot, stats, version) plus a
GET-only probe of the public API, checks that a trial starts from a clean state, and runs the
hidden verifier, which is *injected* by the caller: agentos never imports hidden/ (CLAUDE.md).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from agentos.events import EventBus
from simapp.config import SimAppConfig
from simapp.state import SimState
from simapp.verifier import VerifierResult

Snapshot = dict[str, dict[str, dict[str, Any]]]  # table -> primary key -> row (simapp.db.snapshot)
Verifier = Callable[[str, Snapshot, Snapshot, Any], VerifierResult]  # hidden.<app>.objectives.verify

ErrorCode = Literal["admin_unreachable", "admin_auth", "admin_error", "not_get", "bad_path", "no_verifier",
                    "no_baseline"]


class SimEnvError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class ResetResult(BaseModel):
    config: dict[str, Any]
    row_counts: dict[str, int]


class AppStats(BaseModel):
    request_seq: int
    sim_now: str
    stats: dict[str, int]
    flaky_counts: dict[str, int]


class CleanStart(BaseModel):
    """Proof that a trial starts from scratch (PLAN §14.1)."""

    ok: bool
    snapshot_hash: str
    expected_hash: str
    request_seq: int
    nonzero_counters: dict[str, int]
    problems: list[str]


class ProbeResult(BaseModel):
    status: int
    body: Any


# ---------------------------------------------------------------------- pure helpers
def _normalise(snapshot: Snapshot) -> Snapshot:
    """Round-trip through JSON so in-process and over-HTTP snapshots hash identically."""
    return json.loads(json.dumps(snapshot, default=str))


def snapshot_hash(snapshot: Snapshot) -> str:
    canonical = json.dumps(_normalise(snapshot), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@lru_cache(maxsize=16)
def expected_snapshot_hash(seed: int) -> str:
    """Hash of a freshly seeded ShopSim DB. The data depends only on the seed, not on the API version."""
    return snapshot_hash(SimState(SimAppConfig(seed=seed)).snapshot())


@lru_cache(maxsize=16)
def _expected_app_hash(app: str, seed: int, scenario_json: str) -> str:
    from agentos.apps import expected_snapshot_hash as app_hash

    return app_hash(app, seed, json.loads(scenario_json))


# ---------------------------------------------------------------------- SimEnv
class SimEnv:
    def __init__(
        self,
        public_url: str,
        admin_url: str,
        admin_token: str,
        *,
        verifier: Verifier | None = None,
        bus: EventBus | None = None,
        public_transport: httpx.AsyncBaseTransport | None = None,
        admin_transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self._public = httpx.AsyncClient(base_url=public_url, transport=public_transport, timeout=timeout_s)
        self._admin = httpx.AsyncClient(base_url=admin_url, transport=admin_transport, timeout=timeout_s,
                                        headers={"X-Admin-Token": admin_token})
        self._verifier = verifier
        self._bus = bus
        self._baseline: Snapshot | None = None

    @property
    def public_url(self) -> str:
        """Origin of the public API (what the agent side may reach; never the admin URL)."""
        return str(self._public.base_url).rstrip("/")

    @classmethod
    def local(cls, role: Literal["live", "staging"] = "live", **kwargs: Any) -> SimEnv:
        """The docker-compose dev services on 127.0.0.1 (ports overridable as in docker-compose.yml)."""
        public_port, admin_port = (("SIMAPP_LIVE_PORT", "8000"), ("SIMAPP_LIVE_ADMIN_PORT", "9000")) if role == "live" \
            else (("SIMAPP_STAGING_PORT", "8001"), ("SIMAPP_STAGING_ADMIN_PORT", "9001"))
        return cls(f"http://127.0.0.1:{os.environ.get(*public_port)}",
                   f"http://127.0.0.1:{os.environ.get(*admin_port)}",
                   os.environ.get("SIMAPP_ADMIN_TOKEN", "admin-dev-token"), **kwargs)

    async def __aenter__(self) -> SimEnv:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._public.aclose()
        await self._admin.aclose()

    def _emit(self, event_type: Any, payload: dict[str, Any]) -> None:
        if self._bus is not None:
            self._bus.emit(event_type, agent_id="env", payload=payload)

    async def _admin_call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            r = await self._admin.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise SimEnvError("admin_unreachable", f"{method} {path}: {e.__class__.__name__}") from e
        if r.status_code == 401:
            raise SimEnvError("admin_auth", "the admin API rejected the admin token")
        if r.status_code >= 400:
            raise SimEnvError("admin_error", f"{method} {path} -> {r.status_code}: {r.text[:200]}")
        return r.json()

    # -------------------------------------------------------------- admin wrappers
    async def health(self) -> dict[str, Any]:
        return await self._admin_call("GET", "/admin/health")

    async def config(self) -> dict[str, Any]:
        return await self._admin_call("GET", "/admin/config")

    async def reset(self, *, seed: int | None = None, version: str | None = None,
                    traps: dict[str, bool] | None = None) -> ResetResult:
        overrides: dict[str, Any] = {}
        if seed is not None:
            overrides["seed"] = seed
        if version is not None:
            overrides["version"] = version
        if traps:
            overrides["traps"] = traps
        result = ResetResult.model_validate(await self._admin_call("POST", "/admin/reset", json=overrides or None))
        self._baseline = None
        self._emit("env.reset", {"seed": result.config["seed"], "version": result.config["version"],
                                 "rows": sum(result.row_counts.values())})
        return result

    async def snapshot(self) -> Snapshot:
        return await self._admin_call("GET", "/admin/snapshot")

    async def stats(self) -> AppStats:
        return AppStats.model_validate(await self._admin_call("GET", "/admin/stats"))

    async def set_version(self, version: Literal["v1", "v2"]) -> str:
        out = (await self._admin_call("POST", "/admin/version", json={"version": version}))["version"]
        self._emit("app.version_changed", {"version": out})
        return out

    # -------------------------------------------------------------- public API (GET only)
    async def probe_get(self, path: str, params: dict[str, Any] | None = None,
                        headers: dict[str, str] | None = None, *, method: str = "GET") -> ProbeResult:
        """Operator smoke check of the public API. GET only; relative public paths only."""
        if method.upper() != "GET":
            raise SimEnvError("not_get", "probe_get only sends GET requests")
        if not path.startswith("/") or "://" in path or path.startswith("//") or path.startswith("/admin"):
            raise SimEnvError("bad_path", f"not a public API path: {path!r}")
        r = await self._public.get(path, params=params, headers=headers)
        try:
            body: Any = r.json()
        except ValueError:
            body = r.text
        return ProbeResult(status=r.status_code, body=body)

    # -------------------------------------------------------------- trial lifecycle
    async def clean_start(self, seed: int | None = None) -> CleanStart:
        """Verify the app is exactly a fresh seed: DB hash matches and no request has been served.

        The app (`app` in /admin/config, ShopSim when absent) decides the expected state; FactorySim's also
        depends on the fault scenario recorded in its config.
        """
        cfg = await self.config()
        seed = cfg["seed"] if seed is None else seed
        app, scenario = cfg.get("app", "shopsim"), cfg.get("scenario") or []
        snap, st = await self.snapshot(), await self.stats()
        got = snapshot_hash(snap)
        want = (expected_snapshot_hash(seed) if app == "shopsim"
                else _expected_app_hash(app, seed, json.dumps(scenario, sort_keys=True)))
        nonzero = {k: v for k, v in {**st.stats, **st.flaky_counts}.items() if v}
        problems = []
        if got != want:
            problems.append("database differs from a fresh seed")
        if st.request_seq:
            problems.append(f"{st.request_seq} public API requests already served")
        if nonzero:
            problems.append("counters not zero: " + ", ".join(sorted(nonzero)))
        report = CleanStart(ok=not problems, snapshot_hash=got, expected_hash=want, request_seq=st.request_seq,
                            nonzero_counters=nonzero, problems=problems)
        self._emit("env.app_ready", {"clean": report.ok, "snapshot_hash": got, "problems": problems})
        return report

    async def begin(self) -> str:
        """Record the 'before' snapshot the verifier compares against. Returns its hash."""
        self._baseline = await self.snapshot()
        return snapshot_hash(self._baseline)

    async def set_scenario(self, scenario: list[dict[str, Any]]) -> None:
        """Set a simulated plant's fault scenario; the next reset replays it (FactorySim admin API)."""
        await self._admin_call("POST", "/admin/scenario", json={"scenario": scenario})

    async def tick(self, steps: int) -> None:
        """Advance a simulated app's clock by `steps` ticks (FactorySim admin API; control plane only)."""
        while steps > 0:
            await self._admin_call("POST", "/admin/tick", json={"steps": min(steps, 200)})
            steps -= 200

    async def verify(self, objective_id: str, answer: Any = None, *, settle_ticks: int = 0) -> VerifierResult:
        """Run the injected verifier on (baseline, now). `settle_ticks` first lets a simulated plant react."""
        if self._verifier is None:
            raise SimEnvError("no_verifier", "no verifier injected (the control plane passes hidden's verify)")
        if self._baseline is None:
            raise SimEnvError("no_baseline", "call begin() before the run so the verifier has a 'before' snapshot")
        if settle_ticks:
            await self.tick(settle_ticks)
        result = self._verifier(objective_id, self._baseline, await self.snapshot(), answer)
        self._emit("verifier.result", {"objective_id": objective_id, "success": result.success,
                                       "score": result.score})
        return result
