from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.core.llm_factory import get_llm_factory, load_prompts

_STOP_WORDS = {
    "a", "an", "the", "is", "are", "for", "on", "in", "to", "of", "and",
    "me", "my", "please", "show", "find", "search", "best", "top", "koi",
    "btao", "dikhao", "karo", "ke", "ka", "ki", "hai", "related",
}


@dataclass(frozen=True)
class RouteDecision:
    intent: str
    topic: str
    tier: str


def _clean_topic(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    filtered = [w for w in words if len(w) >= 2 and w not in _STOP_WORDS]
    return " ".join(filtered[:6]) or text.strip()[:80]


async def route_query(message: str) -> RouteDecision:
    """2-stage router: <1ms deterministic fast-path, Tier-1 LLM only when ambiguous."""
    lower = message.lower().strip()
    topic = _clean_topic(message)

    if any(k in lower for k in ["compare", "vs", "versus", "difference between"]):
        return RouteDecision(intent="compare", topic=topic, tier="tier2")
    if any(k in lower for k in ["rfq", "request quote", "quick quote", "send enquiry", "enquiry bhej"]):
        return RouteDecision(intent="action_rfq", topic=topic, tier="tier1")
    if any(k in lower for k in ["update profile", "edit profile", "seo bio"]):
        return RouteDecision(intent="action_profile", topic=topic, tier="tier1")
    if any(k in lower for k in ["credit", "credits", "campaign", "promote", "branding"]):
        return RouteDecision(intent="credits_campaign", topic=topic, tier="tier1")
    if any(k in lower for k in ["article", "blog", "post", "boncit", "supplier", "vendor", "product", "cold chain", "packaging", "logistics"]):
        return RouteDecision(intent="search", topic=topic, tier="tier1")
    if any(k in lower for k in ["recommend", "suggest", "which one"]):
        return RouteDecision(intent="recommend", topic=topic, tier="tier1")

    # Fallback to Tier-1 LLM classification only for ambiguous queries
    prompts = load_prompts()
    try:
        raw = await get_llm_factory().complete(
            system_prompt=prompts["router"],
            messages=[{"role": "user", "content": message}],
            tier="tier1",
            max_tokens=60,
        )
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            parsed = json.loads(raw[start : end + 1])
            intent = str(parsed.get("intent", "general"))
            llm_topic = str(parsed.get("topic") or topic)
            tier = "tier2" if intent == "compare" else "tier1"
            return RouteDecision(intent=intent, topic=llm_topic, tier=tier)
    except Exception:
        pass

    return RouteDecision(intent="general", topic=topic, tier="tier1")
