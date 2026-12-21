from __future__ import annotations

import json
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import yaml

from app.config import get_settings

_PROMPTS_PATH = Path(__file__).parent / "prompts" / "system_prompts.yaml"


@lru_cache(maxsize=1)
def load_prompts() -> dict[str, str]:
    raw = yaml.safe_load(_PROMPTS_PATH.read_text(encoding="utf-8"))
    return {str(k): str(v).strip() for k, v in (raw or {}).items()}


class LLMFactory:
    """Connection-pooled async LLM client supporting Ollama (dev) and vLLM/OpenAI (prod)."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.llm_timeout_sec, connect=10.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    def _is_ollama(self) -> bool:
        base = self._settings.llm_base_url.lower()
        return "11434" in base or "ollama" in base

    def _model_for_tier(self, tier: str) -> str:
        if tier == "tier2":
            return self._settings.llm_tier2_model
        return self._settings.llm_tier1_model

    async def complete(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tier: str = "tier1",
        max_tokens: int | None = None,
        image_b64: str | None = None,
        image_mime: str = "image/jpeg",
    ) -> str:
        chunks: list[str] = []
        async for token in self.stream(
            system_prompt=system_prompt,
            messages=messages,
            tier=tier,
            max_tokens=max_tokens,
            image_b64=image_b64,
            image_mime=image_mime,
        ):
            chunks.append(token)
        return "".join(chunks).strip()

    async def stream(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tier: str = "tier1",
        max_tokens: int | None = None,
        image_b64: str | None = None,
        image_mime: str = "image/jpeg",
    ) -> AsyncIterator[str]:
        client = self._get_client()
        model = self._model_for_tier(tier)
        limit = max_tokens or self._settings.llm_max_tokens
        full_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *[dict(m) for m in messages]]
        base = self._settings.llm_base_url.rstrip("/")

        if self._is_ollama():
            if image_b64 and len(full_messages) > 1:
                full_messages[-1]["images"] = [image_b64]
            ollama_root = base.removesuffix("/v1")
            payload: dict[str, Any] = {
                "model": model,
                "messages": full_messages,
                "think": False,
                "stream": True,
                "keep_alive": "10m",
                "options": {
                    "temperature": 0.25,
                    "num_ctx": self._settings.llm_num_ctx,
                    "num_predict": limit,
                },
            }
            async with client.stream("POST", f"{ollama_root}/api/chat", json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    content = data.get("message", {}).get("content", "")
                    if content:
                        yield str(content)
                    if data.get("done"):
                        break
            return

        # OpenAI-compatible vLLM / Cloud endpoint
        v1_base = base if base.endswith("/v1") else f"{base}/v1"
        headers = {"Content-Type": "application/json"}
        if self._settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self._settings.llm_api_key}"

        payload = {
            "model": model,
            "messages": full_messages,
            "temperature": 0.25,
            "max_tokens": limit,
            "stream": True,
        }
        async with client.stream(
            "POST", f"{v1_base}/chat/completions", headers=headers, json=payload
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line.removeprefix("data:").strip()
                if raw == "[DONE]":
                    break
                data = json.loads(raw)
                choices = data.get("choices", [])
                if choices:
                    delta = choices[0].get("delta", {}).get("content", "")
                    if delta:
                        yield str(delta)


_llm_singleton: LLMFactory | None = None


def get_llm_factory() -> LLMFactory:
    global _llm_singleton
    if _llm_singleton is None:
        _llm_singleton = LLMFactory()
    return _llm_singleton
