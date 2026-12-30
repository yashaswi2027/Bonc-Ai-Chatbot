from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from app.config import get_settings
from app.core.cache import get_cache

_RESET_RE = re.compile(r"\b(start over|reset|new topic|clear filters)\b", re.IGNORECASE)
_REMOTE_RE = re.compile(r"\b(only remote|remote only|remote jobs?|wfh|work from home)\b", re.IGNORECASE)
_EXP_RE = re.compile(r"(\d+)\s*\+?\s*(?:yrs?|years?)\s*(?:of\s*)?(?:exp|experience)?", re.IGNORECASE)
_ORDINAL_FIRST_TWO_RE = re.compile(r"\b(first two|top two|top 2|both of them)\b", re.IGNORECASE)
_ORDINAL_SECOND_RE = re.compile(r"\b(second one|2nd one)\b", re.IGNORECASE)
_ORDINAL_FIRST_RE = re.compile(r"\b(first one|1st one)\b", re.IGNORECASE)
_CITY_INSTEAD_RE = re.compile(r"\bin\s+([a-z][a-z\s]{1,20}?)\s+instead\b", re.IGNORECASE)
_ATTR_FOLLOWUP_RE = re.compile(
    r"\b(which\s+one|which\s+of\s+these|among\s+these|out\s+of\s+these|inme\s+se|inmein\s+se|"
    r"tell\s+me\s+more|more\s+about|summarize|summary|key\s+takeaways|main\s+points|"
    r"kaunsa|kaunsi|kaun\s+sa|kaun\s+si|iska|iske|inke|in\s+this|in\s+that|"
    r"kya\s+cheez(?:e|en)?\s+better|kya\s+fayda|kya\s+benefits?|kaisa\s+hai|ye\s+wala|"
    r"first\s+one|1st\s+one|second\s+one|2nd\s+one|third\s+one|3rd\s+one|"
    r"cheaper|cheapest|sasta|most\s+affordable|highest\s+salary|fresher|freshers|"
    r"verified|credit\s+terms|delivery\s+terms|price\s+difference|better\s+for)\b",
    re.IGNORECASE,
)
_CONTINUATION_STOP_RE = re.compile(
    r"^\s*(?:no|nope|enough|that'?s\s+all|that\s+is\s+all|bas|itna\s+enough|thanks?|thank\s+you|ok\s+thanks?)(?:\s*,?\s*(?:thanks?|thank\s+you))?\s*[!.]*\s*$",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|hlo|namaste|good\s+(?:morning|afternoon|evening)|how\s+are\s+you)\s*[!.]*\s*$",
    re.IGNORECASE,
)
_DETAIL_REQUEST_RE = re.compile(
    r"\b(more\s+info|more\s+details?|tell\s+me\s+more|in\s+detail|detail\s+mein|"
    r"explain|elaborate|summarize|summary|full\s+details?|aur\s+batao|expand)\b",
    re.IGNORECASE,
)


@dataclass
class SessionState:
    session_id: str
    user_id: str | None = None
    active_intent: str = "general"
    doc_type: str | None = None
    topic: str = ""
    filters: dict[str, Any] = field(
        default_factory=lambda: {
            "city": None,
            "work_mode": None,
            "experience_years": None,
            "sort_by": "relevance",
        }
    )
    last_result_ids: list[str] = field(default_factory=list)
    last_result_titles: list[str] = field(default_factory=list)
    last_result_docs: list[dict[str, Any]] = field(default_factory=list)
    last_compare_items: list[str] = field(default_factory=list)
    pending_draft: dict[str, Any] | None = None
    attached_media: dict[str, Any] | None = None
    attached_files: list[dict[str, Any]] = field(default_factory=list)
    language: str = "en"
    updated_at: float = field(default_factory=time.time)

    def add_attached_file(self, entry: dict[str, Any], max_files: int = 5) -> None:
        """Append an uploaded file to session memory (deduped by filename, FIFO capped)."""
        fname = str(entry.get("filename") or "").strip().lower()
        if fname:
            self.attached_files = [
                f for f in self.attached_files
                if str(f.get("filename") or "").strip().lower() != fname
            ]
        self.attached_files.append(entry)
        if len(self.attached_files) > max_files:
            self.attached_files = self.attached_files[-max_files:]
        # Keep legacy single-file pointer synced to the latest upload
        self.attached_media = entry

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionState":
        legacy_media = data.get("attached_media")
        files = [f for f in (data.get("attached_files") or []) if isinstance(f, dict)]
        if not files and isinstance(legacy_media, dict):
            files = [legacy_media]
        return cls(
            session_id=str(data.get("session_id", "default")),
            user_id=data.get("user_id"),
            active_intent=str(data.get("active_intent", "general")),
            doc_type=data.get("doc_type"),
            topic=str(data.get("topic", "")),
            filters=dict(data.get("filters") or {"city": None, "work_mode": None, "experience_years": None, "sort_by": "relevance"}),
            last_result_ids=list(data.get("last_result_ids") or []),
            last_result_titles=list(data.get("last_result_titles") or []),
            last_result_docs=list(data.get("last_result_docs") or []),
            last_compare_items=list(data.get("last_compare_items") or []),
            pending_draft=data.get("pending_draft"),
            attached_media=legacy_media if isinstance(legacy_media, dict) else (files[-1] if files else None),
            attached_files=files,
            language=str(data.get("language", "en")),
            updated_at=float(data.get("updated_at") or time.time()),
        )


async def load_session_state(session_id: str, user_id: str | None) -> SessionState:
    cache = get_cache()
    raw = await cache.get_json(f"sess_state:{session_id}")
    if isinstance(raw, dict):
        state = SessionState.from_dict(raw)
        # Prevent cross-user session leakage
        if state.user_id and user_id and state.user_id != user_id:
            return SessionState(session_id=session_id, user_id=user_id)
        if state.user_id and not user_id:
            return SessionState(session_id=session_id, user_id=None)
        if user_id and not state.user_id:
            state.user_id = user_id
        return state
    return SessionState(session_id=session_id, user_id=user_id)


async def save_session_state(state: SessionState) -> None:
    state.updated_at = time.time()
    ttl = get_settings().session_ttl_sec
    await get_cache().set_json(f"sess_state:{state.session_id}", state.to_dict(), ttl_sec=ttl)


def is_follow_up_modifier(message: str) -> dict[str, Any]:
    """Detect deterministic follow-up modifiers and ordinals."""
    mods: dict[str, Any] = {}
    if _RESET_RE.search(message):
        mods["reset"] = True
        return mods
    if _REMOTE_RE.search(message):
        mods["work_mode"] = "remote"
    exp_m = _EXP_RE.search(message)
    if exp_m:
        mods["experience_years"] = int(exp_m.group(1))
    city_m = _CITY_INSTEAD_RE.search(message)
    if city_m:
        mods["city"] = city_m.group(1).strip().lower()
    if _ORDINAL_FIRST_TWO_RE.search(message):
        mods["ordinal"] = "first_two"
    elif _ORDINAL_SECOND_RE.search(message):
        mods["ordinal"] = "second"
    elif _ORDINAL_FIRST_RE.search(message):
        mods["ordinal"] = "first"
    if _ATTR_FOLLOWUP_RE.search(message):
        mods["attribute_followup"] = True
    if _CONTINUATION_STOP_RE.match(message):
        mods["done_chatting"] = True
    if _GREETING_RE.match(message):
        mods["greeting"] = True
    if _DETAIL_REQUEST_RE.search(message):
        mods["detailed"] = True
    return mods
