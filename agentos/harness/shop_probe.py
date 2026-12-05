"""Read-only model-facing access to the public ShopSim API."""

from __future__ import annotations

import re

import httpx

from agentos.schemas.actions import PUBLIC_RESOURCE_PATTERN
from simapp.config import SimAppConfig

_RESOURCE_PATH = re.compile(PUBLIC_RESOURCE_PATTERN)


class ProbeError(ValueError):
    """A rejected probe or an unavailable public API."""


def observation(status: int, payload: object) -> dict:
    """What the model sees of one GET: status, the error, or a page summary with three sample items."""
    seen: dict = {"status": status}
    if not 200 <= status < 300:
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        seen["error"] = {key: error[key] for key in ("code", "message", "hint") if key in error}
        return seen
    if isinstance(payload, dict):
        for key in ("data", "items"):
            if isinstance(items := payload.get(key), list):
                seen.update(items_on_page=len(items), sample=items[:3])
                seen.update({k: payload[k] for k in ("has_more", "next_cursor", "page", "total_pages", "total_items")
                             if k in payload})
                return seen
    seen["data"] = payload
    return seen


class ShopProbe:
    def __init__(self, client: httpx.AsyncClient, config: SimAppConfig) -> None:
        self._client = client
        self._config = config
        self._access_token: str | None = None

    def _resource(self, path: str) -> str:
        if not _RESOURCE_PATH.fullmatch(path):
            raise ProbeError("Use a public resource path such as /customers and put filters in params")
        head, *rest = path.strip("/").split("/")
        if head == self._config.version and rest:
            head, *rest = rest
        if head.lower() in {"auth", "admin", "v1", "v2"}:
            raise ProbeError("Use a public resource at the configured API version")
        return f"/{self._config.version}/" + "/".join([head, *rest])

    async def _authenticate(self) -> str:
        cfg = self._config
        path = f"/{cfg.version}/auth/token"
        if cfg.version == "v1":
            response = await self._client.post(path, headers={"X-API-Key": cfg.api_key}, follow_redirects=False)
        else:
            response = await self._client.post(
                path, json={"api_key": cfg.api_key, "client_id": cfg.client_id}, follow_redirects=False
            )
        response.raise_for_status()
        token = response.json().get("access_token")
        if not isinstance(token, str) or not token:
            raise ProbeError("The public API did not issue an access token")
        return token

    async def get(self, path: str, params: dict[str, str]) -> dict:
        resource = self._resource(path)
        try:
            if self._access_token is None:
                self._access_token = await self._authenticate()
            response = await self._request(resource, params, self._access_token)
            if response.status_code == 401 and response.json().get("error", {}).get("code") == "token_expired":
                self._access_token = await self._authenticate()
                response = await self._request(resource, params, self._access_token)
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProbeError("The ShopSim public API request failed") from exc
        return observation(response.status_code, payload)

    async def _request(self, path: str, params: dict[str, str], token: str) -> httpx.Response:
        return await self._client.get(
            path, params=params, headers={"Authorization": f"Bearer {token}"}, follow_redirects=False
        )
