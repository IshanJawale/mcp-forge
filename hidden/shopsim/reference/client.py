"""A careful ShopSim API client that handles every runtime trap.

This is what a *good* agent-built tool should converge to: token refresh, 429 back-off,
idempotent retries of 503s, both pagination styles, and version-aware auth.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from typing import Any

import httpx


class APIFailure(RuntimeError):
    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        super().__init__(f"{response.request.method} {response.request.url} -> {response.status_code}: {response.text[:300]}")


class RefClient:
    def __init__(self, http: httpx.Client, api_key: str, version: str = "v1", client_id: str = "shopsim-sandbox",
                 use_idempotency: bool = True, max_attempts: int = 12) -> None:
        self.http = http
        self.api_key = api_key
        self.version = version
        self.client_id = client_id
        self.use_idempotency = use_idempotency
        self.max_attempts = max_attempts
        self.access: str | None = None
        self.refresh: str | None = None

    # ------------------------------------------------------------ auth
    def _login(self) -> None:
        if self.version == "v1":
            r = self.http.post("/v1/auth/token", headers={"X-API-Key": self.api_key})
        else:
            r = self.http.post("/v2/auth/token", json={"client_id": self.client_id, "api_key": self.api_key})
        if r.status_code != 200:
            raise APIFailure(r)
        self._store(r.json())

    def _store(self, data: dict) -> None:
        self.access, self.refresh = data["access_token"], data["refresh_token"]

    def _refresh(self) -> None:
        r = self.http.post(f"/{self.version}/auth/refresh", json={"refresh_token": self.refresh})
        if r.status_code == 200:
            self._store(r.json())
        else:
            self._login()

    # ------------------------------------------------------------ core request
    def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None,
                idempotent: bool = False) -> httpx.Response:
        if self.access is None:
            self._login()
        headers = {}
        if idempotent and self.use_idempotency:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        for _ in range(self.max_attempts):
            r = self.http.request(method, f"/{self.version}{path}", params=params, json=json,
                                  headers={**headers, "Authorization": f"Bearer {self.access}"})
            code = r.json().get("error", {}).get("code") if r.status_code >= 400 else None
            if r.status_code == 401 and code == "token_expired":
                self._refresh()
                continue
            if r.status_code == 401 and code == "invalid_token":
                self._login()
                continue
            if r.status_code == 429:
                ms = r.json()["error"].get("details", {}).get("retry_after_ms")
                time.sleep((ms / 1000) if ms else float(r.headers.get("Retry-After", "1")))
                continue
            if r.status_code == 503 and idempotent:
                continue
            return r
        raise RuntimeError(f"gave up after {self.max_attempts} attempts: {method} {path}")

    def get(self, path: str, **params: Any) -> Any:
        r = self.request("GET", path, params={k: v for k, v in params.items() if v is not None})
        if r.status_code != 200:
            raise APIFailure(r)
        return r.json()

    def post(self, path: str, body: dict | None = None, *, idempotent: bool = True, expect: tuple[int, ...] = (200, 201, 207)) -> Any:
        r = self.request("POST", path, json=body or {}, idempotent=idempotent)
        if r.status_code not in expect:
            raise APIFailure(r)
        return r.json()

    def patch(self, path: str, body: dict) -> Any:
        r = self.request("PATCH", path, json=body)
        if r.status_code != 200:
            raise APIFailure(r)
        return r.json()

    # ------------------------------------------------------------ pagination
    def iter_cursor(self, path: str, **params: Any) -> Iterator[dict]:
        params = {"limit": 50, **params}
        while True:
            page = self.get(path, **params)
            yield from page["data"]
            if not page["has_more"]:
                return
            params["cursor"] = page["next_cursor"]

    def iter_pages(self, path: str, **params: Any) -> Iterator[dict]:
        page_no = 1
        while True:
            page = self.get(path, **{"per_page": 50, **params, "page": page_no})
            yield from page["items"]
            if page_no >= page["total_pages"]:
                return
            page_no += 1
