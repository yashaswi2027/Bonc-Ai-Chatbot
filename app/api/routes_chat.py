from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import enforce_rate_limit
from app.config import get_settings
from app.core.cache import get_cache
from app.core.guardrails import check_output_guardrails
from app.core.llm_factory import get_llm_factory, load_prompts
from app.core.media_parser import parse_uploaded_media
from app.core.resume_parser import ResumeParseError, parse_resume_bytes
from app.core.session_state import load_session_state, save_session_state
from app.db.sql_reader import decode_user_id_from_token
from app.engine.pipeline import execute_confirmed_action, run_chat_stream

router = APIRouter(prefix="/api/ai", tags=["AI Chat"])
feedback_log = logging.getLogger("bonc.feedback")
_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")


def _resolve_session_id(raw: str | None) -> str:
    val = (raw or "").strip()
    if not val or val == "default":
        return f"sess_{uuid.uuid4().hex}"
    if not _SESSION_ID_RE.match(val):
        raise HTTPException(
            status_code=422,
            detail="session_id must be 8-64 characters (letters, digits, '-' or '_').",
        )
    return val


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: str = ""
    platform: str = "web"


class ConfirmActionRequest(BaseModel):
    action_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None


class FeedbackRequest(BaseModel):
    request_id: str = ""
    session_id: str = "default"
    rating: Literal["up", "down"]
    reason: str = Field(default="", max_length=500)


@router.post("/chat/session")
async def create_session(token: str | None = Depends(enforce_rate_limit)) -> dict[str, Any]:
    """Generate a new backend-managed session_id."""
    sid = f"sess_{uuid.uuid4().hex}"
    user_id = decode_user_id_from_token(token)
    state = await load_session_state(sid, user_id)
    from app.core.session_state import save_session_state
    await save_session_state(state)
    return {"session_id": sid, "format": "sess_<uuid4_hex>"}


