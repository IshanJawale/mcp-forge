"""Known-good tools as ToolSpec + slots (TEAM.md I4 tests, start of the I11 reference set). HIDDEN.

Each is what a good agent should write for ShopSim v1: login with the API key, refresh on
token_expired, back off on 429, follow cursor pagination. They exercise the template and later
the sandbox, runner and "tool validity" metric. Never mount into the harness, never index.
"""

from __future__ import annotations

from agentos.schemas.tools import ToolSpec

AUTH = '''
_token = {"access": None, "refresh": None}


def _login():
    r = client.post("/v1/auth/token", headers={"X-API-Key": API_KEY})
    r.raise_for_status()
    _token["access"], _token["refresh"] = r.json()["access_token"], r.json()["refresh_token"]


def _refresh():
    r = client.post("/v1/auth/refresh", json={"refresh_token": _token["refresh"]})
    if r.status_code != 200:
        return _login()
    _token["access"], _token["refresh"] = r.json()["access_token"], r.json()["refresh_token"]
'''

REQUEST = '''
def api_get(path, params):
    if _token["access"] is None:
        _login()
    for _ in range(12):
        r = client.get("/v1" + path, params=params, headers={"Authorization": "Bearer " + _token["access"]})
        code = r.json().get("error", {}).get("code") if r.status_code >= 400 else None
        if r.status_code == 401 and code == "token_expired":
            _refresh()
            continue
        if r.status_code == 401:
            _login()
            continue
        if r.status_code == 429:
            ms = r.json()["error"].get("details", {}).get("retry_after_ms")
            time.sleep(ms / 1000 if ms else float(r.headers.get("Retry-After", "1")))
            continue
        r.raise_for_status()
        return r.json()
    raise ToolError("gave_up", "too many retries for GET " + path)


def iter_cursor(path, params):
    params = {"limit": 50, **params}
    while True:
        page = api_get(path, params)
        yield from page["data"]
        if not page["has_more"]:
            return
        params["cursor"] = page["next_cursor"]
'''

COUNT_CUSTOMERS = (
    ToolSpec(
        tool_name="count_customers",
        server_name="shopsim",
        description="Count customers, optionally filtered by tier (PLATINUM, GOLD, SILVER, BRONZE) and state code.",
        input_schema={"type": "object", "properties": {"tier": {"type": "string"}, "state": {"type": "string"}}},
        output_schema={"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]},
        endpoints_used=["POST /auth/token", "POST /auth/refresh", "GET /customers"],
        handles=["auth_refresh", "429_retry", "pagination:cursor"],
        examples=[{"description": "platinum customers in Maharashtra", "args": {"tier": "PLATINUM", "state": "MH"}},
                  {"description": "all customers", "args": {}}],
    ),
    {
        "auth_logic": AUTH,
        "request_logic": REQUEST,
        "tool_body": '''
params = {k: v for k, v in {"tier": tier, "state": state}.items() if v}
if tier and tier != tier.upper():
    raise ToolError("invalid_input", "tier is case-sensitive: use upper case, e.g. PLATINUM")
return {"count": sum(1 for _ in iter_cursor("/customers", params))}
''',
    },
)

KNOWN_GOOD = {"count_customers": COUNT_CUSTOMERS}
