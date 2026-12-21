from __future__ import annotations

from typing import Any

from app.tools.bonc_api_client import get_bonc_client


async def fetch_live_products(query: str, city: str | None = None, token: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"q": query, "limit": 5}
    if city:
        params["city"] = city
    res = await get_bonc_client().get("/api/products/search", params=params, token=token)
    if not res.get("ok") or not isinstance(res.get("data"), dict):
        return []
    return [i for i in res["data"].get("items", []) if isinstance(i, dict)]


async def fetch_profile_completeness(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/profile/completeness", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_user_credits(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/user/credits", token=token)
    if res.get("ok") and isinstance(res.get("data"), dict):
        return res["data"]
    return {"available": False, "note": "Live credit balance is temporarily unavailable. Please check /credits."}


async def fetch_available_campaigns(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/campaigns/available", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_campaign_report(campaign_id: str, token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get(f"/api/campaigns/{campaign_id}/report", token=token)
    if res.get("status") == 403:
        return {"forbidden": True}
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_boncme_unread(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/bonc-me/threads", params={"unreadOnly": "true"}, token=token)
    if res.get("status") == 403:
        return {"forbidden": True}
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_boncme_messages(since_iso: str, limit: int = 200, token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/bonc-me/messages", params={"since": since_iso, "limit": limit}, token=token)
    if res.get("status") == 403:
        return {"forbidden": True}
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def search_connections(name: str, token: str | None = None) -> list[dict[str, Any]]:
    res = await get_bonc_client().get("/api/connections/search", params={"q": name}, token=token)
    if res.get("ok") and isinstance(res.get("data"), dict):
        return [i for i in res["data"].get("items", []) if isinstance(i, dict)]
    return []


async def fetch_notifications(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/notifications", params={"unreadOnly": "true", "limit": 20}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_pending_connections(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/connections/requests", params={"status": "pending", "limit": 20}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_recent_activity(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/activity/recent", params={"days": 7, "limit": 50}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_post_analytics(range_str: str = "30d", token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/analytics/posts", params={"range": range_str}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_top_post_analytics(range_str: str = "30d", token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/analytics/posts/top", params={"metric": "engagement", "range": range_str}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_enquiry_analytics(range_str: str = "30d", token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/analytics/enquiries", params={"range": range_str}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


# --- Write actions (ONLY called after HITL confirmation) ---

async def submit_rfq(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().post("/api/rfq/create", json_body=payload, token=token, idempotency_key=idempotency_key)


async def update_business_profile(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().put("/api/business/profile", json_body=payload, token=token, idempotency_key=idempotency_key)


async def publish_post(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().post("/api/posts", json_body=payload, token=token, idempotency_key=idempotency_key)


async def create_product(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().post("/api/products", json_body=payload, token=token, idempotency_key=idempotency_key)


async def create_community(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().post("/api/communities", json_body=payload, token=token, idempotency_key=idempotency_key)


async def forward_boncme_post(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().post("/api/bonc-me/share", json_body=payload, token=token, idempotency_key=idempotency_key)


async def create_support_ticket(payload: dict[str, Any], token: str | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
    return await get_bonc_client().post("/api/support/tickets", json_body=payload, token=token, idempotency_key=idempotency_key)


def build_boncme_deeplink(vendor_id: str, vendor_name: str, draft_intro: str) -> dict[str, str]:
    """BONC.me stays strictly human-to-human; AI only prepares a draft + deep-link."""
    return {
        "label": f"Continue in BONC.me ({vendor_name})",
        "route": f"/bonc-me/chat/{vendor_id}",
        "draft_message": draft_intro,
    }
