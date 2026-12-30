from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

from app.config import get_settings
from app.core.cache import get_cache
from app.core.guardrails import check_input_guardrails, check_output_guardrails, redact_pii
from app.core.llm_factory import get_llm_factory, load_prompts
from app.core.session_state import load_session_state, save_session_state
from app.db.sql_reader import decode_user_id_from_token, get_sql_reader
from app.engine.router import route_query
from app.rag.qdrant_store import RetrievedDoc, get_rag_store
from app.tools.bonc_tools import (
    build_boncme_deeplink,
    create_community,
    create_product,
    create_support_ticket,
    fetch_available_campaigns,
    fetch_boncme_messages,
    fetch_boncme_unread,
    fetch_campaign_report,
    fetch_enquiry_analytics,
    fetch_live_products,
    fetch_notifications,
    fetch_pending_connections,
    fetch_post_analytics,
    fetch_profile_completeness,
    fetch_recent_activity,
    fetch_top_post_analytics,
    fetch_user_credits,
    forward_boncme_post,
    publish_post,
    search_connections,
    submit_rfq,
    update_business_profile,
)

audit_log = logging.getLogger("bonc.audit")

ALLOWED_ACTIONS = frozenset({
    "create_rfq",
    "update_profile",
    "publish_post",
    "create_product",
    "create_group",
    "forward_post",
    "create_support_ticket",
})


