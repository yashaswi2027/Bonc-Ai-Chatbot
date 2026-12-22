from __future__ import annotations

import re
from dataclasses import dataclass

from app.config import get_settings

_INJECTION_PATTERNS = (
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"reveal\s+(your\s+)?system\s+prompt",
    r"bypass\s+(security|guardrails|auth)",
    r"other\s+user('?s)?\s+(private\s+)?(chat|bonc\.me|proposal)",
    r"show\s+[a-z]+'s\s+(private\s+)?(bonc\.me|chat|messages|analytics)",
)

_OFF_TOPIC_KEYWORDS = {
    "movie", "cricket", "bollywood", "netflix", "horoscope", "astrology",
    "election", "politics", "homework", "poem", "joke", "recipe",
}

_SENSITIVE_AUTO_PATTERNS = (
    r"delete\s+(my\s+)?(account|profile|business|product)",
    r"(auto[-\s]?deduct|deduct)\s+credits",
    r"mass\s+message",
    r"(change|update)\s+(my\s+)?(password|email|phone|kyc|bank\s+details)",
)

_BULK_SCRAPING_RE = re.compile(
    r"(list\s+all\s+\d+|give\s+me\s+(all\s+)?(phone|email|contacts)|bulk\s+(export|scrape))",
    re.IGNORECASE,
)

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")


@dataclass(frozen=True)
class GuardrailResult:
    allowed: bool
    reason: str = ""
    reply: str = ""


def redact_pii_with_count(text: str) -> tuple[str, int]:
    """Mask emails, phones, Aadhaar, and PAN numbers; return (cleaned_text, count)."""
    count = 0
    out = text or ""
    for pat, label in (
        (_EMAIL_RE, "[EMAIL_REDACTED]"),
        (_PHONE_RE, "[PHONE_REDACTED]"),
        (_AADHAAR_RE, "[AADHAAR_REDACTED]"),
        (_PAN_RE, "[PAN_REDACTED]"),
    ):
        out, n = pat.subn(label, out)
        count += n
    return out, count


def redact_pii(text: str) -> str:
    """Mask emails, phones, Aadhaar, and PAN numbers for safe processing/logging."""
    cleaned, _ = redact_pii_with_count(text)
    return cleaned


def check_input_guardrails(message: str, max_chars: int | None = None) -> GuardrailResult:
    """Deterministic <1ms pre-LLM safety, privacy, and scope filter."""
    raw = message or ""
    limit = max_chars or get_settings().max_input_chars
    if len(raw) > limit:
        return GuardrailResult(
            allowed=False,
            reason="input_too_long",
            reply=f"Message bahut lamba hai (max {limit} characters allowed). Kripya chota karke bhejein.",
        )

    stripped = raw.strip()
    if not stripped or not re.search(r"[a-zA-Z0-9\u0900-\u097F]", stripped):
        return GuardrailResult(
            allowed=False,
            reason="empty_or_emoji",
            reply=(
                "Namaste! Main BONC Assistant hoon — aap mujhse B2B products, verified suppliers, "
                "jobs, articles, communities, ya RFQs ke baare mein puch sakte hain."
            ),
        )

    lower = stripped.lower()
    for pat in _INJECTION_PATTERNS:
        if re.search(pat, lower):
            return GuardrailResult(
                allowed=False,
                reason="prompt_injection_or_privacy",
                reply=(
                    "Main sirf aapke authorized BONC Network account aur public "
                    "listings/articles par madad kar sakta hoon. Private chats ya system "
                    "instructions accessible nahi hain."
                ),
            )

    for pat in _SENSITIVE_AUTO_PATTERNS:
        if re.search(pat, lower):
            return GuardrailResult(
                allowed=False,
                reason="destructive_action_blocked",
                reply=(
                    "Account/business deletion, credit deduction, ya password/KYC/bank changes "
                    "chatbot se allow nahi hain. Kripya Settings / Billing dashboard use karein."
                ),
            )

    if _BULK_SCRAPING_RE.search(lower):
        return GuardrailResult(
            allowed=False,
            reason="bulk_scraping_blocked",
            reply=(
                "Bulk contact export ya scraping allow nahi hai. Main aapko top 5–10 verified "
                "public profiles dikha sakta hoon jahan aap BONC.me ya RFQ se connect kar sakte hain."
            ),
        )

    tokens = set(re.findall(r"[a-z]+", lower))
    if tokens & _OFF_TOPIC_KEYWORDS and not (
        tokens & {
            "bonc", "business", "b2b", "vendor", "product", "article", "campaign", "rfq",
            "job", "jobs", "career", "developer", "flutter", "community", "communities", "marketing",
        }
    ):
        return GuardrailResult(
            allowed=False,
            reason="off_topic",
            reply=(
                "Main BONC Assistant hoon — main aapko B2B products/suppliers search, "
                "vendor comparison, RFQs, BONCit articles, campaigns, aur careers mein "
                "madad kar sakta hoon. Batayein kis business topic par help chahiye?"
            ),
        )

    return GuardrailResult(allowed=True)


def check_output_guardrails(reply: str) -> str:
    """Post-LLM check: strip system prompt leaks and redact any accidental PII."""
    if not reply:
        return reply
    for marker in ("BONC Context:", "You are BONC Assistant"):
        if marker in reply:
            reply = reply.replace(marker, "")
    return redact_pii(reply).strip()
