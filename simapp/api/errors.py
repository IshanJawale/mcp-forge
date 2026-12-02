"""Error envelope used by every ShopSim error response.

{"error": {"code": "...", "message": "...", "hint": "...", "details": {...}, "request_id": "req_..."}}
"""

from __future__ import annotations

from typing import Any


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, *, hint: str | None = None,
                 details: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}
        self.headers = headers or {}

    def body(self, request_id: str | None) -> dict[str, Any]:
        err: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.hint:
            err["hint"] = self.hint
        if self.details:
            err["details"] = self.details
        err["request_id"] = request_id
        return {"error": err}


def not_found(kind: str, ident: str, hint: str | None = None) -> APIError:
    return APIError(404, f"{kind}_not_found", f"No {kind.replace('_', ' ')} with id '{ident}'.", hint=hint)


def invalid_enum(field: str, value: Any, allowed: list[str]) -> APIError:
    return APIError(422, "invalid_enum_value", f"'{value}' is not a valid value for '{field}'.",
                    hint=f"Allowed values (case-sensitive): {', '.join(allowed)}",
                    details={"field": field, "allowed": allowed})
