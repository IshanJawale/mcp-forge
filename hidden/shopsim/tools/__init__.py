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

# ---------------------------------------------------------------------- test cases and broken variants (I7)
# Cases a good Test Writer should produce for count_customers on ShopSim seed 42, v1.
CASES = {
    "count_customers": [
        {"name": "platinum_maharashtra", "args": {"tier": "PLATINUM", "state": "MH"},
         "expect": {"kind": "count", "path": "count", "op": "==", "value": 13}},
        {"name": "all_customers_paginated", "args": {}, "expect": {"kind": "count", "path": "count", "op": "==", "value": 520}},
        {"name": "lower_case_tier_rejected", "args": {"tier": "platinum"}, "expect": {"kind": "error", "code": "invalid_input"}},
    ],
}

# Plausible agent mistakes; each must fail at least the named test(s).
BROKEN = {
    "no_pagination": ({"request_logic": REQUEST.replace('        params["cursor"] = page["next_cursor"]',
                                                         '        return')}, {"all_customers_paginated"}),
    "ignores_state_filter": ({"tool_body": '''
params = {"tier": tier} if tier else {}
if tier and tier != tier.upper():
    raise ToolError("invalid_input", "tier is case-sensitive: use upper case, e.g. PLATINUM")
return {"count": sum(1 for _ in iter_cursor("/customers", params))}
'''}, {"platinum_maharashtra"}),
    "returns_a_list": ({"tool_body": '''
params = {k: v for k, v in {"tier": tier, "state": state}.items() if v}
return [c["id"] for c in iter_cursor("/customers", params)]
'''}, {"platinum_maharashtra", "builtin_schema_0", "builtin_fuzz"}),
}

# The reference set (I11) builds on the definitions above, so it is imported last.
from hidden.shopsim.tools.reference import REFERENCE  # noqa: E402
from hidden.shopsim.tools.types import ReferenceTool  # noqa: E402

__all__ = ["AUTH", "BROKEN", "CASES", "COUNT_CUSTOMERS", "KNOWN_GOOD", "REFERENCE", "REQUEST", "ReferenceTool"]