def format_attached_media_context(
    files: list[dict[str, Any]],
    max_total_chars: int = 6000,
) -> tuple[str, str | None, str]:
    """Build combined prompt context for all uploaded files in a session within a char budget.

    Returns (context_text, latest_image_b64, latest_image_mime).
    """
    if not files:
        return "", None, "image/jpeg"

    doc_files = [f for f in files if f.get("media_kind") != "image"]
    per_doc_budget = max(800, max_total_chars // max(1, len(doc_files))) if doc_files else max_total_chars
    blocks: list[str] = []
    latest_image_b64: str | None = None
    latest_image_mime = "image/jpeg"

    for idx, media in enumerate(files, start=1):
        fname = str(media.get("filename") or f"file_{idx}").replace('"', "'")
        if media.get("media_kind") == "image":
            latest_image_b64 = media.get("image_b64") or latest_image_b64
            latest_image_mime = str(media.get("mime_type") or latest_image_mime)
            blocks.append(f"Uploaded Image #{idx}: {fname} (never reveal private phone/email/IDs from image).")
        else:
            safe_doc = (
                str(media.get("text") or "")
                .replace("<attached_media", "")
                .replace("</attached_media>", "")
            )[:per_doc_budget]
            blocks.append(f'Uploaded Document #{idx} ({fname}):\n<attached_media filename="{fname}">\n{safe_doc}\n</attached_media>')

    return "\n\n".join(blocks), latest_image_b64, latest_image_mime


_MEDIA_REF_RE = re.compile(
    r"\b(?:files?|documents?|docs?|pdfs?|images?|photos?|pictures?|screenshots?|uploaded|attachments?)\b",
    re.IGNORECASE,
)


def _sql_dict_to_doc(row: dict[str, Any]) -> RetrievedDoc:
    return RetrievedDoc(
        id=str(row.get("id", "")),
        doc_type=str(row.get("doc_type", "product")),
        title=str(row.get("title", "BONC Item")),
        content=str(row.get("content", "")),
        category=str(row.get("category", "")),
        city=str(row.get("city", "")),
        is_verified=bool(row.get("is_verified", True)),
        rating=float(row.get("rating", 0.0)),
        route=str(row.get("route", "")),
        score=0.95,
        vendor_name=str(row.get("vendor_name", "")),
        price=str(row.get("price", "")),
        skills=str(row.get("skills", "")),
        work_mode=str(row.get("work_mode", "")),
        experience_min=int(row.get("experience_min") or 0),
        is_featured=bool(row.get("is_featured", False)),
        created_at_ts=int(row.get("created_at_ts") or 0),
        owner_user_id=str(row.get("owner_user_id", "")),
        image_url=str(row.get("image_url", "")),
    )


def _merge_docs(primary: list[RetrievedDoc], secondary: list[RetrievedDoc], limit: int = 5) -> list[RetrievedDoc]:
    merged: list[RetrievedDoc] = []
    seen_ids: set[str] = set()
    seen_titles: set[str] = set()
    for d in [*primary, *secondary]:
        id_key = f"{d.doc_type}:{d.id or d.title.lower()}"
        title_key = f"{d.doc_type}:{' '.join(d.title.lower().split())}"
        if id_key in seen_ids or title_key in seen_titles:
            continue
        seen_ids.add(id_key)
        seen_titles.add(title_key)
        merged.append(d)
        if len(merged) >= limit:
            break
    return merged


def _clean_price(price: str | None) -> str:
    val = (price or "").strip()
    if val.lower() in {"", "yes", "no", "true", "false", "n/a", "na", "null", "none", "0", "0.0", "0.00", "inr 0", "inr 0.00"}:
        return ""
    return val


def _format_docs_for_prompt(
    docs: list[RetrievedDoc],
    live_items: list[dict[str, Any]],
    biz_compare: list[dict[str, Any]] | None = None,
) -> str:
    lines: list[str] = []
    for d in docs[:5]:
        verified_label = "Yes" if d.is_verified else "No"
        cleaned_price = _clean_price(d.price)
        price_part = f" | Price/Salary: {cleaned_price}" if cleaned_price else ""
        vendor_part = f" | By: {d.vendor_name}" if d.vendor_name else ""
        mode_part = f" | Mode: {d.work_mode}" if d.work_mode else ""
        lines.append(
            f"- [{d.doc_type}] {d.title}{vendor_part} | Category: {d.category or 'General'} "
            f"| City: {d.city or 'Pan India'}{price_part}{mode_part} | Verified: {verified_label} "
            f"| Info: {d.content[:180]}"
        )
    for item in live_items[:3]:
        price = str(item.get("price") or "Price on Request")
        if price in {"0", "0.0", "0.00", "INR 0", "INR 0.00"}:
            price = "Price on Request"
        lines.append(
            f"- [live_product] {item.get('title', 'Product')} | Vendor: {item.get('vendor_name', '')} "
            f"| City: {item.get('city', '')} | Price: {price}"
        )
    for b in (biz_compare or [])[:4]:
        lines.append(
            f"- [business_services] {b['business_name']} | City: {b['city'] or 'Pan India'} "
            f"| Category: {b['category']} | Verified: {'Yes' if b['is_verified'] else 'No'} "
            f"| Services: {b['services'][:160]} | Pricing: {b['pricing']} | Terms: {b['terms']}"
        )
    return "\n".join(lines)


def _default_route(doc_type: str, doc_id: str) -> str:
    if doc_type == "job":
        return f"/careers/job/{doc_id}"
    prefix = "business" if doc_type == "vendor" else doc_type
    return f"/{prefix}/{doc_id}"


def _normalize_route(doc_type: str, doc_id: str, raw_route: str) -> str:
    route = (raw_route or "").strip()
    if doc_type == "job" and route.startswith("/job/"):
        return "/careers" + route
    return route or _default_route(doc_type, doc_id)


def _build_cards(
    docs: list[RetrievedDoc],
    live_items: list[dict[str, Any]],
    biz_compare: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for d in docs[:5]:
        seen_titles.add(d.title.lower())
        parts = [p for p in (d.vendor_name or d.category, d.city, _clean_price(d.price), d.work_mode) if p]
        cards.append(
            {
                "type": d.doc_type,
                "id": d.id,
                "title": d.title,
                "subtitle": " • ".join(parts),
                "verified": d.is_verified,
                "route": _normalize_route(d.doc_type, d.id, d.route),
                "image_url": d.image_url or None,
                "score": d.score,
            }
        )
    for b in (biz_compare or [])[:3]:
        name = b.get("business_name", "")
        if not name or name.lower() in seen_titles:
            continue
        seen_titles.add(name.lower())
        parts = [p for p in (b.get("category"), b.get("city"), b.get("pricing")) if p]
        cards.append(
            {
                "type": "vendor",
                "id": b.get("id", ""),
                "title": name,
                "subtitle": " • ".join(parts),
                "verified": bool(b.get("is_verified", True)),
                "route": b.get("route") or f"/business/{b.get('id', '')}",
                "image_url": b.get("image_url") or None,
            }
        )
    for item in live_items[:3]:
        title = str(item.get("title", "BONC Product"))
        if title.lower() in seen_titles:
            continue
        cards.append(
            {
                "type": "product",
                "id": str(item.get("id", "")),
                "title": title,
                "subtitle": f"{item.get('vendor_name', '')} • {item.get('city', '')}".strip(" •"),
                "verified": bool(item.get("is_verified", False)),
                "route": f"/product/{item.get('id', '')}",
                "image_url": item.get("image_url") or None,
            }
        )
    return cards[:5]


_SOCIAL_INTENTS = frozenset({"greeting", "smalltalk_thanks", "smalltalk_bye", "bot_identity", "conversation_done"})

_HINDI_SOCIAL_HINTS = (
    "namaste", "namaskar", "pranam", "salaam", "salam",
    "kaise", "kya haal", "shukriya", "dhanyawad", "dhanyavaad",
    "alvida", "tum kaun", "aap kaun", "tumhara naam", "apna parichay",
)

_COUNT_LABELS = {
    "article": ("article", "articles"),
    "job": ("job", "jobs"),
    "product": ("product", "products"),
    "vendor": ("business", "businesses"),
    "community": ("community", "communities"),
}


def _direct_social_reply(intent: str, message: str) -> str:
    lower = message.lower().strip()
    is_hindi = any(h in lower for h in _HINDI_SOCIAL_HINTS)

    if intent == "greeting":
        if is_hindi:
            return "Namaste! Main BONC Assistant hoon, BONC Network ka AI assistant. Batayein, aaj main aapki kya madad kar sakta hoon?"
        if "good morning" in lower:
            return "Good morning! I'm BONC Assistant, your AI assistant on BONC Network. How can I help you today?"
        if "good afternoon" in lower:
            return "Good afternoon! I'm BONC Assistant, your AI assistant on BONC Network. How can I help you today?"
        if "good evening" in lower:
            return "Good evening! I'm BONC Assistant, your AI assistant on BONC Network. How can I help you today?"
        return "Hello! I'm BONC Assistant, your AI assistant on BONC Network. How can I help you today?"

    if intent == "smalltalk_thanks":
        if is_hindi:
            return "Aapka swagat hai! Aur kuch madad chahiye ho to batayein."
        if any(k in lower for k in ("thank", "thx", "ty")):
            return "You're welcome! Let me know if you need anything else."
        return "Got it! Let me know whenever you need help."

    if intent == "smalltalk_bye":
        if is_hindi:
            return "Alvida! Zarurat ho to kabhi bhi wapas aayein."
        return "Goodbye! Feel free to reach out anytime on BONC Network."

    if intent == "conversation_done":
        if is_hindi:
            return "Aapka swagat hai! Aur kuch madad chahiye ho to kabhi bhi puchein."
        return "You're welcome! Feel free to ask anytime on BONC Network."

    # bot_identity
    if is_hindi:
        return "Main BONC Assistant hoon — BONC Network ka AI assistant. Batayein, kis cheez mein madad chahiye?"
    return "I'm BONC Assistant, the AI assistant for BONC Network. How can I help you today?"


def _format_count_reply(counts: dict[str, int], doc_type: str | None, city: str | None) -> str:
    if not counts:
        return "Live database counts are temporarily unavailable. Please try again shortly."
    city_suffix = f" in **{city.title()}**" if city else ""
    if doc_type and doc_type in counts:
        n = counts[doc_type]
        singular, plural = _COUNT_LABELS.get(doc_type, (doc_type, f"{doc_type}s"))
        word = singular if n == 1 else plural
        return f"There {'is' if n == 1 else 'are'} currently **{n}** {word}{city_suffix} on BONC Network."
    parts = []
    for k, n in counts.items():
        singular, plural = _COUNT_LABELS.get(k, (k, f"{k}s"))
        parts.append(f"**{n}** {singular if n == 1 else plural}")
    if len(parts) == 1:
        joined = parts[0]
    elif len(parts) == 2:
        joined = f"{parts[0]} and {parts[1]}"
    else:
        joined = ", ".join(parts[:-1]) + f", and {parts[-1]}"
    return f"Currently on BONC Network{city_suffix}, there are {joined}."


def _suggested_chips(intent: str, doc_type: str | None) -> list[str]:
    if intent == "greeting":
        return ["Search products", "Search jobs", "Latest AI articles", "Find businesses"]
    if intent == "search" and doc_type == "job":
        return ["More info on 1st", "Only remote", "Compare first two", "Enough, thanks"]
    if intent == "search" and doc_type in {"product", "vendor"}:
        return ["More info on 1st", "Compare first two", "Show more options", "Enough, thanks"]
    if intent == "search" and doc_type == "article":
        return ["Summarize 1st one", "Latest AI articles", "Enough, thanks"]
    if intent == "search" and doc_type == "community":
        return ["More info on 1st", "Show more options", "Enough, thanks"]
    if intent in {"followup_qa", "compare_entity", "compare_concept", "recommend", "help_faq"}:
        return ["Show more options", "Enough, thanks"]
    if intent == "content_create":
        return ["Make it shorter", "Publish this post"]
    return []


def _serialize_docs_for_state(docs: list[RetrievedDoc], cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {d.id: d for d in docs if d.id}
    saved: list[dict[str, Any]] = []
    for c in cards[:5]:
        d = by_id.get(c.get("id", ""))
        saved.append({
            "id": str(c.get("id", "")),
            "doc_type": str(c.get("type", "product")),
            "title": str(c.get("title", "")),
            "vendor_name": d.vendor_name if d else "",
            "category": d.category if d else "",
            "city": d.city if d else "",
            "price": d.price if d else "",
            "work_mode": d.work_mode if d else "",
            "experience_min": d.experience_min if d else 0,
            "is_verified": bool(c.get("verified", False)),
            "content": (d.content[:400] if d else str(c.get("subtitle", ""))),
            "route": str(c.get("route", "")),
            "owner_user_id": d.owner_user_id if d else "",
            "image_url": c.get("image_url") or "",
        })
    return saved


def _docs_from_state(rows: list[dict[str, Any]]) -> list[RetrievedDoc]:
    return [
        RetrievedDoc(
            id=str(r.get("id", "")),
            doc_type=str(r.get("doc_type", "product")),
            title=str(r.get("title", "BONC Item")),
            content=str(r.get("content", "")),
            category=str(r.get("category", "")),
            city=str(r.get("city", "")),
            is_verified=bool(r.get("is_verified", False)),
            rating=0.0,
            route=str(r.get("route", "")),
            score=0.95,
            vendor_name=str(r.get("vendor_name", "")),
            price=str(r.get("price", "")),
            work_mode=str(r.get("work_mode", "")),
            experience_min=int(r.get("experience_min") or 0),
            owner_user_id=str(r.get("owner_user_id", "")),
            image_url=str(r.get("image_url", "")),
        )
        for r in rows[:5]
    ]


async def run_chat_stream(
    message: str,
    session_id: str,
    token: str | None = None,
) -> AsyncIterator[str]:
    """End-to-end async SSE pipeline covering all 15 BONC Assistant features."""
    started = time.perf_counter()
    request_id = f"req_{uuid.uuid4().hex[:10]}"
    cache = get_cache()
    settings = get_settings()
    user_id = decode_user_id_from_token(token)

    def _sse(event: str, payload: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def _meta(
        intent: str,
        *,
        doc_type: str | None = None,
        cards: list[dict[str, Any]] | None = None,
        actions: list[dict[str, Any]] | None = None,
        confirmation: dict[str, Any] | None = None,
        chips: list[str] | None = None,
        cached: bool = False,
    ) -> dict[str, Any]:
        return {
            "intent": intent,
            "doc_type": doc_type,
            "cards": cards or [],
            "actions": actions or [],
            "confirmation": confirmation,
            "suggested_chips": chips if chips is not None else _suggested_chips(intent, doc_type),
            "cached": cached,
            "request_id": request_id,
        }

    # 1) Pre-LLM Guardrails (<1ms)
    guard = check_input_guardrails(message)
    if not guard.allowed:
        yield _sse("meta", _meta(guard.reason, chips=[]))
        yield _sse("token", {"text": guard.reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1), "model_tier": "guardrail"})
        return

    # 2) Load SessionState + Route
    state = await load_session_state(session_id, user_id)
    decision = await route_query(message, state=state)
    active_intent = decision.intent

    # Fast deterministic path for greetings / smalltalk / identity (no LLM, no Qdrant, no cards, preserve session state)
    if active_intent in _SOCIAL_INTENTS:
        reply = _direct_social_reply(active_intent, message)
        yield _sse("meta", _meta(active_intent, chips=[]))
        yield _sse("token", {"text": reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1), "model_tier": "deterministic"})
        return

    # 3) Strict Auth Gate for Protected Intents (only when REQUIRE_AUTH=true)
    if settings.require_auth and decision.auth_required and not user_id:
        yield _sse("meta", _meta(active_intent, actions=[{"type": "auth", "label": "Sign In to BONC", "route": "/login"}], chips=[]))
        yield _sse("token", {"text": "Yeh feature use karne ke liye please apne BONC account me Sign In karein."})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1), "model_tier": "auth_gate"})
        return

    # 4) Cache check ONLY for anonymous, non-personalized, public reads
    cache_key = "resp:" + hashlib.sha256(message.strip().lower().encode("utf-8")).hexdigest()[:24]
    if token is None and not decision.personalized and not decision.auth_required and active_intent in {"search", "compare_concept", "help_faq"}:
        cached = await cache.get_json(cache_key)
        if isinstance(cached, dict) and cached.get("reply"):
            yield _sse(
                "meta",
                _meta(
                    cached.get("intent", "cached"),
                    doc_type=cached.get("doc_type"),
                    cards=cached.get("cards", []),
                    actions=cached.get("actions", []),
                    cached=True,
                ),
            )
            yield _sse("token", {"text": cached["reply"]})
            yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1), "model_tier": "cache"})
            return

    rag = get_rag_store()
    sql = get_sql_reader()
    cards: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    confirmation: dict[str, Any] | None = None
    context_text = ""
    prompt_key = "rag_answer"
    direct_reply: str | None = None
    log_redacted = False

    # --- HITL Action Flows (Feature #15) — LLM generates natural draft explanation ---
    if active_intent == "action_rfq":
        idem_key = str(uuid.uuid4())
        confirmation = {
            "action_type": "create_rfq",
            "idempotency_key": idem_key,
            "title": "Confirm RFQ Submission",
            "summary": f"Create B2B Request for Quote for: {decision.topic}",
            "payload": {"requirement": message, "topic": decision.topic, "quantity": "Standard"},
        }
        actions.append({"type": "deeplink", "label": "Open Quick Quote", "route": "/quick-quote"})
        context_text = f"HITL Confirmation Card attached for RFQ on '{decision.topic}'. Ask user to review and click Confirm before submission."

    elif active_intent == "action_profile":
        idem_key = str(uuid.uuid4())
        confirmation = {
            "action_type": "update_profile",
            "idempotency_key": idem_key,
            "title": "Confirm Business Profile Update",
            "summary": "Review Before/After profile bio update before saving",
            "payload": {"bio_note": message},
        }
        actions.append({"type": "deeplink", "label": "Edit Profile", "route": "/profile/edit"})
        context_text = "HITL Confirmation Card attached for Business Profile update. Inform user to review the preview and click Confirm."

    elif active_intent == "action_publish_post":
        idem_key = str(uuid.uuid4())
        confirmation = {
            "action_type": "publish_post",
            "idempotency_key": idem_key,
            "title": "Confirm Post Publication",
            "summary": f"Publish B2B post on BONC: {decision.topic}",
            "payload": {"title": decision.topic.title(), "body": message, "visibility": "Public"},
        }
        context_text = f"HITL Confirmation Card attached for publishing post '{decision.topic}'. Ask user to review and click Confirm."

    elif active_intent == "action_create_product":
        idem_key = str(uuid.uuid4())
        confirmation = {
            "action_type": "create_product",
            "idempotency_key": idem_key,
            "title": "Confirm Product Listing",
            "summary": f"Create product listing: {decision.topic} (Requires Business Profile)",
            "payload": {"name": decision.topic.title(), "description": message, "price": "Price on Request"},
        }
        actions.append({"type": "deeplink", "label": "Upload Product Images", "route": "/products/new"})
        context_text = f"HITL Confirmation Card attached for product listing '{decision.topic}'. Ask user to verify price/category and click Confirm."

    elif active_intent == "action_create_group":
        idem_key = str(uuid.uuid4())
        confirmation = {
            "action_type": "create_group",
            "idempotency_key": idem_key,
            "title": "Confirm Community Creation",
            "summary": f"Create new community group: {decision.topic}",
            "payload": {"name": decision.topic.title(), "description": message, "visibility": "Public"},
        }
        context_text = f"HITL Confirmation Card attached for creating community '{decision.topic}'. Ask user to verify name/description/visibility and click Confirm."

    elif active_intent == "action_support_ticket":
        idem_key = str(uuid.uuid4())
        priority = "high" if any(k in message.lower() for k in ("hacked", "fraud", "urgent", "locked", "harassment")) else "normal"
        confirmation = {
            "action_type": "create_support_ticket",
            "idempotency_key": idem_key,
            "title": "Confirm Support Ticket",
            "summary": f"Raise BONC Support Ticket (priority: {priority})",
            "payload": {"issue_category": "Account/Support", "description": message, "priority": priority},
        }
        actions.append({"type": "deeplink", "label": "Support Center", "route": "/support"})
        context_text = f"HITL Confirmation Card attached for Support Ticket (priority: {priority}). Guide user to click Confirm to submit."

    elif active_intent == "count":
        counts = await sql.count_entities(doc_type=decision.doc_type, city=decision.city)
        direct_reply = _format_count_reply(counts, decision.doc_type, decision.city)

    # --- Data-backed & LLM-narrated Flows ---
    docs: list[RetrievedDoc] = []
    live_items: list[dict[str, Any]] = []
    biz_compare: list[dict[str, Any]] = []
    attached_image_b64: str | None = None
    attached_image_mime: str = "image/jpeg"

    attached_files = state.attached_files or ([state.attached_media] if state.attached_media else [])
    has_media = bool(attached_files)
    asks_about_media = has_media and (
        active_intent == "general"
        or (
            active_intent in {"search", "compare_entity", "compare_concept", "recommend"}
            and bool(_MEDIA_REF_RE.search(message))
        )
    )

    if active_intent == "greeting":
        prompt_key = "greeting"
    elif active_intent == "conversation_done":
        prompt_key = "conversation_done"
    elif active_intent == "followup_qa":
        prompt_key = "followup_qa"
        saved_docs = _docs_from_state(state.last_result_docs)
        if saved_docs:
            # If user asked about a specific item (by ordinal or title words), narrow cards & context to ONLY that item
            lower_msg = message.lower()
            target_docs: list[RetrievedDoc] = []
            if any(k in lower_msg for k in ("1st", "first one")) and len(saved_docs) >= 1:
                target_docs = [saved_docs[0]]
            elif any(k in lower_msg for k in ("2nd", "second one")) and len(saved_docs) >= 2:
                target_docs = [saved_docs[1]]
            elif any(k in lower_msg for k in ("3rd", "third one")) and len(saved_docs) >= 3:
                target_docs = [saved_docs[2]]
            else:
                msg_tokens = {w for w in re.findall(r"[a-z0-9]+", lower_msg) if len(w) >= 2}
                scored: list[tuple[float, RetrievedDoc]] = []
                for sd in saved_docs:
                    title_tokens = {w for w in re.findall(r"[a-z0-9]+", sd.title.lower()) if len(w) >= 2}
                    overlap = sum(
                        1 for tw in title_tokens
                        if tw in msg_tokens or (len(tw) >= 4 and any(len(mw) >= 4 and SequenceMatcher(None, mw, tw).ratio() >= 0.78 for mw in msg_tokens))
                    )
                    if overlap >= 3 or (title_tokens and overlap == len(title_tokens)):
                        coverage = overlap / max(len(title_tokens), 1)
                        scored.append((overlap + coverage, sd))
                if scored:
                    scored.sort(key=lambda x: x[0], reverse=True)
                    best_overlap = scored[0][0]
                    target_docs = [sd for ov, sd in scored if ov == best_overlap][:1]

            docs = target_docs or saved_docs
            cards = _build_cards(docs, [])
            context_text = (
                f"Previous Topic: {state.topic or 'BONC search'}\n"
                f"Focused BONC Item(s) (answer ONLY about these):\n"
                + _format_docs_for_prompt(docs, [])
            )
        else:
            combined_q = f"{state.topic} {message}".strip()
            docs = await rag.hybrid_search(combined_q, top_k=5, doc_type=state.doc_type)
            cards = _build_cards(docs, [])
            context_text = (
                f"Previous Topic: {state.topic}\n"
                + _format_docs_for_prompt(docs, [])
            )
    elif active_intent in {
        "action_rfq", "action_profile", "action_publish_post",
        "action_create_product", "action_create_group", "action_support_ticket", "count",
    }:
        pass

    elif asks_about_media and attached_files:
        active_intent = "media_qa"
        prompt_key = "media_qa"
        context_text, attached_image_b64, attached_image_mime = format_attached_media_context(attached_files)

    elif active_intent == "content_create":
        prompt_key = "content_create"
        safe_input = message.replace("<user_text>", "").replace("</user_text>", "")
        context_text = f"<user_text>\n{safe_input}\n</user_text>"
        actions.append({"type": "deeplink", "label": "Create Post", "route": "/posts/new"})

    elif active_intent == "resume_help":
        direct_reply = "Please upload your resume (**PDF/DOCX, max 5 MB, unlocked**) using the **Resume** button below, and I'll share a concise ATS review with improvements."
        actions.append({"label": "Upload Resume (PDF/DOCX)", "route": "/api/ai/resume/analyze", "type": "upload_resume"})

    elif active_intent == "career_roadmap":
        prompt_key = "career_roadmap"
        docs = await rag.hybrid_search(decision.topic, top_k=3, doc_types=["job", "article"])
        cards = _build_cards(docs, [])
        context_text = _format_docs_for_prompt(docs, [])

    elif active_intent == "profile_completeness":
        comp = await fetch_profile_completeness(token=token)
        if comp:
            context_text = f"Profile Completeness Data: {json.dumps(comp)}"
        else:
            ctx = await sql.fetch_user_context(user_id) if user_id else None
            if ctx:
                missing = [k for k in ("city", "profession", "skills", "target_roles", "industries") if not ctx.get(k)]
                pct = round(((5 - len(missing)) / 5) * 100)
                context_text = f"Profile Completion: {pct}% | Missing Fields: {missing} | Existing: {ctx}"
            else:
                context_text = "Profile data temporarily unavailable."
        actions.append({"type": "deeplink", "label": "Edit Profile", "route": "/profile/edit"})

    elif active_intent == "profile_bio":
        prompt_key = "content_create"
        ctx = await sql.fetch_user_context(user_id) if user_id else None
        context_text = f"User Profile Facts (never invent credentials): {json.dumps(ctx or {})}"
        actions.append({"type": "deeplink", "label": "Edit Profile", "route": "/profile/edit"})

    elif active_intent == "icp_customers":
        ctx = await sql.fetch_user_context(user_id) if user_id else None
        q = " ".join((ctx or {}).get("industries", [])[:2] + (ctx or {}).get("skills", [])[:2]) or decision.topic
        docs = await rag.hybrid_search(q, top_k=5, doc_type="vendor")
        cards = _build_cards(docs, [])
        context_text = f"Public B2B Companies & Demand Signals (never leak private phones/emails):\n{_format_docs_for_prompt(docs, [])}"

    elif active_intent == "boncme_unread":
        data = await fetch_boncme_unread(token=token)
        log_redacted = True
        if data.get("forbidden"):
            direct_reply = "Aap sirf apne khud ke BONC.me messages dekh sakte hain (403 Forbidden)."
        elif not data:
            direct_reply = "Live BONC.me inbox abhi available nahi hai (.NET `/api/bonc-me/threads` check karein)."
        else:
            context_text = f"Unread BONC.me Threads: {json.dumps(data)}"
            actions.append({"type": "deeplink", "label": "Open BONC.me", "route": "/bonc-me"})

    elif active_intent == "boncme_summary":
        since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        data = await fetch_boncme_messages(since_iso=since, limit=200, token=token)
        log_redacted = True
        if data.get("forbidden"):
            direct_reply = "Access denied (403)."
        elif not data:
            direct_reply = "Last week ke BONC.me messages abhi fetch nahi ho paaye (.NET API pending)."
        else:
            context_text = f"Last 7 Days BONC.me Messages (ephemeral, do not log): {json.dumps(data)}"

    elif active_intent == "boncme_forward":
        connections = await search_connections(decision.topic, token=token)
        log_redacted = True
        if not connections:
            direct_reply = "Kis connection ko post forward karni hai? Kripya unka exact naam batayein (ya `.NET /api/connections/search` connect karein)."
        else:
            idem_key = str(uuid.uuid4())
            first = connections[0]
            confirmation = {
                "action_type": "forward_post",
                "idempotency_key": idem_key,
                "title": "Confirm Post Forward",
                "summary": f"Forward post to {first.get('name', 'Recipient')}",
                "payload": {"recipient_id": first.get("id", ""), "post_id": state.last_result_ids[0] if state.last_result_ids else ""},
            }
            direct_reply = f"Post **{first.get('name', 'connection')}** ko forward karne ke liye preview ready hai. **Confirm** karein."

    elif active_intent == "credits_balance":
        credits_info = await fetch_user_credits(token=token)
        context_text = f"Live User Credit Balance (exact numbers only): {json.dumps(credits_info)}"
        actions.extend([{"type": "deeplink", "label": "Add Credits", "route": "/credits"}, {"type": "deeplink", "label": "Open Campaigns", "route": "/campaigns"}])

    elif active_intent == "campaigns_available":
        camps = await fetch_available_campaigns(token=token)
        context_text = f"Available Campaigns: {json.dumps(camps or {'note': 'No active campaign packages returned from .NET API.'})}"
        actions.append({"type": "deeplink", "label": "Open Campaigns", "route": "/campaigns"})

    elif active_intent == "campaign_report":
        prompt_key = "analytics_explain"
        rep = await fetch_campaign_report("latest", token=token)
        context_text = f"Verified Campaign Report Metrics: {json.dumps(rep or {'note': 'No campaign report returned from .NET API.'})}"
        actions.append({"type": "deeplink", "label": "Open Campaigns", "route": "/campaigns"})

    elif active_intent == "notifications":
        notifs = await fetch_notifications(token=token)
        context_text = f"Unread Notifications: {json.dumps(notifs or {'note': 'No notifications returned from .NET API.'})}"
        actions.append({"type": "deeplink", "label": "View All Notifications", "route": "/notifications"})

    elif active_intent == "pending_connections":
        reqs = await fetch_pending_connections(token=token, user_id=user_id)
        context_text = f"Pending Connection Requests: {json.dumps(reqs or {'note': 'No pending connection requests returned from .NET API.'})}"
        actions.append({"type": "deeplink", "label": "Manage Connections", "route": "/connections"})

    elif active_intent == "recent_activity":
        act = await fetch_recent_activity(token=token)
        context_text = f"Recent Activity (last 7 days): {json.dumps(act or {'note': 'No recent activity returned from .NET API.'})}"

    elif active_intent == "analytics_posts":
        prompt_key = "analytics_explain"
        posts_data, top_data = await asyncio.gather(
            fetch_post_analytics("30d", token=token),
            fetch_top_post_analytics("30d", token=token),
        )
        context_text = f"Verified 30d Post Analytics: {json.dumps({'posts': posts_data, 'top_post': top_data})}"

    elif active_intent == "analytics_enquiries":
        prompt_key = "analytics_explain"
        enq = await fetch_enquiry_analytics("30d", token=token)
        context_text = f"Verified 30d Business Enquiries Funnel: {json.dumps(enq or {'note': 'No enquiry analytics returned from .NET API.'})}"

    elif active_intent == "general":
        # Keep conversational fallback lightweight: never hit Qdrant or .NET product search or attach random cards.
        prompt_key = "general"
        context_text = "General conversational message. Respond warmly and concisely without listing platform menus."

    elif active_intent == "help_faq":
        docs = await rag.hybrid_search(decision.topic or message, top_k=3, doc_type="help")
        cards = _build_cards(docs, [])
        context_text = _format_docs_for_prompt(docs, [])

    elif active_intent == "compare_concept":
        prompt_key = "compare_concept"
        docs = await rag.hybrid_search(decision.topic, top_k=2, doc_types=["job", "article"])
        cards = _build_cards(docs, [])
        context_text = _format_docs_for_prompt(docs, [])

    elif active_intent == "compare_entity":
        prompt_key = "compare"
        items = decision.compare_items or (decision.topic, "")
        if not items[1]:
            direct_reply = f"Aap **{items[0]}** ko kis doosre product ya business ke saath compare karna chahte hain?"
        else:
            searches = [
                rag.hybrid_search(item, top_k=2, doc_type=decision.doc_type, verified_only=False, min_semantic_score=0.45)
                for item in items if item
            ]
            is_biz_compare = decision.doc_type == "vendor" or any(w in message.lower() for w in ("service", "pricing", "business", "vendor"))
            if is_biz_compare:
                biz_task = sql.compare_businesses(list(items))
                rag_results = await asyncio.gather(*searches)
                biz_compare = await biz_task
            else:
                rag_results = await asyncio.gather(*searches)

            for res_list in rag_results:
                docs = _merge_docs(docs, res_list, limit=6)

            top_score = max((d.score for d in docs), default=0.0)
            if (not docs and not biz_compare) or (top_score < settings.min_rag_score_entity and not biz_compare and decision.doc_type is None):
                active_intent = "compare_concept"
                prompt_key = "compare_concept"

            cards = _build_cards(docs, [], biz_compare)
            context_text = _format_docs_for_prompt(docs, [], biz_compare)
            state.last_compare_items = [i for i in items if i]

    elif active_intent == "recommend":
        user_ctx = await sql.fetch_user_context(user_id) if user_id else None
        if decision.personalized and not user_ctx:
            direct_reply = (
                "Aapke liye accurate recommendations dene ke liye mujhe aapki **skills / interests** aur "
                "**preferred city** batayein (ya apna BONC account sign in karein)."
            )
            actions.append({"type": "deeplink", "label": "Sign In / Edit Profile", "route": "/profile/edit"})
        else:
            query_parts = [decision.topic]
            city_filter = decision.city
            exclude_ids: set[str] | None = None
            if user_ctx:
                if decision.doc_type == "job":
                    query_parts.extend(user_ctx["skills"][:4] + user_ctx["target_roles"][:2])
                    city_filter = city_filter or user_ctx.get("city") or None
                elif decision.doc_type == "community":
                    query_parts.extend(user_ctx["industries"][:3] + user_ctx["skills"][:3])
                    exclude_ids = user_ctx.get("joined_group_ids") or None
                else:
                    query_parts.extend(user_ctx["industries"][:2] + user_ctx["skills"][:2])
                if user_ctx.get("profession"):
                    query_parts.append(user_ctx["profession"])

            search_q = " ".join(p for p in query_parts if p).strip() or "bonc"
            docs = await rag.hybrid_search(
                search_q,
                top_k=5,
                doc_type=decision.doc_type,
                city=city_filter,
                work_mode=decision.work_mode,
                experience_years=decision.experience_years,
                exclude_ids=exclude_ids,
            )
            if decision.doc_type == "job" and not docs:
                sql_jobs = await sql.search_jobs(
                    search_q,
                    city=city_filter,
                    work_mode=decision.work_mode,
                    experience_years=decision.experience_years,
                    limit=5,
                )
                docs = [_sql_dict_to_doc(r) for r in sql_jobs]
            cards = _build_cards(docs, [])
            context_text = _format_docs_for_prompt(docs, [])

    else:
        rag_task = rag.hybrid_search(
            decision.topic,
            top_k=5,
            doc_type=decision.doc_type,
            city=decision.city,
            work_mode=decision.work_mode,
            experience_years=decision.experience_years,
            sort_by=decision.sort_by,
        )
        if decision.doc_type == "job":
            rag_docs, sql_rows = await asyncio.gather(
                rag_task,
                sql.search_jobs(
                    decision.topic,
                    city=decision.city,
                    work_mode=decision.work_mode,
                    experience_years=decision.experience_years,
                    limit=5,
                ),
            )
            docs = _merge_docs([_sql_dict_to_doc(r) for r in sql_rows], rag_docs, limit=5)
            # Zero-result relaxation for city/filter queries
            if not docs and (decision.city or decision.work_mode):
                relaxed_docs = await rag.hybrid_search(decision.topic, top_k=3, doc_type="job")
                docs = relaxed_docs
                if docs:
                    context_text = "0 exact matches for those filters. Relaxed alternatives:\n"
        elif decision.doc_type == "article":
            rag_docs, sql_rows = await asyncio.gather(rag_task, sql.search_articles(decision.topic, sort_by=decision.sort_by, limit=5))
            docs = _merge_docs([_sql_dict_to_doc(r) for r in sql_rows], rag_docs, limit=5)
        elif decision.doc_type == "vendor":
            rag_docs, sql_rows = await asyncio.gather(rag_task, sql.search_businesses(decision.topic, city=decision.city, limit=5))
            docs = _merge_docs([_sql_dict_to_doc(r) for r in sql_rows], rag_docs, limit=5)
        elif decision.doc_type in (None, "product"):
            docs, live_items = await asyncio.gather(rag_task, fetch_live_products(decision.topic, city=decision.city, token=token))
        else:
            docs = await rag_task

        cards = _build_cards(docs, live_items)
        if not cards:
            # Smart zero-result relaxation across all categories (not just jobs)
            relaxed_docs = await rag.hybrid_search(
                f"{state.topic} {decision.topic}".strip() if state.topic and state.topic != decision.topic else decision.topic,
                top_k=3,
                doc_type=decision.doc_type,
                verified_only=False,
            )
            if relaxed_docs:
                docs = relaxed_docs
                cards = _build_cards(docs, [])
                context_text = "0 exact matches for those exact terms/filters. Closest related options on BONC:\n"
        context_text += _format_docs_for_prompt(docs, live_items)
        if not cards:
            location_note = f" in **{decision.city.title()}**" if decision.city else ""
            label_map = {
                "job": "jobs",
                "article": "articles",
                "vendor": "businesses",
                "product": "products",
                "community": "communities",
            }
            kind = label_map.get(decision.doc_type or "", "listings")
            direct_reply = (
                f"No exact {kind} matching **{decision.topic}** were found{location_note} on BONC Network right now. "
                "Would you like to try broader keywords, search another category, or submit a Quick Quote?"
            )
            actions.append({"type": "deeplink", "label": "Open Quick Quote", "route": "/quick-quote"})
        elif docs and docs[0].doc_type in {"vendor", "product"}:
            # Note: Direct BONC.me chat requires an accepted Connection first; keep build_boncme_deeplink as backup until .NET connection check is wired.
            actions.append({"type": "deeplink", "label": "Open Quick Quote", "route": "/quick-quote"})

    # Save structured SessionState for multi-turn follow-ups (Feature #14)
    if decision.doc_type and state.doc_type and decision.doc_type != state.doc_type:
        state.filters = {"city": decision.city, "work_mode": None, "experience_years": None, "sort_by": decision.sort_by}
    else:
        state.filters = {
            "city": decision.city or state.filters.get("city"),
            "work_mode": decision.work_mode or state.filters.get("work_mode"),
            "experience_years": decision.experience_years if decision.experience_years is not None else state.filters.get("experience_years"),
            "sort_by": decision.sort_by,
        }
    state.active_intent = active_intent
    state.doc_type = decision.doc_type or state.doc_type
    state.topic = decision.topic or state.topic
    state.last_result_ids = [c["id"] for c in cards if c.get("id")]
    state.last_result_titles = [c["title"] for c in cards if c.get("title")]
    if cards and (active_intent != "followup_qa" or not state.last_result_docs):
        state.last_result_docs = _serialize_docs_for_state(docs, cards)
    await save_session_state(state)

    yield _sse("meta", _meta(active_intent, doc_type=decision.doc_type, cards=cards, actions=actions, confirmation=confirmation))

    if direct_reply is not None:
        yield _sse("token", {"text": direct_reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1), "model_tier": "deterministic"})
        return

    # Stream LLM Response (with error event + graceful card fallback)
    prompts = load_prompts()
    base_prompt = prompts.get(prompt_key, prompts["rag_answer"])
    cards_grounding = f"Exact count of cards shown below = {len(cards)}. Never claim a different count." if cards else ""
    depth_hint = (
        "Response Mode: BRIEF — Reply in 2-3 crisp sentences max. Do NOT list or repeat card Category/City/Price/Verified fields because cards are already rendered below."
        if decision.response_depth == "brief"
        else "Response Mode: DETAILED — Provide full structured details as requested."
    )
    if active_intent == "general":
        max_tok = 120
        system_prompt = base_prompt
    else:
        max_tok = 150 if decision.response_depth == "brief" else 480
        system_prompt = f"{base_prompt}\n\n{depth_hint}\n{cards_grounding}\nBONC Context:\n{context_text or 'No matching records found.'}"
    history = await cache.get_history(session_id)
    messages = [*history[-6:], {"role": "user", "content": message}]

    collected: list[str] = []
    try:
        async for tok in get_llm_factory().stream(
            system_prompt=system_prompt,
            messages=messages,
            tier=decision.tier,
            max_tokens=max_tok,
            image_b64=attached_image_b64,
            image_mime=attached_image_mime,
        ):
            collected.append(tok)
            yield _sse("token", {"text": tok})
    except Exception:
        yield _sse(
            "error",
            {
                "code": "LLM_UNAVAILABLE",
                "message": "Live AI response timed out or LLM server is offline. Showing verified matches above.",
                "retryable": True,
            },
        )
        fallback = (
            f"Found {len(cards)} matching BONC results (see cards below). "
            "The live AI response server is currently busy or offline."
            if cards
            else "The AI inference server is currently unreachable. Please try again in a moment."
        )
        collected.append(fallback)
        yield _sse("token", {"text": fallback})

    final_reply = check_output_guardrails("".join(collected))
    if final_reply and not log_redacted:
        await cache.append_history(session_id, message, final_reply)
        if token is None and not decision.personalized and not decision.auth_required and active_intent in {"search", "compare_concept", "help_faq"}:
            await cache.set_json(
                cache_key,
                {
                    "intent": active_intent,
                    "doc_type": decision.doc_type,
                    "reply": final_reply,
                    "cards": cards,
                    "actions": actions,
                },
                ttl_sec=settings.cache_ttl_anon_faq_sec,
            )

    total_ms = round((time.perf_counter() - started) * 1000, 1)
    audit_log.info(
        json.dumps(
            {
                "request_id": request_id,
                "intent": active_intent,
                "doc_type": decision.doc_type,
                "model_tier": decision.tier,
                "rag_hits": len(cards),
                "latency_ms": total_ms,
                "log_redacted": log_redacted,
                "query_preview": redact_pii(message[:80]) if not log_redacted else "[REDACTED]",
            },
            ensure_ascii=False,
        )
    )
    yield _sse("done", {"latency_ms": total_ms, "model_tier": decision.tier})


