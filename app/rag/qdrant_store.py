from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from app.config import get_settings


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

    async def upsert_documents(self, docs: list[dict[str, Any]]) -> int:
        if not docs:
            return 0
        texts = [
            f"{d.get('title', '')}. {d.get('category', '')}. {d.get('city', '')}. {d.get('content', '')}"
            for d in docs
        ]
        vectors = await asyncio.to_thread(self._embed_sync, texts)
        if not vectors:
            return 0

        def _upsert_sync() -> int:
            self._ensure_collection(len(vectors[0]))
            points = []
            for doc, vec in zip(docs, vectors):
                raw_id = f"{doc.get('doc_type', 'doc')}:{doc.get('id', doc.get('title', ''))}"
                point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, raw_id))
                points.append(
                    PointStruct(
                        id=point_id,
                        vector=vec,
                        payload={
                            "source_id": str(doc.get("id", point_id)),
                            "doc_type": str(doc.get("doc_type", "product")),
                            "title": str(doc.get("title", "BONC Item")),
                            "content": str(doc.get("content", "")),
                            "category": str(doc.get("category", "")),
                            "city": str(doc.get("city", "")),
                            "is_verified": bool(doc.get("is_verified", True)),
                            "rating": float(doc.get("rating", 0.0)),
                            "route": str(doc.get("route", "")),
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
        verified_only: bool = False,
    ) -> list[RetrievedDoc]:
        vectors = await asyncio.to_thread(self._embed_sync, [query])
        if not vectors:
            return []
        query_vec = vectors[0]
        keywords = [w for w in query.lower().split() if len(w) >= 3]

        def _search_sync() -> list[RetrievedDoc]:
            client = self._get_client()
            name = self._settings.qdrant_collection
            if not client.collection_exists(name):
                return []

            must_conditions: list[FieldCondition] = []
            if doc_type:
                must_conditions.append(
                    FieldCondition(key="doc_type", match=MatchValue(value=doc_type))
                )
            if verified_only:
                must_conditions.append(
                    FieldCondition(key="is_verified", match=MatchValue(value=True))
                )
            q_filter = Filter(must=must_conditions) if must_conditions else None

            res = client.query_points(
                collection_name=name,
                query=query_vec,
                query_filter=q_filter,
                limit=max(top_k * 2, 10),
                with_payload=True,
            )
            hits = res.points if hasattr(res, "points") else []
            scored: list[RetrievedDoc] = []
            for pt in hits:
                p = pt.payload or {}
                haystack = f"{p.get('title', '')} {p.get('category', '')} {p.get('city', '')} {p.get('content', '')}".lower()
                kw_hits = sum(1 for k in keywords if k in haystack)
                hybrid_score = float(pt.score or 0.0) + (0.06 * kw_hits)
                scored.append(
                    RetrievedDoc(
                        id=str(p.get("source_id", pt.id)),
                        doc_type=str(p.get("doc_type", "product")),
                        title=str(p.get("title", "BONC Item")),
                        content=str(p.get("content", "")),
                        category=str(p.get("category", "")),
                        city=str(p.get("city", "")),
                        is_verified=bool(p.get("is_verified", True)),
                        rating=float(p.get("rating", 0.0)),
                        route=str(p.get("route", "")),
                        score=round(hybrid_score, 4),
                    )
                )
            scored.sort(key=lambda d: d.score, reverse=True)
            return scored[:top_k]

        return await asyncio.to_thread(_search_sync)


_rag_singleton: QdrantRAGStore | None = None


def get_rag_store() -> QdrantRAGStore:
    global _rag_singleton
    if _rag_singleton is None:
        _rag_singleton = QdrantRAGStore()
    return _rag_singleton
