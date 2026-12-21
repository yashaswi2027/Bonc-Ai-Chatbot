from __future__ import annotations

import json
import time
from collections import OrderedDict
from typing import Any

from app.config import get_settings


class MemoryTTLCache:
    """Bounded LRU + TTL cache so memory never grows unbounded on <6 GB RAM machines."""

    def __init__(self, maxsize: int = 512) -> None:
        self._maxsize = maxsize
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, value = item
        if expires_at < time.monotonic():
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl_sec: int = 300) -> None:
        self._store[key] = (time.monotonic() + ttl_sec, value)
        self._store.move_to_end(key)
        while len(self._store) > self._maxsize:
            self._store.popitem(last=False)


class CacheService:
    """Unified cache for FAQ responses, bounded session history, and rate limiting."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._mem = MemoryTTLCache(maxsize=512)
        self._redis = None
        if self._settings.cache_backend == "redis":
            try:
                import redis.asyncio as aioredis  # type: ignore

                self._redis = aioredis.from_url(
                    self._settings.redis_url,
                    decode_responses=True,
                )
            except Exception:
                self._redis = None

    async def get_json(self, key: str) -> Any | None:
        if self._redis is not None:
            raw = await self._redis.get(key)
            return json.loads(raw) if raw else None
        return self._mem.get(key)

    async def set_json(self, key: str, value: Any, ttl_sec: int = 300) -> None:
        if self._redis is not None:
            await self._redis.set(key, json.dumps(value), ex=ttl_sec)
            return
        self._mem.set(key, value, ttl_sec=ttl_sec)

    async def get_history(self, session_id: str) -> list[dict[str, str]]:
        data = await self.get_json(f"hist:{session_id}")
        return data if isinstance(data, list) else []

    async def append_history(
        self,
        session_id: str,
        user_msg: str,
        assistant_msg: str,
        max_turns: int = 8,
    ) -> None:
        hist = await self.get_history(session_id)
        hist.append({"role": "user", "content": user_msg})
        hist.append({"role": "assistant", "content": assistant_msg})
        # Keep only the most recent turns to control token count & memory
        trimmed = hist[-(max_turns * 2) :]
        await self.set_json(f"hist:{session_id}", trimmed, ttl_sec=3600)

    async def allow_request(self, user_key: str) -> bool:
        limit = max(1, self._settings.rate_limit_per_min)
        bucket = int(time.time() // 60)
        key = f"rl:{user_key}:{bucket}"
        if self._redis is not None:
            count = await self._redis.incr(key)
            if count == 1:
                await self._redis.expire(key, 65)
            return count <= limit
        current = self._mem.get(key) or 0
        if current >= limit:
            return False
        self._mem.set(key, current + 1, ttl_sec=65)
        return True

    async def delete_key(self, key: str) -> None:
        if self._redis is not None:
            await self._redis.delete(key)
            return
        self._mem._store.pop(key, None)

    async def acquire_idempotency(self, key: str, ttl_sec: int = 600) -> tuple[bool, dict[str, Any] | None]:
        """Atomically acquire an idempotency lock. Returns (acquired, existing_payload)."""
        full_key = f"idem:{key}"
        if self._redis is not None:
            ok = await self._redis.set(full_key, json.dumps({"status": "pending"}), ex=ttl_sec, nx=True)
            if ok:
                return True, None
            raw = await self._redis.get(full_key)
            return False, (json.loads(raw) if raw else {"status": "pending"})

        existing = self._mem.get(full_key)
        if existing is not None:
            return False, existing
        self._mem.set(full_key, {"status": "pending"}, ttl_sec=ttl_sec)
        return True, None

    async def set_idempotency_result(self, key: str, result: dict[str, Any], ttl_sec: int = 600) -> None:
        await self.set_json(f"idem:{key}", result, ttl_sec=ttl_sec)


_cache_singleton: CacheService | None = None


def get_cache() -> CacheService:
    global _cache_singleton
    if _cache_singleton is None:
        _cache_singleton = CacheService()
    return _cache_singleton
