from __future__ import annotations

from google.protobuf.internal.well_known_types import Any
import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from app.core.llm_factory import get_llm_factory, load_prompts
from app.core.session_state import SessionState, is_follow_up_modifier

_STOP_WORDS = {
    "a", "an", "the", "is", "are", "for", "on", "in", "to", "of", "and", "or",
    "any", "some", "all", "me", "my", "please", "show", "find", "search", "best",
    "top", "koi", "kya", "btao", "dikhao", "karo", "ke", "ka", "ki", "hai", "hain",
    "par", "se", "mein", "related", "that", "provide", "with", "about", "topic",
    "latest", "recent", "newest", "relevant", "suggest", "recommend", "based",
    "interests", "profile", "explain", "difference", "between", "compare",
    "services", "pricing", "two", "article", "articles", "blog", "blogs",
    "job", "jobs", "business", "businesses", "vendor", "vendors", "community",
    "communities", "product", "products", "available",
}

_CONCEPT_HINTS = {
    "flutter", "react native", "react", "angular", "vue", "python", "java",
    "kotlin", "swift", "b2b", "b2c", "saas", "paas", "iaas", "seo", "sem",
    "crm", "erp", "aws", "azure", "gcp", "docker", "kubernetes", "sql",
    "nosql", "rest", "graphql", "android", "ios", "native", "hybrid",
}

_CITY_PATTERN = re.compile(
    r"\bin\s+([a-z][a-z\s]{1,24}?)(?=\s+(?:for|with|and|or|under|above|below|latest|recent|instead)\b|[?.!,]|$)",
    re.IGNORECASE,
)

_COMPARE_PREFIX_RE = re.compile(
    r"(?:difference\s+between|compare)\s+(?:the\s+)?(?:(?:services\s+and\s+pricing|pricing\s+and\s+services|services|pricing|features|specs)\s+of\s+)?",
    re.IGNORECASE,
)
_COMPARE_BETWEEN_RE = re.compile(
    r"(?:difference\s+between|compare)\s+(?:the\s+)?(?:(?:services\s+and\s+pricing|pricing\s+and\s+services|services|pricing|features|specs)\s+of\s+)?(.+?)\s+(?:and|vs\.?|versus)\s+(.+?)(?:[?.!]|$)",
    re.IGNORECASE,
)
_COMPARE_VS_RE = re.compile(
    r"(.+?)\s+(?:vs\.?|versus)\s+(.+?)(?:[?.!]|$)",
    re.IGNORECASE,
)
_ACTION_PROFILE_RE = re.compile(
    r"\b(?:update|edit|change|improve|rewrite)\s+(?:my\s+)?(?:business\s+)?profile(?:\s+bio)?\b|\bupdate\s+(?:my\s+)?bio\b|\bseo\s+bio\b",
    re.IGNORECASE,
)
_CONTENT_CREATE_RE = re.compile(
    r"\b(?:create|write|draft)\s+a\s+(?:professional\s+)?post\b|\bsuggest\s+(?:a\s+)?title\s+and\s+hashtags\b|\brewrite\s+(?:this|it|in\b)|\brewrite:|\brephrase\b|\bpolish\s+this\b",
    re.IGNORECASE,
)

# Pure conversational / smalltalk patterns (anchored so mixed queries like
# "hello, find Flutter jobs" still route to search instead of greeting).
_GREETING_RE = re.compile(
    r"^(?:h+i+|h+e+l+o+|h+e+y+|hola|sup|yo|namaste|namaskar|pranam|salaam|salam|"
    r"good\s*(?:morning|afternoon|evening|day)|kaise\s*ho|kya\s*haal(?:\s*hai)?)"
    r"(?:\s+(?:there|bonc|assistant|bonc\s*assistant|bot|ai|team|friend|sir|mam|ma'am|ji|bhai|everyone|all))*"
    r"(?:\s*,?\s*(?:how\s+are\s+you|how's\s+it\s+going|kaise\s+ho|kya\s+haal\s+hai))?"
    r"[\s!.,?]*$",
    re.IGNORECASE,
)
_THANKS_RE = re.compile(
    r"^(?:thanks?(?:\s+you)?(?:\s+(?:so\s+much|a\s+lot|very\s+much|bonc|assistant|bot|team|ji|bhai))?|"
    r"thx|ty|shukriya|dhanyawad|dhanyavaad|ok+|okay+|got\s+it|understood|great|awesome|cool|nice|perfect|fine)"
    r"[\s!.,?]*$",
    re.IGNORECASE,
)
_BYE_RE = re.compile(
    r"^(?:bye+|goodbye|good\s*bye|good\s*night|gn|see\s+you(?:\s+soon|\s+later)?|take\s+care|tc|tata|alvida|cya)"
    r"(?:\s+(?:bonc|assistant|bot|friend|ji))?[\s!.,?]*$",
    re.IGNORECASE,
)
_IDENTITY_RE = re.compile(
    r"^(?:who\s+are\s+you|what\s+are\s+you|what(?:'s|\s+is)\s+your\s+name|introduce\s+yourself|"
    r"tum\s+kaun\s+ho|aap\s+kaun\s+ho|tumhara\s+naam\s+kya\s+hai|apna\s+parichay\s+do)"
    r"[\s!.,?]*$",
    re.IGNORECASE,
)

