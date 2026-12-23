# BONC AI Chatbot — 13-Point Frontend Review Changelog (Before vs After)

**Prepared for:** AI Senior Review & Sign-off  
**Branch:** `yashasvi` (Commits: `e9821cc`, `c6c4362`)  
**Architecture Principle:** **Zero `.NET` Backend Code Changes** — all fixes are implemented inside the Python AI Service, read-only SQL Server views (`dbo.vw_Chatbot*`), and `API_INTEGRATION_GUIDE.md`.

---

## 1. Job Cards Route (`/job/{slug}` → `/careers/job/{slug}`)
* **Before:**
  * `app/engine/pipeline.py` (`_default_route`) and the SQL view emitted `/job/{id}`, which resulted in a `404` on the frontend.
* **After:**
  * `app/db/sql_reader.py`: Updated `_normalize_doc()` to rewrite any `/job/...` route prefix to `/careers/job/...`.
  * `app/engine/pipeline.py`: Updated `_default_route()` to return `f"/careers/job/{doc_id}"` and added `_normalize_route()` to normalize all job routes to `/careers/job/{slug|id}`.
  * `API_INTEGRATION_GUIDE.md`: Updated the documented job card route to `/careers/job/{slug}`.
* **Status:** **Done (AI Server + Docs)**

---

## 2. Product Cards Route (`/product/PRD...` → `/product/{slug}`)
* **Before:**
  * Product cards emitted `/product/PRD...`, causing the frontend to display *"Product not found"*.
* **Root Cause Identified (SQL Check):**
  * Diagnostic query on `RN_BoncNetwork_Staging` (`dbo.B2BProducts` where `Status IN ('Publish', 'Published')`) showed:
    * `total_b2b_products = 2532`
    * `missing_slug_count = 2532`
  * Because `B2BProducts.Slug` is `NULL`/empty on 100% of rows, `dbo.vw_ChatbotProducts` falls back to `bp.UniqueId` (`PRD...`).
* **After:**
  * `app/tools/bonc_tools.py`: Updated `fetch_live_products()` to call `.NET`'s `POST /api/ProductsAndServices/getAllProducts` (`{"PageNo": 1, "PageSize": 5, "SearchText": query}`) and prioritize `Slug` / `slug` over `ProductsAndServicesId`.
  * `API_INTEGRATION_GUIDE.md`: Documented `/product/{slug}` along with the `B2BProducts.Slug` dependency.
* **Pending (`.NET` / DBA):**
  * `.NET` / DBA team needs to confirm whether `POST /api/ProductsAndServices/admin/backfillSlugs` (available in `.NET` Swagger) should be run to populate `B2BProducts.Slug`, or confirm if `B2BProducts` uses a different frontend route.

---

## 3. "Continue in BONC.me" (`/bonc-me/chat/{id}` → Owner's `UserRowId`)
* **Before:**
  * `build_boncme_deeplink()` sent the vendor/product entity ID (`/bonc-me/chat/{vendor_id}`), which does not exist on the frontend because the route expects the business owner's `UserRowId`.
* **After:**
  * `app/db/sql_reader.py` & `app/rag/qdrant_store.py`: Added `owner_user_id` to normalized SQL documents, `RetrievedDoc`, Qdrant payload, and `hybrid_search()`.
  * `app/engine/pipeline.py`: Updated `build_boncme_deeplink(vendor_id=docs[0].owner_user_id or docs[0].id, ...)`.
  * `app/tools/bonc_tools.py`: Updated `fetch_live_products()` to extract `UserRowId` as `owner_user_id`.
  * **SQL Server (`RN_BoncNetwork_Staging`):** Executed `CREATE OR ALTER VIEW` on `dbo.vw_ChatbotVendors` and `dbo.vw_ChatbotProducts` to expose `CAST(c.UserRowId AS nvarchar(64)) AS owner_user_id`.
* **Status:** **Done (AI Server + SQL Views Updated; Qdrant auto-syncs on server redeploy)**

---

## 4. Community Route Confirmation & Empty Test Search
* **Before:**
  * Frontend needed confirmation on the community card route format, and their test search returned no community cards.
* **After:**
  * Confirmed route format: **`/community/{slug}`** (fallback `/community/{id}`).
  * Verified `dbo.Groups` in `RN_BoncNetwork_Staging`: **`active_communities = 14`** (`ISNULL(IsDeleted, 0) = 0`).
  * Updated `dbo.vw_ChatbotCommunities` in `RN_BoncNetwork_Staging` and `scripts/sql_setup_all.sql` to filter `ISNULL(IsDeleted, 0) = 0` and use `/community/{Slug}` with ID fallback.
  * Documented `/community/{slug}` in `API_INTEGRATION_GUIDE.md`.
* **Status:** **Done (SQL View Updated; Qdrant auto-syncs on server redeploy)**

---

## 5. Full List of Values: `intent`, `doc_type`, and `card.type`
* **Before:**
  * The guide only included a few example values rather than the complete enumeration.
