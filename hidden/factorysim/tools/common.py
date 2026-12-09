"""Shared template slots for the FactorySim reference tools. HIDDEN: never mount or index.

Module-level code that runs inside the generated MCP server, using only what the template provides
(`client`, `API_KEY`, `ToolError`, `json`, `time`, `uuid`, `os`). Slot contract (PLAN §13.3):
auth_logic defines get_token()/renew_token(); request_logic defines api_get/get_all/api_write.
FactorySim authenticates every request with the X-API-Key header, so there is no token to renew.
"""

from __future__ import annotations

AUTH = '''
def get_token():
    return API_KEY


def renew_token():
    return API_KEY
'''

REQUEST = '''
def api_get(path, params=None):
    r = client.get("/v1/factory" + path, params=params or {}, headers={"X-API-Key": get_token()})
    r.raise_for_status()
    return r.json()


def get_all(path, params=None):
    """Follow the cursor of a paginated list endpoint and return every item."""
    params = {"limit": 50, **(params or {})}
    items = []
    while True:
        page = api_get(path, params)
        items.extend(page["data"])
        if not page["has_more"]:
            return items
        params["cursor"] = page["next_cursor"]


def api_write(method, path, body=None):
    """One write with its own Idempotency-Key (every POST needs one)."""
    headers = {"X-API-Key": get_token(), "Idempotency-Key": str(uuid.uuid4())}
    r = client.request(method, "/v1/factory" + path, json=body or {}, headers=headers)
    r.raise_for_status()
    return r.json()
'''

COMMON = {"imports_extra": "", "helpers": "", "auth_logic": AUTH, "request_logic": REQUEST}
