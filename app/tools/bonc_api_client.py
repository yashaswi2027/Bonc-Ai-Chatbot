from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.config import get_settings


class BoncApiClient:
    """Pooled async HTTP client forwarding user JWT to Mock/Stage/Prod .NET APIs.

    Includes:
    - 1 retry with backoff on GET requests
    - Zero blind retries on POST/PUT (passes Idempotency-Key header when provided)
    - Circuit breaker (opens for 30s after 5 consecutive 5xx/network failures)
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: httpx.AsyncClient | None = None
        self._failures = 0
        self._circuit_open_until = 0.0

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._settings.bonc_dotnet_base_url.rstrip("/"),
                timeout=httpx.Timeout(self._settings.bonc_api_timeout_sec, connect=5.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    def _is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def _record_success(self) -> None:
        self._failures = 0
        self._circuit_open_until = 0.0

    def _record_failure(self) -> None:
        self._failures += 1
        if self._failures >= 5:
            self._circuit_open_until = time.monotonic() + 30.0

    @staticmethod
    def _headers(token: str | None, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token and token.strip():
            clean = token.strip()
            if not clean.lower().startswith("bearer "):
                clean = f"Bearer {clean}"
            headers["Authorization"] = clean
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        if self._is_circuit_open():
            return {"ok": False, "status": 503, "error": "circuit_open", "data": None}

        last_err = ""
        for attempt in range(2):
            try:
                resp = await self._get_client().get(
                    path, params=params, headers=self._headers(token)
                )
                if resp.status_code >= 500:
                    self._record_failure()
                    last_err = f"status_{resp.status_code}"
                    if attempt == 0:
                        await asyncio.sleep(0.25)
                        continue
                    return {"ok": False, "status": resp.status_code, "data": None}
                self._record_success()
                if resp.status_code >= 400:
                    return {"ok": False, "status": resp.status_code, "data": None}
                return {"ok": True, "status": resp.status_code, "data": resp.json()}
            except Exception as exc:
                self._record_failure()
                last_err = str(exc)
                if attempt == 0:
                    await asyncio.sleep(0.25)
        return {"ok": False, "error": last_err, "data": None}

    async def post(
        self,
        path: str,
        json_body: dict[str, Any],
        token: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if self._is_circuit_open():
            return {"ok": False, "status": 503, "error": "circuit_open", "data": None}
        try:
            resp = await self._get_client().post(
                path,
                json=json_body,
                headers=self._headers(token, idempotency_key=idempotency_key),
            )
            if resp.status_code >= 500:
                self._record_failure()
                return {"ok": False, "status": resp.status_code, "data": None}
            self._record_success()
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "data": resp.json() if resp.content else None}
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
        except Exception as exc:
            self._record_failure()
            return {"ok": False, "error": str(exc), "data": None}

    async def put(
        self,
        path: str,
        json_body: dict[str, Any],
        token: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if self._is_circuit_open():
            return {"ok": False, "status": 503, "error": "circuit_open", "data": None}
        try:
            resp = await self._get_client().put(
                path,
                json=json_body,
                headers=self._headers(token, idempotency_key=idempotency_key),
            )
            if resp.status_code >= 500:
                self._record_failure()
                return {"ok": False, "status": resp.status_code, "data": None}
            self._record_success()
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "data": resp.json() if resp.content else None}
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
        except Exception as exc:
            self._record_failure()
            return {"ok": False, "error": str(exc), "data": None}


_bonc_client_singleton: BoncApiClient | None = None


def get_bonc_client() -> BoncApiClient:
    global _bonc_client_singleton
    if _bonc_client_singleton is None:
        _bonc_client_singleton = BoncApiClient()
    return _bonc_client_singleton