* **After:**
  * Added the full reference list in `API_INTEGRATION_GUIDE.md` (Section 7):
  * **`doc_type` values:** `"job"`, `"article"`, `"vendor"`, `"product"`, `"community"`, `null`.
  * **`card.type` values:** `"job"`, `"article"`, `"vendor"`, `"product"`, `"community"` (businesses are returned as `"vendor"`).
  * **`intent` values (grouped by category):**
    * *Search / Compare / Recommend:* `"search"`, `"count"`, `"compare_entity"`, `"compare_concept"`, `"recommend"`
    * *Content / Career / Media:* `"content_create"`, `"profile_completeness"`, `"profile_bio"`, `"career_roadmap"`, `"resume_help"`, `"media_qa"`
    * *Account / BONC.me / Analytics / Help:* `"icp_customers"`, `"boncme_unread"`, `"boncme_summary"`, `"boncme_forward"`, `"campaigns_available"`, `"campaign_report"`, `"credits_balance"`, `"notifications"`, `"pending_connections"`, `"recent_activity"`, `"analytics_posts"`, `"analytics_enquiries"`, `"help_faq"`
    * *HITL Actions:* `"action_rfq"`, `"action_profile"`, `"action_publish_post"`, `"action_create_product"`, `"action_create_group"`, `"action_support_ticket"`
    * *System / Guardrails:* `"general"`, `"cached"`, `"input_too_long"`, `"empty_or_emoji"`, `"prompt_injection_or_privacy"`, `"destructive_action_blocked"`, `"bulk_scraping_blocked"`, `"off_topic"`
* **Status:** **Done (Docs)**

---

## 6. All `actions[].type` Values & Action Routes (incl. Quick Quote & Edit Profile)
* **Before:**
  * Only `upload_resume` had a `"type"` field; all other actions (`Open Quick Quote`, `Edit Profile`, `Continue in BONC.me`, `Sign In to BONC`, etc.) omitted `"type"`, and routes were not listed together.
* **After:**
  * `app/tools/bonc_tools.py`: Added `"type": "bonc_me"` to `build_boncme_deeplink()`.
  * `app/engine/pipeline.py`: Added `"type"` to every `actions[]` object. There are now **4 action types**:
    1. `"deeplink"` — standard in-app navigation:
       * **Quick Quote:** `{"type": "deeplink", "label": "Open Quick Quote", "route": "/quick-quote"}`
       * **Edit Profile:** `{"type": "deeplink", "label": "Edit Profile", "route": "/profile/edit"}`
       * **Product Images:** `/products/new`
       * **Support Center:** `/support`
       * **Create Post:** `/posts/new`
       * **BONC.me Inbox:** `/bonc-me`
       * **Credits & Campaigns:** `/credits`, `/campaigns`
       * **Notifications & Connections:** `/notifications`, `/connections`
    2. `"bonc_me"` — BONC.me direct chat (`/bonc-me/chat/{owner_user_id}` with `draft_message`)
    3. `"upload_resume"` — opens file picker (`/api/ai/resume/analyze`)
    4. `"auth"` — sign-in prompt (`/login`, when `REQUIRE_AUTH=true`)
  * Documented all 4 types and routes in `API_INTEGRATION_GUIDE.md`.
* **Status:** **Done (AI Server + Docs)**

---

## 7. `confirm-action` Payload Shapes & Success `data` (All 7 Types)
* **Before:**
  * The guide only showed an example for `create_rfq`; payload shapes and success `data` for the remaining 6 action types were missing.
* **After:**
  * Documented all 7 allowlisted `action_type` payload shapes and the success response envelope `{"ok": true, "status": 200, "data": <json_from_dotnet>}` in `API_INTEGRATION_GUIDE.md` (Section 7):
    1. `create_rfq` → `{"requirement": str, "topic": str, "quantity": "Standard"}`
    2. `update_profile` → `{"bio_note": str}`
    3. `publish_post` → `{"title": str, "body": str, "visibility": "Public"}`
    4. `create_product` → `{"name": str, "description": str, "price": "Price on Request"}`
    5. `create_group` → `{"name": str, "description": str, "visibility": "Public"}`
    6. `forward_post` → `{"post_id": str, "target": str}`
    7. `create_support_ticket` → `{"issue_category": "Account/Support", "description": str, "priority": "normal" | "high"}`
  * **Architectural Note:** `.NET` write endpoints remain intentionally on hold (zero `.NET` changes); existing deep-link actions (`/quick-quote`, `/profile/edit`, etc.) are already live.
* **Status:** **Done (Docs)**

---

## 8. History `messages[]` Item Shape
* **Before:**
  * The guide only showed `messages: [...]` without the item schema.
* **After:**
  * Documented the exact shape in `API_INTEGRATION_GUIDE.md` (Section 6):
    `[{"role": "user" | "assistant", "content": "..."}]`
* **Status:** **Done (Docs)**

---

## 9. `reply` Format (Markdown vs Plain Text)
* **Before:**
  * The guide did not explicitly specify whether `reply` / `token.text` is Markdown or plain text.
* **After:**
  * Confirmed in `API_INTEGRATION_GUIDE.md` (Section 7): `reply` and `token.text` are always **Markdown** (headings, `**bold**`, bullet lists, tables) and should be rendered with a Markdown component.
