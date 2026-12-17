from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Mock BONC .NET Backend", version="1.0.0")

MOCK_PRODUCTS = [
    {
        "id": "prod-101",
        "title": "Industrial Cold Chain Storage Unit (-25C)",
        "vendor_name": "ArcticFlow Logistics Pvt Ltd",
        "category": "Cold Chain",
        "city": "Mumbai",
        "price": "INR 4.5 Lakh / unit",
        "is_verified": True,
    },
    {
        "id": "prod-102",
        "title": "Pharma Refrigerated Reefer Transport",
        "vendor_name": "FrostLine Express India",
        "category": "Cold Chain",
        "city": "Pune",
        "price": "INR 42 / km",
        "is_verified": True,
    },
    {
        "id": "prod-103",
        "title": "5-Ply Corrugated Export Packaging Boxes",
        "vendor_name": "PackPro Industries",
        "category": "Packaging",
        "city": "Delhi NCR",
        "price": "INR 38 / box",
        "is_verified": True,
    },
]


class RfqRequest(BaseModel):
    requirement: str
    topic: str = ""
    quantity: str = "Standard"


class ProfileUpdateRequest(BaseModel):
    bio_note: str


@app.get("/api/products/search")
async def search_products(q: str = "", limit: int = 5) -> dict[str, Any]:
    ql = q.lower().strip()
    matches = [
        p
        for p in MOCK_PRODUCTS
        if not ql
        or any(tok in f"{p['title']} {p['category']} {p['city']}".lower() for tok in ql.split())
    ]
    return {"success": True, "items": matches[:limit]}


@app.get("/api/user/credits")
async def get_credits() -> dict[str, Any]:
    return {"credits": 250, "plan": "Pro Business", "currency": "BONC Credits"}


@app.post("/api/rfq/create")
async def create_rfq(body: RfqRequest) -> dict[str, Any]:
    rfq_id = f"RFQ-{str(uuid.uuid4())[:6].upper()}"
    return {
        "ok": True,
        "status": "submitted",
        "rfq_id": rfq_id,
        "topic": body.topic,
        "quantity": body.quantity,
    }


@app.put("/api/business/profile")
async def update_profile(body: ProfileUpdateRequest) -> dict[str, Any]:
    return {"ok": True, "status": "updated", "bio_note": body.bio_note}
