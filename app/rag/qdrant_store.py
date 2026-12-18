from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from app.config import get_settings
from app.db.sql_reader import clean_html, to_epoch_ts


@dataclass
class RetrievedDoc:
    id: str
    doc_type: str
    title: str
    content: str
    category: str = ""
    city: str = ""
    is_verified: bool = True
    rating: float = 0.0
    route: str = ""
    score: float = 0.0
    vendor_name: str = ""
    price: str = ""
    skills: str = ""
    is_featured: bool = False
    created_at_ts: int = 0


class QdrantRAGStore:
    """Low-RAM FastEmbed (ONNX) + Qdrant store supporting local disk & cluster modes."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: QdrantClient | None = None
        self._embedder: Any = None
        self._vector_size: int | None = None

    def _get_embedder(self) -> Any:
        if self._embedder is None:
            from fastembed import TextEmbedding

            self._embedder = TextEmbedding(model_name=self._settings.embedding_model)
        return self._embedder

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        embedder = self._get_embedder()
        vectors = [vec.tolist() for vec in embedder.embed(texts)]
        if vectors and self._vector_size is None:
            self._vector_size = len(vectors[0])
        return vectors

    def _get_client(self) -> QdrantClient:
        if self._client is None:
            if self._settings.qdrant_mode == "server":
                self._client = QdrantClient(
                    url=self._settings.qdrant_url,
                    api_key=self._settings.qdrant_api_key or None,
                    # pyrefly: ignore[bad-argument-type]
                    timeout=10.0,
                )
            else:
                self._client = QdrantClient(path=self._settings.qdrant_local_path)
        return self._client

    def _ensure_collection(self, vector_size: int) -> None:
        client = self._get_client()
        name = self._settings.qdrant_collection
        if not client.collection_exists(name):
            client.create_collection(
                collection_name=name,
                vectors_config=VectorParams(
                    size=vector_size,
                    distance=Distance.COSINE,
                    on_disk=True,
                ),
            )
        for field_name, schema in (
            ("doc_type", PayloadSchemaType.KEYWORD),
            ("city_norm", PayloadSchemaType.KEYWORD),
            ("is_verified", PayloadSchemaType.BOOL),
            ("created_at_ts", PayloadSchemaType.INTEGER),
        ):
            try:
                client.create_payload_index(collection_name=name, field_name=field_name, field_schema=schema)
            except Exception:
                pass

    async def upsert_documents(self, docs: list[dict[str, Any]]) -> int:
        if not docs:
            return 0
        cleaned_docs: list[dict[str, Any]] = []
        texts: list[str] = []
        for d in docs:
            title = clean_html(d.get("title", ""))
            category = clean_html(d.get("category", ""))
            city = clean_html(d.get("city", ""))
            content = clean_html(d.get("content", ""))
            skills = clean_html(d.get("skills", ""))
            vendor_name = clean_html(d.get("vendor_name", ""))
            price = str(d.get("price", "") or "").strip()
            if price in {"0", "0.0", "0.00", "INR 0", "INR 0.00"}:
                price = "Price on Request"
            cleaned_docs.append(
                {
                    **d,
                    "title": title or "BONC Item",
                    "category": category,
                    "city": city,
                    "city_norm": city.lower(),
                    "content": content,
                    "skills": skills,
                    "vendor_name": vendor_name,
                    "price": price,
                    "is_featured": bool(d.get("is_featured", False)),
                    "created_at_ts": to_epoch_ts(d.get("created_at_ts") or d.get("published_at")),
                }
            )
            texts.append(f"{title}. {category}. {city}. {skills}. {content}")

        vectors = await asyncio.to_thread(self._embed_sync, texts)
        if not vectors:
            return 0

        def _upsert_sync() -> int:
            self._ensure_collection(len(vectors[0]))
            points = []
            for doc, vec in zip(cleaned_docs, vectors):
                raw_id = f"{doc.get('doc_type', 'doc')}:{doc.get('id', doc.get('title', ''))}"
                point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, raw_id))
                points.append(
                    PointStruct(
                        id=point_id,
                        vector=vec,
                        payload={
                            "source_id": str(doc.get("id", point_id)),
                            "doc_type": str(doc.get("doc_type", "product")),
                            "title": doc["title"],
                            "content": doc["content"],
                            "category": doc["category"],
                            "city": doc["city"],
                            "city_norm": doc["city_norm"],
                            "is_verified": bool(doc.get("is_verified", True)),
                            "is_featured": doc["is_featured"],
                            "rating": float(doc.get("rating", 0.0)),
                            "route": str(doc.get("route", "")),
                            "vendor_name": doc["vendor_name"],
                            "price": doc["price"],
                            "skills": doc["skills"],
                            "created_at_ts": doc["created_at_ts"],
                        },
                    )
                )
            self._get_client().upsert(
                collection_name=self._settings.qdrant_collection,
                points=points,
            )
            return len(points)

        return await asyncio.to_thread(_upsert_sync)

    async def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        doc_type: str | None = None,
        doc_types: list[str] | None = None,
        city: str | None = None,
        verified_only: bool = False,
        exclude_ids: set[str] | None = None,
        sort_by: Literal["relevance", "latest"] = "relevance",
    ) -> list[RetrievedDoc]:
        vectors = await asyncio.to_thread(self._embed_sync, [query or "bonc"])
        if not vectors:
            return []
        query_vec = vectors[0]
        keywords = [w for w in (query or "").lower().split() if len(w) >= 3]
        city_lower = city.strip().lower() if city else None
        excluded = exclude_ids or set()
        target_types = list(doc_types) if doc_types else ([doc_type] if doc_type else [])

        def _search_sync() -> list[RetrievedDoc]:
            client = self._get_client()
            name = self._settings.qdrant_collection
            if not client.collection_exists(name):
                return []

            must_conditions: list[FieldCondition] = []
            if len(target_types) == 1:
                must_conditions.append(
                    FieldCondition(key="doc_type", match=MatchValue(value=target_types[0]))
                )
            elif len(target_types) > 1:
                must_conditions.append(
                    FieldCondition(key="doc_type", match=MatchAny(any=target_types))
                )
            if verified_only:
                must_conditions.append(
                    FieldCondition(key="is_verified", match=MatchValue(value=True))
                )
            q_filter = Filter(must=must_conditions) if must_conditions else None

            fetch_limit = max(top_k * 6, 30) if (city_lower or sort_by == "latest" or excluded) else max(top_k * 2, 10)
            res = client.query_points(
                collection_name=name,
                query=query_vec,
                query_filter=q_filter,
                limit=fetch_limit,
                with_payload=True,
            )
            hits = res.points if hasattr(res, "points") else []
            scored: list[RetrievedDoc] = []
            for pt in hits:
                p = pt.payload or {}
                source_id = str(p.get("source_id", pt.id))
                if source_id in excluded:
                    continue
                doc_city = str(p.get("city", ""))
                if city_lower and city_lower not in doc_city.lower():
                    continue
                haystack = (
                    f"{p.get('title', '')} {p.get('category', '')} {doc_city} "
                    f"{p.get('skills', '')} {p.get('vendor_name', '')} {p.get('content', '')}"
                ).lower()
                kw_hits = sum(1 for k in keywords if k in haystack)
                featured_boost = 0.03 if p.get("is_featured") else 0.0
                hybrid_score = float(pt.score or 0.0) + (0.06 * kw_hits) + featured_boost
                scored.append(
                    RetrievedDoc(
                        id=source_id,
                        doc_type=str(p.get("doc_type", "product")),
                        title=str(p.get("title", "BONC Item")),
                        content=str(p.get("content", "")),
                        category=str(p.get("category", "")),
                        city=doc_city,
                        is_verified=bool(p.get("is_verified", True)),
                        rating=float(p.get("rating", 0.0)),
                        route=str(p.get("route", "")),
                        score=round(hybrid_score, 4),
                        vendor_name=str(p.get("vendor_name", "")),
                        price=str(p.get("price", "")),
                        skills=str(p.get("skills", "")),
                        is_featured=bool(p.get("is_featured", False)),
                        created_at_ts=int(p.get("created_at_ts") or 0),
                    )
                )
            if sort_by == "latest":
                scored.sort(key=lambda d: (d.created_at_ts, d.score), reverse=True)
            else:
                scored.sort(key=lambda d: d.score, reverse=True)
            return scored[:top_k]

        return await asyncio.to_thread(_search_sync)


_rag_singleton: QdrantRAGStore | None = None


def get_rag_store() -> QdrantRAGStore:
    global _rag_singleton
    if _rag_singleton is None:
        _rag_singleton = QdrantRAGStore()
    return _rag_singleton
