from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from app.core.llm_factory import get_llm_factory, load_prompts

_STOP_WORDS = {
    "a", "an", "the", "is", "are", "for", "on", "in", "to", "of", "and",
    "me", "my", "please", "show", "find", "search", "best", "top", "koi",
    "btao", "dikhao", "karo", "ke", "ka", "ki", "hai", "related", "that",
    "provide", "with", "about", "latest", "recent", "newest", "relevant",
    "suggest", "recommend", "based", "interests", "profile", "explain",
    "difference", "between", "compare", "services", "pricing", "two",
}

_CONCEPT_HINTS = {
    "flutter", "react native", "react", "angular", "vue", "python", "java",
    "kotlin", "swift", "b2b", "b2c", "saas", "paas", "iaas", "seo", "sem",
    "crm", "erp", "aws", "azure", "gcp", "docker", "kubernetes", "sql",
    "nosql", "rest", "graphql", "android", "ios", "native", "hybrid",
}

_CITY_PATTERN = re.compile(
    r"\bin\s+([a-z][a-z\s]{1,24}?)(?=\s+(?:for|with|and|or|under|above|below|latest|recent)\b|[?.!,]|$)",
    re.IGNORECASE,
)

_COMPARE_BETWEEN_RE = re.compile(
    r"(?:difference\s+between|compare)\s+(.+?)\s+(?:and|vs\.?|versus)\s+(.+?)(?:[?.!]|$)",
    re.IGNORECASE,
)
_COMPARE_VS_RE = re.compile(
    r"(.+?)\s+(?:vs\.?|versus)\s+(.+?)(?:[?.!]|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RouteDecision:
    intent: str
    topic: str
    tier: str
    doc_type: str | None = None
    city: str | None = None
    sort_by: Literal["relevance", "latest"] = "relevance"
    personalized: bool = False
    compare_items: tuple[str, str] | None = None


def _extract_city(message: str) -> str | None:
    m = _CITY_PATTERN.search(message)
    if not m:
        return None
    candidate = m.group(1).strip().lower()
    if candidate in {"india", "pan india", "english", "hindi", "hinglish", "general", "tech"}:
        return None
    if any(w in candidate for w in ("business", "company", "market", "industry", "area", "field")):
        return None
    return candidate


def _extract_doc_type(lower: str) -> str | None:
    if any(k in lower for k in ("job", "jobs", "opening", "openings", "vacancy", "hiring", "career", "developer role")):
        return "job"
    if any(k in lower for k in ("article", "articles", "blog", "blogs", "boncit", "news", "read")):
        return "article"
    if any(k in lower for k in ("community", "communities", "group", "groups", "forum")):
        return "community"
    if any(k in lower for k in ("business", "businesses", "vendor", "vendors", "supplier", "suppliers", "company", "companies", "agency", "agencies", "provider")):
        return "vendor"
    if any(k in lower for k in ("product", "products", "item", "items", "machinery", "equipment", "packaging")):
        return "product"
    return None


def _extract_compare_items(message: str) -> tuple[str, str] | None:
    m = _COMPARE_BETWEEN_RE.search(message) or _COMPARE_VS_RE.search(message)
    if not m:
        return None
    a = m.group(1).strip(" .,:;\"'")
    b = m.group(2).strip(" .,:;\"'")
    a = re.sub(r"^(?:the\s+)?(?:services\s+and\s+pricing\s+of|pricing\s+of)\s+", "", a, flags=re.IGNORECASE).strip()
    if a and b:
        return (a, b)
    return None


def _clean_topic(text: str, city: str | None = None) -> str:
    cleaned_text = text.lower()
    if city:
        cleaned_text = re.sub(rf"\bin\s+{re.escape(city)}\b", " ", cleaned_text)
    words = re.findall(r"[a-z0-9]+", cleaned_text)
    filtered = [w for w in words if len(w) >= 2 and w not in _STOP_WORDS]
    return " ".join(filtered[:6]) or text.strip()[:80]


async def route_query(message: str) -> RouteDecision:
    """2-stage router: <1ms deterministic slot extraction, Tier-1 LLM only when ambiguous."""
    lower = message.lower().strip()
    city = _extract_city(message)
    doc_type = _extract_doc_type(lower)
    sort_by: Literal["relevance", "latest"] = (
        "latest" if any(k in lower for k in ("latest", "recent", "newest")) else "relevance"
    )
    personalized = any(k in lower for k in ("for me", "my interests", "my profile", "based on my", "mere liye"))
    topic = _clean_topic(message, city=city)

    if any(k in lower for k in ("compare", "vs", "versus", "difference between")):
        items = _extract_compare_items(message)
        is_concept = False
        if items:
            joined = f"{items[0]} {items[1]}".lower()
            is_concept = any(c in joined for c in _CONCEPT_HINTS)
        elif "difference between" in lower:
            is_concept = True
        intent = "compare_concept" if is_concept else "compare_entity"
        return RouteDecision(
            intent=intent,
            topic=topic,
            tier="tier2",
            doc_type=doc_type,
            city=city,
            sort_by=sort_by,
            personalized=personalized,
            compare_items=items,
        )

    if any(k in lower for k in ("rfq", "request quote", "quick quote", "send enquiry", "enquiry bhej")):
        return RouteDecision(intent="action_rfq", topic=topic, tier="tier1")
    if any(k in lower for k in ("update profile", "edit profile", "seo bio")):
        return RouteDecision(intent="action_profile", topic=topic, tier="tier1")
    if any(k in lower for k in ("credit", "credits", "campaign", "promote", "branding")):
        return RouteDecision(intent="credits_campaign", topic=topic, tier="tier1")

    if any(k in lower for k in ("recommend", "suggest", "which one")) or personalized:
        return RouteDecision(
            intent="recommend",
            topic=topic,
            tier="tier1",
            doc_type=doc_type,
            city=city,
            sort_by=sort_by,
            personalized=personalized,
        )

    if doc_type is not None or any(
        k in lower
        for k in ("search", "find", "show me", "cold chain", "packaging", "logistics", "services", "digital marketing")
    ):
        return RouteDecision(
            intent="search",
            topic=topic,
            tier="tier1",
            doc_type=doc_type,
            city=city,
            sort_by=sort_by,
            personalized=personalized,
        )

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
            if intent == "compare":
                intent = "compare_entity"
            llm_topic = str(parsed.get("topic") or topic)
            tier = "tier2" if intent.startswith("compare") else "tier1"
            return RouteDecision(
                intent=intent,
                topic=llm_topic,
                tier=tier,
                doc_type=doc_type,
                city=city,
                sort_by=sort_by,
                personalized=personalized,
            )
    except Exception:
        pass

    return RouteDecision(
        intent="general",
        topic=topic,
        tier="tier1",
        doc_type=doc_type,
        city=city,
        sort_by=sort_by,
        personalized=personalized,
    )
