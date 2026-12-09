"""Read-only model-facing access to the public FactorySim API (the `api_probe` action, GET only)."""

from __future__ import annotations

import re

import httpx

from agentos.harness.shop_probe import ProbeError, observation
from agentos.schemas.actions import PUBLIC_RESOURCE_PATTERN

_RESOURCE_PATH = re.compile(PUBLIC_RESOURCE_PATTERN)
_PREFIX = "/v1/factory/"
_BLOCKED = {"admin", "sim", "auth", "health"}


class FactoryProbe:
    """GET-only: the agent sees the public API exactly as documented, with the task's X-API-Key."""

    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    @staticmethod
    def resource(path: str) -> str:
        if not _RESOURCE_PATH.fullmatch(path):
            raise ProbeError("Use a public resource path such as /machines and put filters in params")
        parts = path.strip("/").split("/")
        if parts[:2] == ["v1", "factory"]:
            parts = parts[2:]
        if not parts or parts[0].lower() in _BLOCKED or parts[0].lower() in {"v1", "v2", "factory"}:
            raise ProbeError("Use a public FactorySim resource such as /machines, /batches or /metrics")
        return _PREFIX + "/".join(parts)

    async def get(self, path: str, params: dict[str, str]) -> dict:
        resource = self.resource(path)
        try:
            response = await self._client.get(resource, params=params, headers={"X-API-Key": self._api_key},
                                              follow_redirects=False)
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProbeError("The FactorySim public API request failed") from exc
        return observation(response.status_code, payload)