@router.post("/chat/stream")
async def chat_stream(
    body: ChatStreamRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> StreamingResponse:
    sid = _resolve_session_id(body.session_id)
    return StreamingResponse(
        run_chat_stream(
            message=body.message,
            session_id=sid,
            token=token,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat")
async def chat_sync(
    body: ChatStreamRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    """Non-streaming JSON endpoint for simple mobile/REST clients."""
    sid = _resolve_session_id(body.session_id)
    meta: dict[str, Any] = {}
    tokens: list[str] = []
    done: dict[str, Any] = {}
    async for chunk in run_chat_stream(
        message=body.message,
        session_id=sid,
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
        "session_id": sid,
        "reply": "".join(tokens).strip(),
        "intent": meta.get("intent", "general"),
        "doc_type": meta.get("doc_type"),
        "cards": meta.get("cards", []),
        "actions": meta.get("actions", []),
        "confirmation": meta.get("confirmation"),
        "suggested_chips": meta.get("suggested_chips", []),
        "cached": meta.get("cached", False),
        "request_id": meta.get("request_id"),
        "latency_ms": done.get("latency_ms", 0.0),
    }


@router.post("/chat/confirm-action")
async def confirm_action(
    body: ConfirmActionRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    return await execute_confirmed_action(
        action_type=body.action_type,
        payload=body.payload,
        token=token,
        idempotency_key=body.idempotency_key,
    )


@router.post("/chat/feedback")
async def chat_feedback(
    body: FeedbackRequest,
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    entry = {
        "request_id": body.request_id,
        "session_id": body.session_id,
        "rating": body.rating,
        "reason": body.reason,
        "user_id": decode_user_id_from_token(token) or "guest",
        "ts": round(time.time(), 2),
    }
    feedback_log.info(json.dumps(entry))
    await get_cache().set_json(f"fb:{body.session_id}:{body.request_id or int(time.time())}", entry, ttl_sec=86400)
    return {"ok": True, "recorded": True}


@router.post("/resume/analyze")
async def analyze_resume(
    file: UploadFile = File(...),
    target_role: str = Form(default=""),
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    """In-memory PDF/DOCX resume critique (never stored in Qdrant or disk)."""
    user_id = decode_user_id_from_token(token)
    if get_settings().require_auth and not user_id:
        raise HTTPException(status_code=401, detail="Authentication required.")
    raw = await file.read()
    try:
        parsed = parse_resume_bytes(file.filename or "resume.pdf", raw)
    except ResumeParseError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc

    prompts = load_prompts()
    role_note = f"Target Role: {target_role}\n" if target_role else ""
    system_prompt = f"{prompts['resume_critique']}\n\n{role_note}<resume_text>\n{parsed.text}\n</resume_text>"
    try:
        critique = await get_llm_factory().complete(
            system_prompt=system_prompt,
            messages=[{"role": "user", "content": "Analyze my resume and suggest ATS improvements."}],
            tier="tier2",
            max_tokens=450,
        )
    except Exception:
        critique = (
            f"Resume parsed successfully ({parsed.pages} page(s), {len(parsed.text)} chars). "
            "LLM server is currently offline — please retry shortly for full ATS critique."
        )
    return {
        "ok": True,
        "filename": parsed.filename,
        "pages": parsed.pages,
        "extracted_chars": len(parsed.text),
        "critique": critique,
    }


@router.post("/media/upload")
async def upload_media(
    file: UploadFile = File(...),
    session_id: str = Form(default="default"),
    question: str = Form(default=""),
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    """ChatGPT-style ephemeral media upload (PDF/DOCX/TXT/MD/PNG/JPG/WEBP) with strict PII scrubbing."""
    user_id = decode_user_id_from_token(token)
    raw = await file.read()
    try:
        media = parse_uploaded_media(file.filename or "upload.bin", raw)
    except ResumeParseError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc

    state = await load_session_state(session_id, user_id)
    state.attached_media = {
        "filename": media.filename,
        "media_kind": media.media_kind,
        "mime_type": media.mime_type,
        "text": media.text,
        "image_b64": media.image_b64,
    }
    await save_session_state(state)

    reply = ""
    if question.strip():
        prompts = load_prompts()
        if media.media_kind == "image":
            sys_prompt = f"{prompts['media_qa']}\n\nUploaded Image: {media.filename}"
        else:
            safe_doc = media.text.replace("<attached_media>", "").replace("</attached_media>", "")
            sys_prompt = f"{prompts['media_qa']}\n\n<attached_media>\n{safe_doc}\n</attached_media>"
        try:
            raw_reply = await get_llm_factory().complete(
                system_prompt=sys_prompt,
                messages=[{"role": "user", "content": question.strip()}],
                tier="tier2",
                max_tokens=400,
                image_b64=media.image_b64 or None,
                image_mime=media.mime_type,
            )
            reply = check_output_guardrails(raw_reply)
        except Exception:
            reply = f"File '{media.filename}' uploaded safely (PII redacted: {media.pii_redacted_count}). LLM server is offline right now."
    else:
        reply = f"'{media.filename}' attached ({media.media_kind}). PII items masked: {media.pii_redacted_count}. Ab is file/image ke baare mein koi bhi sawaal puchein."

    return {
        "ok": True,
        "filename": media.filename,
        "media_kind": media.media_kind,
        "pii_redacted_count": media.pii_redacted_count,
        "reply": reply,
    }


@router.get("/chat/history/{session_id}")
async def chat_history(
    session_id: str,
    token: str | None = Depends(enforce_rate_limit),
) -> dict[str, Any]:
    user_id = decode_user_id_from_token(token)
    state = await load_session_state(session_id, user_id)
    if get_settings().require_auth and state.user_id and user_id != state.user_id:
        raise HTTPException(status_code=403, detail="Session belongs to another user.")
    return {"session_id": session_id, "messages": await get_cache().get_history(session_id)}
