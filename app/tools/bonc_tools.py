from __future__ import annotations

from typing import Any

from app.tools.bonc_api_client import get_bonc_client


async def fetch_live_products(query: str, city: str | None = None, token: str | None = None) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {"PageNo": 1, "PageSize": 5, "SearchText": query}
    res = await get_bonc_client().post("/api/ProductsAndServices/getAllProducts", json_body=payload, token=token)
    if not res.get("ok") or not isinstance(res.get("data"), dict):
        return []
    raw_items = res["data"].get("Data") or res["data"].get("items") or []
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        pid = str(raw.get("Slug") or raw.get("slug") or raw.get("ProductsAndServicesId") or raw.get("id") or "")
        items.append({
            "id": pid,
            "title": raw.get("ProductsAndServicesName") or raw.get("title") or "BONC Product",
            "vendor_name": raw.get("BusinessName") or raw.get("vendor_name") or "",
            "city": raw.get("City") or raw.get("city") or (city or ""),
            "is_verified": (raw.get("BusinessStatus") == "Verified") if "BusinessStatus" in raw else bool(raw.get("is_verified", False)),
            "owner_user_id": str(raw.get("UserRowId") or ""),
            "image_url": raw.get("ProductImage") or raw.get("ImageUrl") or raw.get("image_url") or "",
        })
    return items


async def fetch_profile_completeness(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/UserProfile/GetMyCompleteness", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_user_credits(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/PaymentService/credit-token", token=token)
    if res.get("ok") and isinstance(res.get("data"), dict):
        return res["data"]
    return {"available": False, "note": "Live credit balance is temporarily unavailable. Please check /credits."}


async def fetch_available_campaigns(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/campaigns/summary", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_campaign_report(campaign_id: str, token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/campaigns/summary", token=token)
    if res.get("status") == 403:
        return {"forbidden": True}
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_boncme_unread(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/conversations", token=token)
    if res.get("status") == 403:
        return {"forbidden": True}
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_boncme_messages(since_iso: str, limit: int = 200, token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/Messages/inbox", token=token)
    if res.get("status") == 403:
        return {"forbidden": True}
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def search_connections(name: str, token: str | None = None) -> list[dict[str, Any]]:
    res = await get_bonc_client().get("/api/DiscoverConnections/search", params={"name": name, "pageNo": 1, "pageSize": 10}, token=token)
    if res.get("ok") and isinstance(res.get("data"), dict):
        items = res["data"].get("Data") or res["data"].get("items") or []
        return [i for i in items if isinstance(i, dict)]
    return []


async def fetch_notifications(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/Job/getMyNotifications", params={"pageNo": 1, "pageSize": 20}, token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_pending_connections(token: str | None = None, user_id: str | None = None) -> dict[str, Any]:
    if not user_id:
        return {}
    res = await get_bonc_client().get(f"/api/Connection/pending/{user_id}", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_recent_activity(token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/NetworkDashboard/stats", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_post_analytics(range_str: str = "30d", token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/NetworkDashboard/stats", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_top_post_analytics(range_str: str = "30d", token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/Post/getFollowStatsPost", token=token)
    return res.get("data") if res.get("ok") and isinstance(res.get("data"), dict) else {}


async def fetch_enquiry_analytics(range_str: str = "30d", token: str | None = None) -> dict[str, Any]:
    res = await get_bonc_client().get("/api/InquiriesService/getAllMyInquiriesCount", token=token)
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
        "type": "bonc_me",
        "label": f"Continue in BONC.me ({vendor_name})",
        "route": f"/bonc-me/chat/{vendor_id}",
        "draft_message": draft_intro,
    }
