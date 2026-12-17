from __future__ import annotations

import hashlib
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from app.core.cache import get_cache
from app.core.guardrails import check_input_guardrails
from app.core.llm_factory import get_llm_factory, load_prompts
from app.engine.router import route_query
from app.rag.qdrant_store import RetrievedDoc, get_rag_store
from app.tools.bonc_tools import (
    build_boncme_deeplink,
    fetch_live_products,
    fetch_user_credits,
    submit_rfq,
    update_business_profile,
)


def _format_docs_for_prompt(docs: list[RetrievedDoc], live_items: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for d in docs[:4]:
        lines.append(
            f"- [{d.doc_type}] {d.title} | Category: {d.category} | City: {d.city} "
            f"| Verified: {d.is_verified} | Rating: {d.rating} | Info: {d.content[:140]}"
        )
    for item in live_items[:3]:
        lines.append(
            f"- [live_product] {item.get('title', 'Product')} | Vendor: {item.get('vendor_name', '')} "
            f"| City: {item.get('city', '')} | Price: {item.get('price', 'On Request')}"
        )
    return "\n".join(lines)


def _build_cards(docs: list[RetrievedDoc], live_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for d in docs[:4]:
        seen_titles.add(d.title.lower())
        cards.append(
            {
                "type": d.doc_type,
                "id": d.id,
                "title": d.title,
                "subtitle": f"{d.category} • {d.city}".strip(" •"),
                "route": d.route or f"/{d.doc_type}/{d.id}",
                "score": d.score,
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
                "route": f"/product/{item.get('id', '')}",
            }
        )
    return cards[:5]


async def run_chat_stream(
    message: str,
    session_id: str,
    token: str | None = None,
) -> AsyncIterator[str]:
    """End-to-end async SSE pipeline: Guardrails -> Cache -> Route -> RAG/Tools -> Stream."""
    started = time.perf_counter()
    cache = get_cache()

    def _sse(event: str, payload: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    # 1) Pre-LLM Guardrails (<1ms)
    guard = check_input_guardrails(message)
    if not guard.allowed:
        yield _sse("meta", {"intent": guard.reason, "cards": [], "actions": [], "cached": False})
        yield _sse("token", {"text": guard.reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
        return

    # 2) Cache check for non-personal queries (<10ms)
    cache_key = "resp:" + hashlib.sha256(message.strip().lower().encode("utf-8")).hexdigest()[:24]
    if token is None:
        cached = await cache.get_json(cache_key)
        if isinstance(cached, dict) and cached.get("reply"):
            yield _sse(
                "meta",
                {
                    "intent": cached.get("intent", "cached"),
                    "cards": cached.get("cards", []),
                    "actions": cached.get("actions", []),
                    "cached": True,
                },
            )
            yield _sse("token", {"text": cached["reply"]})
            yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
            return

    # 3) Route + Retrieve
    decision = await route_query(message)
    cards: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    confirmation: dict[str, Any] | None = None
    context_text = ""

    if decision.intent == "action_rfq":
        confirmation = {
            "action_type": "create_rfq",
            "title": "Confirm RFQ Submission",
            "summary": f"Create B2B Request for Quote for: {decision.topic}",
            "payload": {"requirement": message, "topic": decision.topic, "quantity": "Standard"},
        }
        actions.append({"label": "Open Quick Quote", "route": "/quick-quote"})
        reply = (
            f"Maine aapke liye **{decision.topic}** ka RFQ draft ready kar diya hai. "
            "Neeche **Confirm** par click karein tabhi request .NET backend par submit hogi."
        )
        yield _sse("meta", {"intent": decision.intent, "cards": [], "actions": actions, "confirmation": confirmation})
        yield _sse("token", {"text": reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
        return

    if decision.intent == "action_profile":
        confirmation = {
            "action_type": "update_profile",
            "title": "Confirm Business Profile Update",
            "summary": "Update your BONC Business Profile bio/positioning",
            "payload": {"bio_note": message},
        }
        actions.append({"label": "Edit Profile", "route": "/profile/edit"})
        reply = "Profile update ready hai. Confirm karne par aapki BONC Business Profile update ho jayegi."
        yield _sse("meta", {"intent": decision.intent, "cards": [], "actions": actions, "confirmation": confirmation})
        yield _sse("token", {"text": reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
        return

    if decision.intent == "credits_campaign":
        credits_info = await fetch_user_credits(token=token)
        context_text = f"User Credit Balance: {credits_info}"
        actions.append({"label": "Open Campaigns", "route": "/campaigns"})
        actions.append({"label": "Add Credits", "route": "/credits"})
    else:
        rag = get_rag_store()
        docs = await rag.hybrid_search(decision.topic, top_k=5, verified_only=(decision.intent == "compare"))
        live_items = await fetch_live_products(decision.topic, token=token)
        cards = _build_cards(docs, live_items)
        context_text = _format_docs_for_prompt(docs, live_items)
        if docs and docs[0].doc_type in {"vendor", "product"}:
            actions.append(
                build_boncme_deeplink(
                    vendor_id=docs[0].id,
                    vendor_name=docs[0].title,
                    draft_intro=f"Hi {docs[0].title}, I found your profile on BONC Network and would like to discuss {decision.topic}.",
                )
            )

    yield _sse("meta", {"intent": decision.intent, "cards": cards, "actions": actions, "cached": False})

    # 4) Stream LLM Response (with graceful fallback if LLM is offline)
    prompts = load_prompts()
    base_prompt = prompts["compare"] if decision.intent == "compare" else prompts["rag_answer"]
    system_prompt = f"{base_prompt}\n\nBONC Context:\n{context_text or 'No matching records found.'}"
    history = await cache.get_history(session_id)
    messages = [*history[-6:], {"role": "user", "content": message}]

    collected: list[str] = []
    try:
        async for tok in get_llm_factory().stream(
            system_prompt=system_prompt,
            messages=messages,
            tier=decision.tier,
        ):
            collected.append(tok)
            yield _sse("token", {"text": tok})
    except Exception:
        fallback = (
            f"BONC search se {len(cards)} matching results mile hain (cards neeche dekhein). "
            "LLM inference server abhi offline hai."
            if cards
            else "LLM inference server abhi reachable nahi hai. Kripya Ollama / vLLM server check karein."
        )
        collected.append(fallback)
        yield _sse("token", {"text": fallback})

    final_reply = "".join(collected).strip()
    if final_reply:
        await cache.append_history(session_id, message, final_reply)
        if token is None and decision.intent in {"search", "compare", "recommend", "general"}:
            await cache.set_json(
                cache_key,
                {"intent": decision.intent, "reply": final_reply, "cards": cards, "actions": actions},
                ttl_sec=180,
            )

    yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})


async def execute_confirmed_action(
    action_type: str,
    payload: dict[str, Any],
    token: str | None = None,
) -> dict[str, Any]:
    """Executes write actions ONLY after explicit user confirmation."""
    if action_type == "create_rfq":
        return await submit_rfq(payload, token=token)
    if action_type == "update_profile":
        return await update_business_profile(payload, token=token)
    return {"ok": False, "error": f"Unsupported action_type: {action_type}"}
