from __future__ import annotations

from fastapi import Header, HTTPException, Request

from app.core.cache import get_cache


async def enforce_rate_limit(
    request: Request,
    authorization: str | None = Header(default=None),
) -> str | None:
    """Per-user / per-IP sliding-window rate limit."""
    client_ip = request.client.host if request.client else "unknown"
    user_key = (authorization or client_ip)[:48]
    allowed = await get_cache().allow_request(user_key)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait a few seconds.",
        )
    return authorization
