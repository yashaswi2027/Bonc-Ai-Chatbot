from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from app.core.cache import get_cache
from app.core.guardrails import check_input_guardrails
from app.core.llm_factory import get_llm_factory, load_prompts
from app.db.sql_reader import decode_user_id_from_token, get_sql_reader
from app.engine.router import route_query
from app.rag.qdrant_store import RetrievedDoc, get_rag_store
from app.tools.bonc_tools import (
    build_boncme_deeplink,
    fetch_live_products,
    fetch_user_credits,
    submit_rfq,
    update_business_profile,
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
        is_featured=bool(row.get("is_featured", False)),
        created_at_ts=int(row.get("created_at_ts") or 0),
    )


def _merge_docs(primary: list[RetrievedDoc], secondary: list[RetrievedDoc], limit: int = 5) -> list[RetrievedDoc]:
    merged: list[RetrievedDoc] = []
    seen: set[str] = set()
    for d in [*primary, *secondary]:
        key = f"{d.doc_type}:{d.id or d.title.lower()}"
        if key in seen:
            continue
        seen.add(key)
        merged.append(d)
        if len(merged) >= limit:
            break
    return merged


def _format_docs_for_prompt(
    docs: list[RetrievedDoc],
    live_items: list[dict[str, Any]],
    biz_compare: list[dict[str, Any]] | None = None,
) -> str:
    lines: list[str] = []
    for d in docs[:5]:
        verified_label = "Yes" if d.is_verified else "No"
        price_part = f" | Price/Salary: {d.price}" if d.price else ""
        vendor_part = f" | By: {d.vendor_name}" if d.vendor_name else ""
        lines.append(
            f"- [{d.doc_type}] {d.title}{vendor_part} | Category: {d.category or 'General'} "
            f"| City: {d.city or 'Pan India'}{price_part} | Verified: {verified_label} "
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
    prefix = "business" if doc_type == "vendor" else doc_type
    return f"/{prefix}/{doc_id}"


def _build_cards(
    docs: list[RetrievedDoc],
    live_items: list[dict[str, Any]],
    biz_compare: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for d in docs[:5]:
        seen_titles.add(d.title.lower())
        parts = [p for p in (d.vendor_name or d.category, d.city, d.price) if p]
        cards.append(
            {
                "type": d.doc_type,
                "id": d.id,
                "title": d.title,
                "subtitle": " • ".join(parts),
                "route": d.route or _default_route(d.doc_type, d.id),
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
                "route": b.get("route") or f"/business/{b.get('id', '')}",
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
    """End-to-end async SSE pipeline: Guardrails -> Cache -> Route -> RAG/SQL/Tools -> Stream."""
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

    # 2) Route
    decision = await route_query(message)
    active_intent = decision.intent

    # 3) Cache check only for anonymous, non-personalized queries
    cache_key = "resp:" + hashlib.sha256(message.strip().lower().encode("utf-8")).hexdigest()[:24]
    if token is None and not decision.personalized:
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

    cards: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    confirmation: dict[str, Any] | None = None
    context_text = ""

    if active_intent == "action_rfq":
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
        yield _sse("meta", {"intent": active_intent, "cards": [], "actions": actions, "confirmation": confirmation})
        yield _sse("token", {"text": reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
        return

    if active_intent == "action_profile":
        confirmation = {
            "action_type": "update_profile",
            "title": "Confirm Business Profile Update",
            "summary": "Update your BONC Business Profile bio/positioning",
            "payload": {"bio_note": message},
        }
        actions.append({"label": "Edit Profile", "route": "/profile/edit"})
        reply = "Profile update ready hai. Confirm karne par aapki BONC Business Profile update ho jayegi."
        yield _sse("meta", {"intent": active_intent, "cards": [], "actions": actions, "confirmation": confirmation})
        yield _sse("token", {"text": reply})
        yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
        return

    rag = get_rag_store()
    sql = get_sql_reader()
    docs: list[RetrievedDoc] = []
    live_items: list[dict[str, Any]] = []
    biz_compare: list[dict[str, Any]] = []

    if active_intent == "credits_campaign":
        credits_info = await fetch_user_credits(token=token)
        context_text = f"User Credit Balance: {credits_info}"
        actions.append({"label": "Open Campaigns", "route": "/campaigns"})
        actions.append({"label": "Add Credits", "route": "/credits"})

    elif active_intent == "compare_concept":
        docs = await rag.hybrid_search(decision.topic, top_k=2, doc_types=["job", "article"])
        cards = _build_cards(docs, [])
        context_text = _format_docs_for_prompt(docs, [])

    elif active_intent == "compare_entity":
        items = decision.compare_items or (decision.topic, "")
        searches = [rag.hybrid_search(item, top_k=2, doc_type=decision.doc_type, verified_only=False) for item in items if item]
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
        if not docs and not biz_compare:
            active_intent = "compare_concept"
        elif top_score < 0.45 and not biz_compare and decision.doc_type is None:
            active_intent = "compare_concept"

        cards = _build_cards(docs, [], biz_compare)
        context_text = _format_docs_for_prompt(docs, [], biz_compare)

    elif active_intent == "recommend":
        user_id = decode_user_id_from_token(token)
        user_ctx = await sql.fetch_user_context(user_id) if user_id else None

        if decision.personalized and not user_ctx:
            reply = (
                "Aapke liye accurate recommendations dene ke liye mujhe aapki **skills / interests** aur "
                "**preferred city** batayein (ya apna BONC account sign in karein)."
            )
            yield _sse("meta", {"intent": active_intent, "cards": [], "actions": [{"label": "Edit Profile", "route": "/profile/edit"}], "cached": False})
            yield _sse("token", {"text": reply})
            yield _sse("done", {"latency_ms": round((time.perf_counter() - started) * 1000, 1)})
            return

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
            exclude_ids=exclude_ids,
        )
        if decision.doc_type == "job" and not docs:
            sql_jobs = await sql.search_jobs(search_q, city=city_filter, limit=5)
            docs = [_sql_dict_to_doc(r) for r in sql_jobs]
        cards = _build_cards(docs, [])
        context_text = _format_docs_for_prompt(docs, [])

    else:
        rag_task = rag.hybrid_search(
            decision.topic,
            top_k=5,
            doc_type=decision.doc_type,
            city=decision.city,
            sort_by=decision.sort_by,
        )
        if decision.doc_type == "job":
            rag_docs, sql_rows = await asyncio.gather(rag_task, sql.search_jobs(decision.topic, city=decision.city, limit=5))
            docs = _merge_docs([_sql_dict_to_doc(r) for r in sql_rows], rag_docs, limit=5)
        elif decision.doc_type == "article":
            rag_docs, sql_rows = await asyncio.gather(rag_task, sql.search_articles(decision.topic, sort_by=decision.sort_by, limit=5))
            docs = _merge_docs([_sql_dict_to_doc(r) for r in sql_rows], rag_docs, limit=5)
        elif decision.doc_type == "vendor":
            rag_docs, sql_rows = await asyncio.gather(rag_task, sql.search_businesses(decision.topic, city=decision.city, limit=5))
            docs = _merge_docs([_sql_dict_to_doc(r) for r in sql_rows], rag_docs, limit=5)
        elif decision.doc_type in (None, "product"):
            docs, live_items = await asyncio.gather(rag_task, fetch_live_products(decision.topic, token=token))
        else:
            docs = await rag_task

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

    yield _sse("meta", {"intent": active_intent, "cards": cards, "actions": actions, "cached": False})

    # 4) Stream LLM Response (with graceful fallback if LLM is offline)
    prompts = load_prompts()
    if active_intent == "compare_concept":
        base_prompt = prompts["compare_concept"]
    elif active_intent == "compare_entity":
        base_prompt = prompts["compare"]
    else:
        base_prompt = prompts["rag_answer"]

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
        if token is None and not decision.personalized and active_intent in {"search", "compare_entity", "compare_concept", "recommend", "general"}:
            await cache.set_json(
                cache_key,
                {"intent": active_intent, "reply": final_reply, "cards": cards, "actions": actions},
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
