from __future__ import annotations

from typing import Any

from app.tools.bonc_api_client import get_bonc_client


async def fetch_live_products(query: str, token: str | None = None) -> list[dict[str, Any]]:
    client = get_bonc_client()
    res = await client.get("/api/products/search", params={"q": query, "limit": 5}, token=token)
    if not res.get("ok") or not isinstance(res.get("data"), dict):
        return []
    items = res["data"].get("items", [])
    return [i for i in items if isinstance(i, dict)]


async def fetch_user_credits(token: str | None = None) -> dict[str, Any]:
    client = get_bonc_client()
    res = await client.get("/api/user/credits", token=token)
    if res.get("ok") and isinstance(res.get("data"), dict):
        return res["data"]
    return {"credits": 0, "plan": "Unknown", "note": "Live credit balance unavailable"}


async def submit_rfq(payload: dict[str, Any], token: str | None = None) -> dict[str, Any]:
    client = get_bonc_client()
    return await client.post("/api/rfq/create", json_body=payload, token=token)


async def update_business_profile(
    payload: dict[str, Any], token: str | None = None
) -> dict[str, Any]:
    client = get_bonc_client()
    return await client.put("/api/business/profile", json_body=payload, token=token)


def build_boncme_deeplink(vendor_id: str, vendor_name: str, draft_intro: str) -> dict[str, str]:
    """BONC.me stays strictly human-to-human; AI only prepares a draft + deep-link."""
    return {
        "label": f"Continue in BONC.me ({vendor_name})",
        "route": f"/bonc-me/chat/{vendor_id}",
        "draft_message": draft_intro,
    }