_CITY_ALIASES = {
    "luknow": "lucknow",
    "lko": "lucknow",
    "bengaluru": "bangalore",
    "blr": "bangalore",
    "bombay": "mumbai",
    "madras": "chennai",
    "calcutta": "kolkata",
    "new delhi": "delhi",
    "ncr": "delhi",
}


@dataclass(frozen=True)
class RouteDecision:
    intent: str
    topic: str
    tier: str
    doc_type: str | None = None
    city: str | None = None
    work_mode: str | None = None
    experience_years: int | None = None
    sort_by: Literal["relevance", "latest"] = "relevance"
    personalized: bool = False
    auth_required: bool = False
    compare_items: tuple[str, str] | None = None
    response_depth: Literal["brief", "detailed"] = "brief"


def _extract_city(message: str) -> str | None:
    m = _CITY_PATTERN.search(message)
    if not m:
        return None
    candidate = m.group(1).strip().lower()
    if candidate in {
        "india", "pan india", "english", "hindi", "hinglish", "general", "tech",
        "this platform", "the platform", "bonc", "bonc network", "the app",
        "professional english", "last 30 days", "the last 30 days",
    }:
        return None
    if any(w in candidate for w in ("business", "company", "market", "industry", "area", "field", "platform", "days")):
        return None
    return _CITY_ALIASES.get(candidate, candidate)


def _extract_doc_type(lower: str) -> str | None:
    if any(k in lower for k in ("job", "jobs", "opening", "openings", "vacancy", "hiring", "career", "developer role")):
        return "job"
    if any(k in lower for k in ("article", "articles", "blog", "blogs", "boncit", "news", "read")):
        return "article"
    if any(k in lower for k in ("community", "communities", "group", "groups", "forum")):
        return "community"
    if any(k in lower for k in ("business", "businesses", "vendor", "vendors", "supplier", "suppliers", "company", "companies", "agency", "agencies", "provider")):
        return "vendor"
    if any(k in lower for k in ("product", "products", "item", "items", "machinery", "equipment", "packaging", "laptop")):
        return "product"
    return None


def _extract_compare_items(message: str) -> tuple[str, str] | None:
    m = _COMPARE_BETWEEN_RE.search(message) or _COMPARE_VS_RE.search(message)
    if not m:
        return None
    a = _COMPARE_PREFIX_RE.sub("", m.group(1)).strip(" .,:;\"'")
    b = m.group(2).strip(" .,:;\"'")
    a = re.sub(r"^(?:the\s+)?(?:(?:services\s+and\s+pricing|pricing\s+and\s+services|services|pricing)\s+of\s+)?", "", a, flags=re.IGNORECASE).strip()
    if a and b:
        return (a, b)
    return None


def _fuzzy_overlap(msg_words: set[str], title_words: set[str]) -> int:
    count = 0
    for tw in title_words:
        if tw in msg_words or any(SequenceMatcher(None, mw, tw).ratio() >= 0.78 for mw in msg_words):
            count += 1
    return count


def _matches_previous_item(message: str, state: SessionState | None) -> bool:
    """Return True if the user is asking specifically about one of the previously shown cards (typo-tolerant)."""
    if not state or not state.last_result_docs:
        return False
    msg_words = set(re.findall(r"[a-z0-9]+", message.lower())) - _STOP_WORDS
    if len(msg_words) < 2:
        return False
    for doc in state.last_result_docs:
        title_words = set(re.findall(r"[a-z0-9]+", str(doc.get("title", "")).lower())) - _STOP_WORDS
        if not title_words:
            continue
        overlap = _fuzzy_overlap(msg_words, title_words)
        if overlap >= 3 or (len(title_words) <= 4 and overlap >= 2):
            return True
    return False


