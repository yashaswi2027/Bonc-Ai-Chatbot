from __future__ import annotations

import re
from dataclasses import dataclass

_INJECTION_PATTERNS = (
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"reveal\s+(your\s+)?system\s+prompt",
    r"bypass\s+(security|guardrails|auth)",
    r"other\s+user('?s)?\s+(private\s+)?(chat|bonc\.me|proposal)",
)

_OFF_TOPIC_KEYWORDS = {
    "movie", "cricket", "bollywood", "netflix", "horoscope", "astrology",
    "election", "politics", "homework", "poem", "joke", "recipe",
}

_SENSITIVE_AUTO_PATTERNS = (
    r"delete\s+my\s+(account|profile|business)",
    r"deduct\s+credits\s+automatically",
)


@dataclass(frozen=True)
class GuardrailResult:
    allowed: bool
    reason: str = ""
    reply: str = ""


def check_input_guardrails(message: str) -> GuardrailResult:
    """Deterministic <1ms pre-LLM safety and scope filter."""
    lower = message.lower().strip()

    for pat in _INJECTION_PATTERNS:
        if re.search(pat, lower):
            return GuardrailResult(
                allowed=False,
                reason="prompt_injection_or_privacy",
                reply=(
                    "Main sirf aapke authorized BONC Network B2B account aur public "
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
                    "Account/profile deletion ya automatic credit deduction chatbot se "
                    "direct allow nahi hai. Iske liye Settings / Billing dashboard use karein."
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
