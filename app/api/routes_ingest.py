from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.rag.qdrant_store import get_rag_store

router = APIRouter(prefix="/api/ai/ingest", tags=["Ingestion"])


class IngestDocument(BaseModel):
    id: str
    doc_type: str = "product"
    title: str
    content: str
    category: str = ""
    city: str = ""
    is_verified: bool = True
    rating: float = 0.0
    route: str = ""


class IngestSyncRequest(BaseModel):
    documents: list[IngestDocument] = Field(..., min_length=1, max_length=200)


@router.post("/sync")
async def ingest_sync(body: IngestSyncRequest) -> dict[str, Any]:
    """Webhook called by .NET whenever a product, vendor, or article is created/updated."""
    count = await get_rag_store().upsert_documents(
        [doc.model_dump() for doc in body.documents]
    )
    return {"ok": True, "indexed_count": count}
