from __future__ import annotations

from fastapi import APIRouter, Depends

from simapp.api.context import Ctx, public_ctx
from simapp.api.errors import APIError

router = APIRouter()


@router.post("/auth/token")
async def issue_token(ctx: Ctx = Depends(public_ctx)):
    cfg = ctx.cfg
    if ctx.version == "v1":
        key = ctx.request.headers.get("X-API-Key")
        if not key:
            raise APIError(401, "missing_api_key", "No API key supplied.",
                           hint="Send your API key in the X-API-Key header.")
        if key != cfg.api_key:
            raise APIError(401, "invalid_api_key", "The API key is not valid.")
    else:
        body = await ctx.body({"client_id", "api_key"})
        if not body.has("client_id") or not body.has("api_key"):
            raise APIError(400, "missing_credentials", "client_id and api_key are required.",
                           hint="v2 expects a JSON body {\"client_id\": ..., \"api_key\": ...}. "
                                "The X-API-Key header is no longer used.")
        if body.str("client_id") != cfg.client_id or body.str("api_key") != cfg.api_key:
            raise APIError(401, "invalid_credentials", "client_id or api_key is not valid.")
    return ctx.state.issue_tokens(ctx.version)


@router.post("/auth/refresh")
async def refresh_token(ctx: Ctx = Depends(public_ctx)):
    body = await ctx.body({"refresh_token"})
    token = body.str("refresh_token", required=True)
    usable = ctx.state.refresh_tokens.get(token)
    if usable is None:
        raise APIError(401, "invalid_refresh_token", "The refresh token is not valid.",
                       hint=f"Request a new token pair from POST /{ctx.version}/auth/token.")
    if not usable:
        raise APIError(401, "refresh_token_reused", "This refresh token was already used.",
                       hint="Refresh tokens are single-use. Use the refresh_token from the latest response, "
                            f"or request a new pair from POST /{ctx.version}/auth/token.")
    ctx.state.refresh_tokens[token] = False
    return ctx.state.issue_tokens(ctx.version)
