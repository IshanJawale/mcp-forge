"""Mutable runtime state of one SimApp instance (DB, tokens, limits, idempotency)."""

from __future__ import annotations

import hashlib
import sqlite3
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from simapp.config import SIM_START_UTC, SimAppConfig
from simapp.db import create_connection, snapshot
from simapp.seed import seed_database
from simapp.timeutil import iso_utc


@dataclass
class TokenInfo:
    remaining: int
    version: str


@dataclass
class IdempotencyRecord:
    route: str
    body_hash: str
    status: int
    body: dict


class SimState:
    def __init__(self, config: SimAppConfig | None = None) -> None:
        self.reset(config or SimAppConfig())

    def reset(self, config: SimAppConfig) -> None:
        self.config = config
        self.conn: sqlite3.Connection = create_connection()
        seed_database(self.conn, config.seed)
        self.request_seq = 0
        self.token_counter = 0
        self.tokens: dict[str, TokenInfo] = {}
        self.refresh_tokens: dict[str, bool] = {}  # token -> still usable
        self.write_times: deque[float] = deque()
        self.flaky_counts: Counter[str] = Counter()
        self.idempotency: dict[str, IdempotencyRecord] = {}
        self.stats: Counter[str] = Counter()

    # ------------------------------------------------------------ clock
    def sim_now(self) -> datetime:
        """Simulated time: SIM_START plus one second per API request served."""
        return SIM_START_UTC + timedelta(seconds=self.request_seq)

    def now_iso(self) -> str:
        return iso_utc(self.sim_now())

    # ------------------------------------------------------------ tokens
    def _token(self, kind: str) -> str:
        self.token_counter += 1
        digest = hashlib.sha256(f"{self.config.seed}:{self.token_counter}:{kind}".encode()).hexdigest()[:24]
        return f"{kind}_{digest}"

    def issue_tokens(self, version: str) -> dict:
        access, refresh = self._token("at"), self._token("rt")
        self.tokens[access] = TokenInfo(remaining=self.config.token_ttl_requests, version=version)
        self.refresh_tokens[refresh] = True
        self.stats["tokens_issued"] += 1
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_after_requests": self.config.token_ttl_requests,
        }

    def snapshot(self) -> dict:
        return snapshot(self.conn)
