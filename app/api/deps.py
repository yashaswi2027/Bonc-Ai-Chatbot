from __future__ import annotations

from fastapi import HTTPException, Request

from app.core.cache import get_cache


async def enforce_rate_limit(request: Request) -> str | None:
    """Per-user / per-IP sliding-window rate limit.

    Reads Authorization directly from request.headers so Swagger UI stays clean
    without an extra authorization parameter box on open endpoints.
    """
    authorization = request.headers.get("authorization")
    client_ip = request.client.host if request.client else "unknown"
    user_key = (authorization or client_ip)[:48]
    allowed = await get_cache().allow_request(user_key)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait a few seconds.",
            headers={"Retry-After": "60"},
        )
    return authorization
