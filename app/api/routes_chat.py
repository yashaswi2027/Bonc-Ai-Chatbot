from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import enforce_rate_limit
from app.core.cache import get_cache
from app.engine.pipeline import execute_confirmed_action, run_chat_stream

router = APIRouter(prefix="/api/ai/chat", tags=["AI Chat"])


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: str = "default"
    platform: str = "web"


class ConfirmActionRequest(BaseModel):
    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/stream")
async def chat_stream(
    body: ChatStreamRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> StreamingResponse:
    return StreamingResponse(
        run_chat_stream(
            message=body.message,
            session_id=body.session_id,
            token=token,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("")
async def chat_sync(
    body: ChatStreamRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    """Non-streaming JSON endpoint for simple mobile/REST clients."""
    meta: dict[str, Any] = {}
    tokens: list[str] = []
    done: dict[str, Any] = {}
    async for chunk in run_chat_stream(
        message=body.message,
        session_id=body.session_id,
        token=token,
    ):
        lines = [line for line in chunk.strip().splitlines() if line]
        if len(lines) < 2:
            continue
        event_name = lines[0].removeprefix("event:").strip()
        data = json.loads(lines[1].removeprefix("data:").strip())
        if event_name == "meta":
            meta = data
        elif event_name == "token":
            tokens.append(str(data.get("text", "")))
        elif event_name == "done":
            done = data
    return {
        "reply": "".join(tokens).strip(),
        "intent": meta.get("intent", "general"),
        "cards": meta.get("cards", []),
        "actions": meta.get("actions", []),
        "confirmation": meta.get("confirmation"),
        "cached": meta.get("cached", False),
        "latency_ms": done.get("latency_ms", 0.0),
    }


@router.post("/confirm-action")
async def confirm_action(
    body: ConfirmActionRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    return await execute_confirmed_action(
        action_type=body.action_type,
        payload=body.payload,
        token=token,
    )


@router.get("/history/{session_id}")
async def chat_history(session_id: str) -> dict[str, Any]:
    return {"session_id": session_id, "messages": await get_cache().get_history(session_id)}
