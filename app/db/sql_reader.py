from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

import jwt
import pymssql

from app.config import get_settings

logger = logging.getLogger("bonc.sql_reader")

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")


_NON_PRICE_VALUES = frozenset({"0", "0.0", "0.00", "inr 0", "inr 0.00", "yes", "no", "true", "false", "n/a", "na", "null", "none"})


def normalize_price(val: Any) -> str:
    """Normalize empty/zero/boolean flag prices (e.g. B2BProducts.CustomizedPrice='Yes') to 'Price on Request'."""
    price = str(val or "").strip()
    if not price or price.lower() in _NON_PRICE_VALUES:
        return "Price on Request"
    return price


def normalize_article_route(route: str, doc_type: str, source: str = "") -> str:
    """Ensure NetworkArticles routes carry ?source=network so mobile/web opens the right article table."""
    clean_route = (route or "").strip()
    if doc_type == "article" and source.strip().lower() == "network" and "source=network" not in clean_route.lower():
        sep = "&" if "?" in clean_route else "?"
        return f"{clean_route}{sep}source=network"
    return clean_route


def clean_html(text: Any) -> str:
    """Strip HTML tags, unescape entities, and collapse whitespace."""
    if not text:
        return ""
    raw = html.unescape(str(text))
    stripped = _HTML_TAG_RE.sub(" ", raw)
    return _WHITESPACE_RE.sub(" ", stripped).strip()


def to_epoch_ts(val: Any) -> int:
    """Convert datetime/ISO string to UTC epoch seconds (0 if missing)."""
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            return 0
    return 0


def decode_user_id_from_token(token: str | None) -> str | None:
    """Extract UserRowId from Authorization Bearer JWT using PyJWT."""
    if not token:
        return None
    raw = token.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw or raw.count(".") != 2:
        return None

    settings = get_settings()
    try:
        if settings.jwt_secret:
            kwargs: dict[str, Any] = {"algorithms": ["HS256", "RS256"]}
            if settings.jwt_issuer:
                kwargs["issuer"] = settings.jwt_issuer
            if settings.jwt_audience:
                kwargs["audience"] = settings.jwt_audience
            payload = jwt.decode(raw, settings.jwt_secret, **kwargs)
        elif settings.app_profile == "lite":
            payload = jwt.decode(raw, options={"verify_signature": False})
        else:
            return None
    except jwt.PyJWTError:
        return None

    for key in ("UserRowId", "userRowId", "user_id", "sub", "nameid"):
        val = payload.get(key)
        if val:
            return str(val).strip()
    return None


def _split_list(val: Any) -> list[str]:
    if not val:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    s = str(val).strip()
    if s.startswith("["):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except ValueError:
            pass
    return [p.strip() for p in re.split(r"[,;|]+", s) if p.strip()]