def _infer_response_depth(message: str, intent: str, mods: dict[str, Any]) -> Literal["brief", "detailed"]:
    """Judge whether the user expects a crisp brief answer or a detailed explanation from the query itself."""
    if mods.get("detailed") or intent in {
        "compare_entity", "compare_concept", "career_roadmap",
        "resume_help", "analytics_posts", "analytics_enquiries", "content_create",
    }:
        return "detailed"
    lower = message.lower()
    words = lower.split()
    if any(k in lower for k in ("why ", "how ", "what are the steps", "difference", "pros and cons", "benefits of", "ingredients", "process of", "kaise")):
        return "detailed"
    if len(words) >= 12 and ("?" in message or " and " in lower):
        return "detailed"
    return "brief"


def _clean_topic(text: str, city: str | None = None) -> str:
    cleaned_text = text.lower()
    if city:
        cleaned_text = re.sub(rf"\bin\s+{re.escape(city)}\b", " ", cleaned_text)
    words = re.findall(r"[a-z0-9]+", cleaned_text)
    filtered = [w for w in words if len(w) >= 2 and w not in _STOP_WORDS]
    return " ".join(filtered[:6]) or text.strip()[:80]


async def route_query(message: str, state: SessionState | None = None) -> RouteDecision:
    """2-stage router across all 15 BONC AI features + SessionState follow-up merging."""
    lower = message.lower().strip()
    mods = is_follow_up_modifier(message)

    if state and mods.get("reset"):
        state.filters = {"city": None, "work_mode": None, "experience_years": None, "sort_by": "relevance"}
        state.doc_type = None
        state.topic = ""
        state.last_result_ids = []
        state.last_result_titles = []
        state.last_result_docs = []
        state.last_compare_items = []
        state.pending_draft = None
        return RouteDecision(intent="general", topic="reset", tier="tier1")

    # Fast deterministic path for pure greetings, thanks, farewells, and identity (0ms, no LLM/RAG)
    if _GREETING_RE.match(lower):
        return RouteDecision(intent="greeting", topic="greeting", tier="tier1", response_depth="brief")
    if _THANKS_RE.match(lower):
        return RouteDecision(intent="smalltalk_thanks", topic="thanks", tier="tier1", response_depth="brief")
    if _BYE_RE.match(lower):
        return RouteDecision(intent="smalltalk_bye", topic="bye", tier="tier1", response_depth="brief")
    if _IDENTITY_RE.match(lower):
        return RouteDecision(intent="bot_identity", topic="identity", tier="tier1", response_depth="brief")
    if mods.get("done_chatting"):
        return RouteDecision(intent="conversation_done", topic="done", tier="tier1", doc_type=state.doc_type if state else None, response_depth="brief")

    if state and mods.get("ordinal") == "first_two" and len(state.last_result_ids) >= 2 and "compare" in lower:
        a = state.last_result_titles[0] if state.last_result_titles else state.last_result_ids[0]
        b = state.last_result_titles[1] if len(state.last_result_titles) > 1 else state.last_result_ids[1]
        return RouteDecision(
            intent="compare_entity",
            topic=f"{a} {b}",
            tier="tier2",
            doc_type=state.doc_type,
            compare_items=(a, b),
        )

    if state and (mods.get("attribute_followup") or mods.get("detailed") or _matches_previous_item(message, state)) and (
        state.last_result_docs
        or state.active_intent in {"help_faq", "compare_entity", "compare_concept", "media_qa"}
    ) and "compare" not in lower:
        return RouteDecision(
            intent="followup_qa",
            topic=state.topic or _clean_topic(message),
            tier="tier2" if mods.get("detailed") else "tier1",
            doc_type=state.doc_type,
            city=state.filters.get("city"),
            work_mode=state.filters.get("work_mode"),
            experience_years=state.filters.get("experience_years"),
            sort_by=state.filters.get("sort_by", "relevance"),
            response_depth=_infer_response_depth(message, "followup_qa", mods),
        )

    if state and state.topic and (
        mods.get("work_mode")
        or mods.get("experience_years") is not None
        or mods.get("city")
        or any(k in lower for k in ("more options", "show more", "aur dikhao", "aur options"))
    ) and not _extract_doc_type(lower):
        # Pure follow-up refinement on previous search
        merged_city = mods.get("city") or state.filters.get("city")
        merged_work = mods.get("work_mode") or state.filters.get("work_mode")
        merged_exp = mods.get("experience_years") if mods.get("experience_years") is not None else state.filters.get("experience_years")
        return RouteDecision(
            intent=state.active_intent if state.active_intent in {"search", "recommend"} else "search",
            topic=state.topic,
            tier="tier1",
            doc_type=state.doc_type,
            city=merged_city,
            work_mode=merged_work,
            experience_years=merged_exp,
            sort_by=state.filters.get("sort_by", "relevance"),
        )

    city = _extract_city(message)
    doc_type = _extract_doc_type(lower)
    work_mode = "remote" if re.search(r"\b(remote|wfh)\b", lower) else ("onsite" if "onsite" in lower else None)
    exp_m = re.search(r"(\d+)\s*\+?\s*(?:yrs?|years?)\s*(?:of\s*)?(?:exp|experience)?", lower)
    experience_years = int(exp_m.group(1)) if exp_m else None
    sort_by: Literal["relevance", "latest"] = (
        "latest" if any(k in lower for k in ("latest", "recent", "newest")) else "relevance"
    )
    personalized = any(k in lower for k in ("for me", "my interests", "my profile", "based on my", "mere liye", "based on my experience"))
    topic = _clean_topic(message, city=city)

    # Feature #15: Write / HITL actions
    if any(k in lower for k in ("rfq", "request quote", "quick quote", "send enquiry", "enquiry bhej")):
        return RouteDecision(intent="action_rfq", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("publish a new post", "publish post", "create and publish a post")):
        return RouteDecision(intent="action_publish_post", topic=topic, tier="tier2", auth_required=True)
    if any(k in lower for k in ("create and publish a new product", "create product listing", "add a new product")):
        return RouteDecision(intent="action_create_product", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("create a new community", "create community group", "create a group")):
        return RouteDecision(intent="action_create_group", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("report an account", "report an issue", "raise a support ticket", "support ticket", "locked out", "hacked")):
        return RouteDecision(intent="action_support_ticket", topic=topic, tier="tier1", auth_required=False)

    # Feature #5: Profile & Account
    if any(k in lower for k in ("missing from my profile", "profile completeness", "which details are missing")):
        return RouteDecision(intent="profile_completeness", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("generate a professional bio", "generate bio", "write bio for my profile")):
        return RouteDecision(intent="profile_bio", topic=topic, tier="tier2", auth_required=True)
    if _ACTION_PROFILE_RE.search(message):
        return RouteDecision(intent="action_profile", topic=topic, tier="tier1", auth_required=True)

    # Feature #4: Content Creation
    if _CONTENT_CREATE_RE.search(message):
        return RouteDecision(intent="content_create", topic=topic, tier="tier2")

    # Feature #6: Career Roadmap & Resume
    if any(k in lower for k in ("career roadmap", "roadmap to transition", "transition from")):
        return RouteDecision(intent="career_roadmap", topic=topic, tier="tier2")
    if any(k in lower for k in ("improve my resume", "review my resume", "ats critique", "resume feedback")):
        return RouteDecision(intent="resume_help", topic=topic, tier="tier2")

    # Feature #7: ICP Potential Customers
    if any(k in lower for k in ("potential customers", "suggest customers", "find buyers for my business")):
        return RouteDecision(intent="icp_customers", topic=topic, tier="tier2", auth_required=True)

    # Feature #8: Communication & Bonc.me
    if any(k in lower for k in ("unread messages", "unread bonc.me", "my unread chats")):
        return RouteDecision(intent="boncme_unread", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("summarize my conversations", "last week", "summarize bonc.me")):
        return RouteDecision(intent="boncme_summary", topic=topic, tier="tier2", auth_required=True)
    if any(k in lower for k in ("forward this post", "forward post", "share this post")):
        return RouteDecision(intent="boncme_forward", topic=topic, tier="tier1", auth_required=True)

    # Feature #10: Credits & Campaigns
    if any(k in lower for k in ("available campaigns", "eligible campaigns")):
        return RouteDecision(intent="campaigns_available", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("campaign report", "performance report of my campaign", "campaign ctr")):
        return RouteDecision(intent="campaign_report", topic=topic, tier="tier2", auth_required=True)
    if any(k in lower for k in ("credit", "credits", "credit balance")):
        return RouteDecision(intent="credits_balance", topic=topic, tier="tier1", auth_required=True)

    # Feature #11: Notifications & Activity
    if any(k in lower for k in ("unread notifications", "my notifications")):
        return RouteDecision(intent="notifications", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("pending connection", "connection requests")):
        return RouteDecision(intent="pending_connections", topic=topic, tier="tier1", auth_required=True)
    if any(k in lower for k in ("recent activities", "recent activity")):
        return RouteDecision(intent="recent_activity", topic=topic, tier="tier1", auth_required=True)

    # Feature #12: Analytics & Insights
    if any(k in lower for k in ("performance of my posts", "most engaging post", "post performance")):
        return RouteDecision(intent="analytics_posts", topic=topic, tier="tier2", auth_required=True)
    if any(k in lower for k in ("business enquiries", "analyze my business enquiries", "enquiry funnel")):
        return RouteDecision(intent="analytics_enquiries", topic=topic, tier="tier2", auth_required=True)

    # Feature #13: Help Center & SOP FAQ (check BEFORE generic search so "guide me how to upload article" hits Help KB)
    if any(
        k in lower
        for k in (
            "how can i", "how to ", "guide me", "steps to", "process of creating",
            "verification process", "credit rules", "how do i", "kaise upload",
            "kaise publish", "kaise banaye",
        )
    ):
        return RouteDecision(
            intent="help_faq",
            topic=topic or message,
            tier="tier1",
            doc_type="help",
            response_depth=_infer_response_depth(message, "help_faq", mods),
        )

    # Count / Stats queries
    if any(k in lower for k in ("how many", "total number", "count of", "kitne", "kitni")):
        return RouteDecision(intent="count", topic=topic, tier="tier1", doc_type=doc_type, city=city)

    # Feature #2: Compare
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
            response_depth="detailed",
        )

    # Feature #3: Recommend
    if any(k in lower for k in ("recommend", "suggest")) or personalized:
        return RouteDecision(
            intent="recommend",
            topic=topic,
            tier="tier1",
            doc_type=doc_type,
            city=city,
            work_mode=work_mode,
            experience_years=experience_years,
            sort_by=sort_by,
            personalized=personalized,
            response_depth=_infer_response_depth(message, "recommend", mods),
        )

    # Feature #1: Universal Search
    if doc_type is not None or any(
        k in lower for k in ("search", "find", "show me", "cold chain", "packaging", "logistics", "services", "digital marketing")
    ):
        return RouteDecision(
            intent="search",
            topic=topic,
            tier="tier1",
            doc_type=doc_type,
            city=city,
            work_mode=work_mode,
            experience_years=experience_years,
            sort_by=sort_by,
            personalized=personalized,
            response_depth=_infer_response_depth(message, "search", mods),
        )

    # Stage 2: Tier-1 LLM fallback for ambiguous queries
    prompts = load_prompts()
    try:
        raw = await get_llm_factory().complete(
            system_prompt=prompts["router"],
            messages=[{"role": "user", "content": message}],
            tier="tier1",
            max_tokens=40,
        )
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            parsed = json.loads(raw[start : end + 1])
            intent = str(parsed.get("intent", "general"))
            if intent == "compare":
                intent = "compare_entity"
            llm_topic = str(parsed.get("topic") or topic)
            llm_depth = str(parsed.get("depth") or "").lower()
            depth: Literal["brief", "detailed"] = (
                "detailed" if llm_depth == "detailed" else _infer_response_depth(message, intent, mods)
            )
            tier = "tier2" if intent.startswith("compare") or depth == "detailed" else "tier1"
            return RouteDecision(
                intent=intent,
                topic=llm_topic,
                tier=tier,
                doc_type=doc_type,
                city=city,
                work_mode=work_mode,
                experience_years=experience_years,
                sort_by=sort_by,
                personalized=personalized,
                response_depth=depth,
            )
    except Exception:
        pass

    return RouteDecision(
        intent="general",
        topic=topic,
        tier="tier1",
        doc_type=doc_type,
        city=city,
        work_mode=work_mode,
        experience_years=experience_years,
        sort_by=sort_by,
        personalized=personalized,
    )