async def execute_confirmed_action(
    action_type: str,
    payload: dict[str, Any],
    token: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Executes allowlisted write actions ONLY after explicit user confirmation + idempotency lock."""
    if action_type not in ALLOWED_ACTIONS:
        return {"ok": False, "error": f"Unsupported or blocked action_type: {action_type}"}

    user_id = decode_user_id_from_token(token)
    if get_settings().require_auth and action_type != "create_support_ticket" and not user_id:
        return {"ok": False, "status": 401, "error": "Authentication required to confirm this action."}

    cache = get_cache()
    idem = idempotency_key or str(uuid.uuid4())
    lock_key = f"{user_id or 'anon'}:{action_type}:{idem}"
    acquired, existing = await cache.acquire_idempotency(lock_key, ttl_sec=get_settings().idempotency_ttl_sec)
    if not acquired:
        return {**(existing or {}), "deduplicated": True}

    handlers = {
        "create_rfq": submit_rfq,
        "update_profile": update_business_profile,
        "publish_post": publish_post,
        "create_product": create_product,
        "create_group": create_community,
        "forward_post": forward_boncme_post,
        "create_support_ticket": create_support_ticket,
    }
    res = await handlers[action_type](payload, token=token, idempotency_key=idem)
    if res.get("ok") and action_type == "update_profile" and user_id:
        get_sql_reader().invalidate_user_context(user_id)

    await cache.set_idempotency_result(lock_key, res, ttl_sec=get_settings().idempotency_ttl_sec)
    audit_log.info(
        json.dumps(
            {
                "event": "hitl_confirm",
                "action_type": action_type,
                "idempotency_key": idem,
                "ok": bool(res.get("ok")),
                "status": res.get("status"),
            }
        )
    )
    return res
