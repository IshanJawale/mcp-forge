"""Shared template slots for the reference tools: RefClient (hidden/shopsim/reference/client.py) in slot form.

Module-level code that runs inside the generated MCP server, using only what the template provides
(`client`, `API_KEY`, `ToolError`, `json`, `time`, `uuid`, `os`). HIDDEN: never mount or index.
"""

from __future__ import annotations

IMPORTS = '''
import re
from collections import defaultdict
from datetime import datetime, timedelta
'''

HELPERS = '''
API_VERSION = os.environ.get("APP_API_VERSION", "v1")
_DMY = re.compile(r"^\\d{2}-\\d{2}-\\d{4}$")
_ISO_DATE = re.compile(r"^\\d{4}-\\d{2}-\\d{2}$")


def require_dmy(value, name):
    if not isinstance(value, str) or not _DMY.match(value):
        raise ToolError("invalid_input", name + " must be a date formatted DD-MM-YYYY, e.g. 31-03-2026")
    return value


def require_upper(value, name):
    if not isinstance(value, str) or not value or value != value.upper():
        raise ToolError("invalid_input", name + " is case-sensitive: use a non-empty upper-case value")
    return value


def ist_date(ts):
    """Calendar date in India (UTC+05:30) of an ISO-8601 UTC timestamp."""
    return (datetime.fromisoformat(ts.replace("Z", "+00:00")) + timedelta(hours=5, minutes=30)).date()


def order_delay(order):
    """Delivery delay in days: a flat field in v1, nested under `delivery` in v2."""
    value = order["delivery_delay_days"] if "delivery_delay_days" in order else order["delivery"]["delay_days"]
    return value or 0


def order_delivered_at(order):
    return order["delivered_at"] if "delivered_at" in order else order["delivery"]["delivered_at"]


def reason_key():
    return "reason" if API_VERSION == "v1" else "reason_code"


def original_destination():
    return "ORIGINAL" if API_VERSION == "v1" else "SOURCE"
'''

AUTH = '''
_token = {"access": None, "refresh": None}


def _store(data):
    _token["access"], _token["refresh"] = data["access_token"], data["refresh_token"]


def _login():
    if API_VERSION == "v1":
        r = client.post("/v1/auth/token", headers={"X-API-Key": API_KEY})
    else:
        r = client.post("/v2/auth/token", json={"client_id": "shopsim-sandbox", "api_key": API_KEY})
    r.raise_for_status()
    _store(r.json())


def _refresh():
    r = client.post("/" + API_VERSION + "/auth/refresh", json={"refresh_token": _token["refresh"]})
    if r.status_code == 200:
        _store(r.json())
    else:
        _login()
'''

REQUEST = '''
def api_request(method, path, params=None, body=None, idempotent=False):
    """One API call with token refresh, 429 back-off and (for idempotent writes) 503 retries."""
    if _token["access"] is None:
        _login()
    extra = {"Idempotency-Key": str(uuid.uuid4())} if idempotent else {}
    for _ in range(40):
        r = client.request(method, "/" + API_VERSION + path, params=params, json=body,
                           headers={**extra, "Authorization": "Bearer " + _token["access"]})
        code = r.json().get("error", {}).get("code") if r.status_code >= 400 else None
        if r.status_code == 401 and code == "token_expired":
            _refresh()
            continue
        if r.status_code == 401 and code == "invalid_token":
            _login()
            continue
        if r.status_code == 429:
            ms = r.json()["error"].get("details", {}).get("retry_after_ms")
            time.sleep(ms / 1000 if ms else float(r.headers.get("Retry-After", "1")))
            continue
        if r.status_code == 503 and idempotent:
            continue
        return r
    raise ToolError("gave_up", "too many retries for " + method + " " + path)


def api_get(path, params=None):
    r = api_request("GET", path, params={k: v for k, v in (params or {}).items() if v is not None})
    r.raise_for_status()
    return r.json()


def api_write(method, path, body=None, idempotent=True):
    r = api_request(method, path, body=body or {}, idempotent=idempotent)
    r.raise_for_status()
    return r.json()


def iter_cursor(path, params=None):
    params = {"limit": 50, **(params or {})}
    while True:
        page = api_get(path, params)
        yield from page["data"]
        if not page["has_more"]:
            return
        params["cursor"] = page["next_cursor"]


def iter_pages(path, params=None):
    page_no = 1
    while True:
        page = api_get(path, {"per_page": 50, **(params or {}), "page": page_no})
        yield from page["items"]
        if page_no >= page["total_pages"]:
            return
        page_no += 1
'''

COMMON = {"imports_extra": IMPORTS, "helpers": HELPERS, "auth_logic": AUTH, "request_logic": REQUEST}