* **Status:** **Done (Docs)**

---

## 10. Card Image / Thumbnail URL (`image_url`)
* **Before:**
  * Card objects had no field for an image or thumbnail URL.
* **After:**
  * `app/rag/qdrant_store.py`, `app/db/sql_reader.py`, `app/engine/pipeline.py`, and `app/tools/bonc_tools.py`: Added `"image_url": <string | null>` to every card object.
  * **SQL Server:** Added `CAST(NULL AS nvarchar(500)) AS image_url` placeholder in `dbo.vw_ChatbotVendors` and `dbo.vw_ChatbotProducts` so the schema is ready without breaking existing views.
  * Documented `card.image_url` (`string | null`) in `API_INTEGRATION_GUIDE.md`.
* **Pending (DBA):**
  * Once DBA maps the exact product thumbnail / company logo column names in the SQL views, real image URLs will populate automatically (currently returns `null`).

---

## 11. Bearer Token & Expired JWT Behavior
* **Before:**
  * Frontend needed confirmation on which token to send and what happens when it expires.
* **After:**
  * Clarified in `API_INTEGRATION_GUIDE.md` (Overview & Section 7):
    * Send the existing **BONC login JWT** in `Authorization: Bearer <token>`.
    * When `REQUIRE_AUTH=false` (current staging default), an expired/invalid JWT does **not** return `401` — the request falls back to guest mode (`user_id = None`).
    * When `REQUIRE_AUTH=true`, protected intents return `"type": "auth"` (`/login`), and `/confirm-action` + `/resume/analyze` return `401`.
* **Status:** **Done (Docs)**

---

## 12. Session History Retention & List/Delete Past Sessions
* **Before:**
  * Retention TTL and availability of list/delete session endpoints were not documented.
* **After:**
  * Documented in `API_INTEGRATION_GUIDE.md` (Section 6):
    * Session history and state are stored in Redis/memory for **1 hour (`3600` seconds)**, keeping up to **8 turns (`16` messages)**.
    * There are currently **no** list-sessions or delete-session endpoints (only `GET /api/ai/chat/history/{session_id}`).
* **Status:** **Done (Docs)**

---

## 13. Rate Limit Scope (Per User vs Per IP) & `Retry-After` Header
* **Before:**
  * `app/api/deps.py` did not include a `Retry-After` header on HTTP `429`, and the rate-limit key scope was not documented.
* **After:**
  * `app/api/deps.py`: Added `headers={"Retry-After": "60"}` on HTTP `429 Too Many Requests`.
  * `API_INTEGRATION_GUIDE.md` (Section 2): Documented that rate limiting (`30/min` default) is tracked **per `Authorization` header** (first 48 chars) for signed-in users and **per client IP** for guests, and returns `Retry-After: 60`.
* **Status:** **Done (AI Server + Docs)**

---

## Bonus: `.NET` Staging Swagger Read-Only Alignment (`c6c4362`)
* **Before:** `app/tools/bonc_tools.py` used guessed URLs (`/api/products/search`, `/api/profile/completeness`, `/api/user/credits`, etc.) that did not match the staging `.NET` Swagger.
* **After:** Audited `https://stageapi.boncnetwork.com/swagger/v1/swagger.json` (**742 paths / 782 endpoints**) and mapped all read-only integrations to real `.NET` endpoints **with zero `.NET` changes**:
  * `fetch_live_products` → `POST /api/ProductsAndServices/getAllProducts`
  * `fetch_profile_completeness` → `GET /api/UserProfile/GetMyCompleteness`
  * `fetch_user_credits` → `GET /api/PaymentService/credit-token`
  * `fetch_available_campaigns` / `fetch_campaign_report` → `GET /api/campaigns/summary`
  * `fetch_boncme_unread` / `fetch_boncme_messages` → `GET /api/conversations` & `GET /api/Messages/inbox`
  * `search_connections` / `fetch_pending_connections` → `GET /api/DiscoverConnections/search` & `GET /api/Connection/pending/{userId}`
  * `fetch_notifications` → `GET /api/Job/getMyNotifications`
  * `fetch_recent_activity` / `fetch_post_analytics` → `GET /api/NetworkDashboard/stats`
  * `fetch_top_post_analytics` → `GET /api/Post/getFollowStatsPost`
  * `fetch_enquiry_analytics` → `GET /api/InquiriesService/getAllMyInquiriesCount`

---

## Verification Summary
* `TestClient` suite (`ALL_VERIFICATION_CHECKS_PASSED`): Verified `/careers/job/` route normalization, `image_url`, `owner_user_id`, `actions[].type`, and HTTP `429` with `Retry-After: 60`.
* `bonc_tools.py` mapping test (`BONC_TOOLS_MAPPING_VERIFIED`): Verified `fetch_live_products` normalization and `/health` `200 OK`.
* SQL Server (`RN_BoncNetwork_Staging`): Executed diagnostic checks and updated `dbo.vw_ChatbotVendors`, `dbo.vw_ChatbotProducts`, `dbo.vw_ChatbotCommunities`, and `GRANT SELECT` permissions for `bonc_ai_reader`.
