from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.config import get_settings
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
async def ingest_sync(
    body: IngestSyncRequest,
    x_ingest_key: str | None = Header(default=None),
) -> dict[str, Any]:
    """Webhook called by .NET whenever a product, vendor, or article is created/updated."""
    expected = get_settings().ingest_service_key
    if expected and not hmac.compare_digest((x_ingest_key or "").encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid X-Ingest-Key")
    count = await get_rag_store().upsert_documents(
        [doc.model_dump() for doc in body.documents]
    )
    return {"ok": True, "indexed_count": count}