class SqlReader:
    """Read-only SQL Server reader for dbo.vw_Chatbot* views (no .NET changes)."""

    def __init__(self) -> None:
        self._user_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._user_cache_ttl = 300.0

    def _connect(self):
        s = get_settings()
        return pymssql.connect(
            server=s.sql_server_host,
            port=str(s.sql_server_port),
            user=s.sql_server_user,
            password=s.sql_server_password,
            database=s.sql_server_db,
            timeout=5,
            login_timeout=5,
            as_dict=True,
            charset="UTF-8",
        )

    def _query_sync(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        s = get_settings()
        if not s.sql_configured:
            return []
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    return list(cur.fetchall() or [])
        except Exception as exc:
            logger.warning("SQL read failed (%s): %s", type(exc).__name__, exc)
            return []

    async def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._query_sync, sql, params)

    def _normalize_doc(self, row: dict[str, Any], default_doc_type: str) -> dict[str, Any]:
        doc_type = str(row.get("doc_type") or default_doc_type)
        doc_id = str(row.get("id") or "")
        title = clean_html(row.get("title") or "BONC Item")
        category = clean_html(row.get("category") or "")
        city = clean_html(row.get("city") or "")
        content = clean_html(row.get("content") or "")
        raw_price = row.get("price") or row.get("salary_display")
        price = (
            normalize_price(raw_price)
            if doc_type == "product" or (raw_price is not None and str(raw_price).strip())
            else ""
        )
        skills = clean_html(row.get("skills") or "")
        source = str(row.get("source") or "").strip().lower()
        if doc_type == "job":
            meta_parts = [
                str(row.get("company_name") or "").strip(),
                str(row.get("work_mode") or "").strip(),
                str(row.get("employment_type") or "").strip(),
                price,
                skills,
            ]
            extra = " | ".join(p for p in meta_parts if p)
            if extra and extra not in content:
                content = f"{extra}. {content}".strip()

        raw_route = str(row.get("route") or f"/{doc_type}/{doc_id}")
        if doc_type == "job" and raw_route.startswith("/job/"):
            raw_route = "/careers" + raw_route
        route = normalize_article_route(raw_route, doc_type, source)

        return {
            "id": doc_id,
            "doc_type": doc_type,
            "title": title,
            "content": content,
            "category": category or str(row.get("company_name") or ""),
            "city": city,
            "is_verified": bool(row.get("is_verified", True)),
            "is_featured": bool(row.get("is_featured", False)),
            "rating": float(row.get("rating") or 0.0),
            "route": route,
            "source": source,
            "vendor_name": clean_html(row.get("vendor_name") or row.get("company_name") or ""),
            "owner_user_id": str(row.get("owner_user_id") or "").strip(),
            "image_url": str(row.get("image_url") or "").strip(),
            "price": price,
            "skills": skills,
            "work_mode": clean_html(row.get("work_mode") or ""),
            "experience_min": int(row["experience_min"]) if row.get("experience_min") is not None else 0,
            "created_at_ts": to_epoch_ts(row.get("published_at") or row.get("created_at")),
        }

    async def ping(self) -> bool:
        s = get_settings()
        if not s.sql_configured:
            return False
        rows = await self._query("SELECT 1 AS ok")
        return bool(rows)

    def invalidate_user_context(self, user_id: str) -> None:
        if user_id:
            self._user_cache.pop(user_id, None)

    async def fetch_all_knowledge_docs(self) -> list[dict[str, Any]]:
        """Read all 5 knowledge views for Qdrant indexing."""
        queries = [
            ("product", "SELECT * FROM dbo.vw_ChatbotProducts"),
            ("vendor", "SELECT * FROM dbo.vw_ChatbotVendors"),
            ("article", "SELECT * FROM dbo.vw_ChatbotArticles"),
            ("community", "SELECT * FROM dbo.vw_ChatbotCommunities"),
            ("job", "SELECT * FROM dbo.vw_ChatbotJobs"),
        ]
        results = await asyncio.gather(*(self._query(sql) for _, sql in queries))
        docs: list[dict[str, Any]] = []
        for (dtype, _), rows in zip(queries, results):
            for r in rows:
                docs.append(self._normalize_doc(r, dtype))
        return docs

    async def search_jobs(
        self,
        query: str,
        city: str | None = None,
        work_mode: str | None = None,
        experience_years: int | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        tokens = [t for t in re.findall(r"[a-zA-Z0-9]+", query) if len(t) >= 2][:4]
        where = ["1=1"]
        params: list[Any] = []
        if city:
            where.append("LOWER(COALESCE(city, '')) LIKE %s")
            params.append(f"%{city.lower()}%")
        if work_mode:
            where.append("LOWER(COALESCE(work_mode, '')) LIKE %s")
            params.append(f"%{work_mode.lower()}%")
        if experience_years is not None:
            where.append("COALESCE(experience_min, 0) <= %s")
            params.append(int(experience_years) + 1)
        if tokens:
            or_parts = []
            for tok in tokens:
                like = f"%{tok}%"
                or_parts.append(
                    "(title LIKE %s OR COALESCE(skills, '') LIKE %s OR COALESCE(category, '') LIKE %s OR COALESCE(content, '') LIKE %s)"
                )
                params.extend([like, like, like, like])
            where.append("(" + " OR ".join(or_parts) + ")")

        sql = f"""
            SELECT TOP {int(limit)} *
            FROM dbo.vw_ChatbotJobs
            WHERE {' AND '.join(where)}
            ORDER BY published_at DESC
        """
        rows = await self._query(sql, tuple(params))
        return [self._normalize_doc(r, "job") for r in rows]

    async def search_products(
        self,
        query: str,
        city: str | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        tokens = [t for t in re.findall(r"[a-zA-Z0-9]+", query) if len(t) >= 2][:4]
        where = ["1=1"]
        params: list[Any] = []
        if city:
            where.append("LOWER(COALESCE(city, '')) LIKE %s")
            params.append(f"%{city.lower()}%")
        if tokens:
            or_parts = []
            for tok in tokens:
                like = f"%{tok}%"
                or_parts.append(
                    "(title LIKE %s OR COALESCE(category, '') LIKE %s OR COALESCE(vendor_name, '') LIKE %s OR COALESCE(content, '') LIKE %s)"
                )
                params.extend([like, like, like, like])
            where.append("(" + " OR ".join(or_parts) + ")")
        sql = f"SELECT TOP {int(limit)} * FROM dbo.vw_ChatbotProducts WHERE {' AND '.join(where)}"
        rows = await self._query(sql, tuple(params))
        return [self._normalize_doc(r, "product") for r in rows]

    async def search_articles(
        self,
        query: str,
        sort_by: str = "relevance",
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        tokens = [t for t in re.findall(r"[a-zA-Z0-9]+", query) if len(t) >= 2][:4]
        where = ["1=1"]
        params: list[Any] = []
        score_exprs: list[str] = ["0"]
        score_params: list[Any] = []
        if tokens:
            or_parts = []
            for tok in tokens:
                like = f"%{tok}%"
                or_parts.append(
                    "(title LIKE %s OR COALESCE(category, '') LIKE %s OR COALESCE(content, '') LIKE %s)"
                )
                params.extend([like, like, like])
                score_exprs.append("CASE WHEN title LIKE %s THEN 3 ELSE 0 END")
                score_exprs.append("CASE WHEN COALESCE(content, '') LIKE %s THEN 1 ELSE 0 END")
                score_params.extend([like, like])
            where.append("(" + " OR ".join(or_parts) + ")")

        score_sql = " + ".join(score_exprs)
        order_clause = (
            f"ORDER BY ({score_sql}) DESC, published_at DESC"
            if sort_by != "latest"
            else f"ORDER BY published_at DESC, ({score_sql}) DESC"
        )
        sql = f"""
            SELECT TOP {int(limit)} *
            FROM dbo.vw_ChatbotArticles
            WHERE {' AND '.join(where)}
            {order_clause}
        """
        rows = await self._query(sql, tuple(params + score_params))
        return [self._normalize_doc(r, "article") for r in rows]

    async def count_entities(
        self,
        doc_type: str | None = None,
        city: str | None = None,
    ) -> dict[str, int]:
        """Return live row counts from dbo.vw_Chatbot* views."""
        view_map = {
            "product": ("dbo.vw_ChatbotProducts", True),
            "vendor": ("dbo.vw_ChatbotVendors", True),
            "article": ("dbo.vw_ChatbotArticles", False),
            "community": ("dbo.vw_ChatbotCommunities", False),
            "job": ("dbo.vw_ChatbotJobs", True),
        }
        targets = {doc_type: view_map[doc_type]} if doc_type in view_map else view_map

        async def _count_one(dtype: str, view_name: str, has_city: bool) -> tuple[str, int]:
            if city and has_city:
                rows = await self._query(
                    f"SELECT COUNT(*) AS cnt FROM {view_name} WHERE LOWER(COALESCE(city, '')) LIKE %s",
                    (f"%{city.lower()}%",),
                )
            else:
                rows = await self._query(f"SELECT COUNT(*) AS cnt FROM {view_name}")
            return dtype, int(rows[0]["cnt"]) if rows else 0

        pairs = await asyncio.gather(*(_count_one(k, v, c) for k, (v, c) in targets.items()))
        return dict(pairs)

    async def search_businesses(
        self,
        query: str,
        city: str | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        tokens = [t for t in re.findall(r"[a-zA-Z0-9]+", query) if len(t) >= 2][:4]
        where = ["1=1"]
        params: list[Any] = []
        if city:
            where.append("LOWER(COALESCE(city, '')) LIKE %s")
            params.append(f"%{city.lower()}%")
        if tokens:
            or_parts = []
            for tok in tokens:
                like = f"%{tok}%"
                or_parts.append(
                    "(title LIKE %s OR COALESCE(category, '') LIKE %s OR COALESCE(content, '') LIKE %s)"
                )
                params.extend([like, like, like])
            where.append("(" + " OR ".join(or_parts) + ")")

        sql = f"""
            SELECT TOP {int(limit)} *
            FROM dbo.vw_ChatbotVendors
            WHERE {' AND '.join(where)}
        """
        rows = await self._query(sql, tuple(params))
        return [self._normalize_doc(r, "vendor") for r in rows]

    async def compare_businesses(self, names_or_ids: list[str]) -> list[dict[str, Any]]:
        terms = [t.strip() for t in names_or_ids if t and t.strip()]
        if not terms:
            return []
        or_parts = []
        params: list[Any] = []
        for term in terms[:4]:
            like = f"%{term}%"
            or_parts.append("(CAST(id AS nvarchar(64)) = %s OR business_name LIKE %s OR services LIKE %s)")
            params.extend([term, like, like])
        sql = f"""
            SELECT TOP 6 *
            FROM dbo.vw_ChatbotBusinessServices
            WHERE {' OR '.join(or_parts)}
        """
        rows = await self._query(sql, tuple(params))
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": str(r.get("id") or ""),
                    "business_name": clean_html(r.get("business_name") or r.get("title") or ""),
                    "city": clean_html(r.get("city") or ""),
                    "category": clean_html(r.get("category") or ""),
                    "services": clean_html(r.get("services") or r.get("content") or ""),
                    "pricing": clean_html(r.get("pricing") or r.get("price_range") or "Price on Request"),
                    "terms": clean_html(r.get("payment_terms") or r.get("delivery_terms") or ""),
                    "is_verified": bool(r.get("is_verified", True)),
                    "route": str(r.get("route") or f"/business/{r.get('id', '')}"),
                }
            )
        return out

    async def fetch_user_context(self, user_id: str) -> dict[str, Any] | None:
        if not user_id:
            return None
        now = time.monotonic()
        cached = self._user_cache.get(user_id)
        if cached and cached[0] > now:
            return cached[1]

        rows = await self._query(
            "SELECT TOP 1 * FROM dbo.vw_ChatbotUserContext WHERE CAST(user_id AS nvarchar(64)) = %s",
            (user_id,),
        )
        if not rows:
            return None
        r = rows[0]
        ctx = {
            "user_id": str(r.get("user_id") or user_id),
            "name": clean_html(r.get("full_name") or r.get("name") or ""),
            "city": clean_html(r.get("preferred_city") or r.get("city") or ""),
            "profession": clean_html(r.get("profession") or r.get("headline") or ""),
            "skills": _split_list(r.get("skills")),
            "target_roles": _split_list(r.get("target_roles")),
            "industries": _split_list(r.get("industries")),
            "joined_group_ids": set(_split_list(r.get("joined_group_ids"))),
        }
        self._user_cache[user_id] = (now + self._user_cache_ttl, ctx)
        return ctx


_sql_reader_singleton: SqlReader | None = None


def get_sql_reader() -> SqlReader:
    global _sql_reader_singleton
    if _sql_reader_singleton is None:
        _sql_reader_singleton = SqlReader()
    return _sql_reader_singleton
