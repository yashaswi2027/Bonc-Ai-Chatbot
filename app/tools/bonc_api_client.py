from __future__ import annotations

from typing import Any

import httpx

from app.config import get_settings


class BoncApiClient:
    """Pooled async HTTP client forwarding user JWT to Mock/Stage/Prod .NET APIs."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: httpx.AsyncClient | None = None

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

    @staticmethod
    def _headers(token: str | None) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if token and token.strip():
            clean = token.strip()
            if not clean.lower().startswith("bearer "):
                clean = f"Bearer {clean}"
            headers["Authorization"] = clean
        return headers

    async def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        try:
            resp = await self._get_client().get(
                path, params=params, headers=self._headers(token)
            )
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "data": None}
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "data": None}

    async def post(
        self,
        path: str,
        json_body: dict[str, Any],
        token: str | None = None,
    ) -> dict[str, Any]:
        try:
            resp = await self._get_client().post(
                path, json=json_body, headers=self._headers(token)
            )
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "data": None}
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "data": None}

    async def put(
        self,
        path: str,
        json_body: dict[str, Any],
        token: str | None = None,
    ) -> dict[str, Any]:
        try:
            resp = await self._get_client().put(
                path, json=json_body, headers=self._headers(token)
            )
            if resp.status_code >= 400:
                return {"ok": False, "status": resp.status_code, "data": None}
            return {"ok": True, "status": resp.status_code, "data": resp.json()}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "data": None}


_bonc_client_singleton: BoncApiClient | None = None


def get_bonc_client() -> BoncApiClient:
    global _bonc_client_singleton
    if _bonc_client_singleton is None:
        _bonc_client_singleton = BoncApiClient()
    return _bonc_client_singleton
