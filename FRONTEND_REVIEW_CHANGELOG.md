# BONC AI Chatbot — 13-Point Frontend Review & Architecture Change Log

**Prepared for:** AI Senior Review / Sign-off  
**Branch:** `yashasvi` (Commits: `e9821cc`, `c6c4362`)  
**Principle Followed:** **Zero `.NET` Code Changes Architecture** — all fixes are handled inside the Python AI service, read-only SQL Server views (`dbo.vw_Chatbot*`), and `API_INTEGRATION_GUIDE.md`, with read-only `.NET` calls mapped directly to existing staging Swagger endpoints (`https://stageapi.boncnetwork.com/swagger/v1/swagger.json`).

---

## Executive Summary (13 Points Status)

| Category | Count | Details |
|---|---:|---|
| **Fully Resolved (AI Server + Docs + SQL)** | **11 / 13** | `#1`, `#3` *(SQL view updated; needs Qdrant resync)*, `#4` *(14 active communities verified; needs Qdrant resync)*, `#5`, `#6`, `#7`, `#8`, `#9`, `#11`, `#12`, `#13` |
| **Pending on `.NET` / DBA Data** | **2 / 13** | `#2` (`B2BProducts.Slug` is NULL/empty on all `2,532 / 2,532` rows), `#10` (`image_url` column name mapping in SQL views) |

---

## Detailed Point-by-Point Breakdown

### Broken Links (Urgent)

#### 1. Job cards: `/job/{slug}` returned 404 → send `/careers/job/{slug}`
* **Status:** **Fixed (AI Server)**
* **Changes Made:**
  * `app/db/sql_reader.py`: `_normalize_doc()` converts any `/job/...` route prefix to `/careers/job/...`.
  * `app/engine/pipeline.py`: `_default_route()` returns `f"/careers/job/{doc_id}"` and `_normalize_route()` rewrites `/job/` → `/careers/job/`.
  * `API_INTEGRATION_GUIDE.md`: Documented `/careers/job/{slug}` as the canonical job card route.

#### 2. Product cards: `/product/PRD...` showed "Product not found" → send product `Slug`
* **Status:** **AI & Live `.NET` Fixed; SQL Data Pending on `.NET`/DBA (`2,532 / 2,532` missing slugs)**
* **Root Cause Found in `RN_BoncNetwork_Staging`:**
  * Diagnostic SQL query on `dbo.B2BProducts` (`Status IN ('Publish', 'Published')`) returned:
    * `total_b2b_products = 2532`
    * `missing_slug_count = 2532`
  * Because `B2BProducts.Slug` is `NULL`/empty on 100% of rows, `dbo.vw_ChatbotProducts` falls back to `bp.UniqueId` (`PRD...`).
* **Changes Made:**
  * `app/tools/bonc_tools.py`: `fetch_live_products()` now calls `POST /api/ProductsAndServices/getAllProducts` (`{"PageNo": 1, "PageSize": 5, "SearchText": query}`) and prefers `Slug` / `slug` over `ProductsAndServicesId`.
* **Action Needed from `.NET` / DBA:**
  * Confirm whether `POST /api/ProductsAndServices/admin/backfillSlugs` (present in `.NET` Swagger) populates `B2BProducts.Slug`, or confirm the exact frontend route for `B2BProducts`.

#### 3. "Continue in BONC.me": `/bonc-me/chat/{id}` → send owner's `UserRowId`
* **Status:** **Fixed (AI Server + SQL Views Updated; Qdrant Resync on Redeploy)**
* **Changes Made:**
  * `app/db/sql_reader.py` & `app/rag/qdrant_store.py`: Added `owner_user_id` field to normalized SQL docs, `RetrievedDoc`, Qdrant payload, and `hybrid_search()`.
  * `app/engine/pipeline.py`: `build_boncme_deeplink()` now receives `docs[0].owner_user_id or docs[0].id`.
  * `app/tools/bonc_tools.py`: `fetch_live_products()` extracts `UserRowId` as `owner_user_id`.
  * **SQL Server (`RN_BoncNetwork_Staging`):** Executed `CREATE OR ALTER VIEW` on `dbo.vw_ChatbotVendors` and `dbo.vw_ChatbotProducts` to expose `CAST(c.UserRowId AS nvarchar(64)) AS owner_user_id`.

#### 4. Community route confirmation & empty test search
* **Status:** **Confirmed & Verified (SQL View Updated; Qdrant Resync on Redeploy)**
* **Findings & Changes:**
  * Route format is `/community/{slug}` (fallback `/community/{id}`).
  * Verified `dbo.Groups` in `RN_BoncNetwork_Staging`: **`active_communities = 14`** (`ISNULL(IsDeleted, 0) = 0`).
  * Updated `dbo.vw_ChatbotCommunities` in `RN_BoncNetwork_Staging` and `scripts/sql_setup_all.sql` with `ISNULL(IsDeleted, 0) = 0` and `/community/{Slug}` fallback.
  * `API_INTEGRATION_GUIDE.md`: Documented `/community/{slug}` route.

---

### Missing from the Guide (Clarifications & Schema Additions)

#### 5. Full list of `intent`, `doc_type`, and `card.type`
* **Status:** **Documented in `API_INTEGRATION_GUIDE.md`**
* **Values:**
  * `doc_type`: `"job"`, `"article"`, `"vendor"`, `"product"`, `"community"`, or `null`.
  * `card.type`: `"job"`, `"article"`, `"vendor"`, `"product"`, `"community"`.
  * `intent`: All active router, HITL action, media, fallback, and guardrail intents documented in Section 7 of `API_INTEGRATION_GUIDE.md`.

#### 6. All `actions[].type` values + routes for "Quick Quote" and "Edit Profile"
* **Status:** **Fixed in Code & Documented**
* **Changes Made:**
  * `app/tools/bonc_tools.py`: Added `"type": "bonc_me"` to `build_boncme_deeplink()`.
  * `app/engine/pipeline.py`: Added `"type"` to every `actions[]` item (`"deeplink"`, `"bonc_me"`, `"upload_resume"`, `"auth"`).
  * Routes confirmed: Quick Quote → `/quick-quote` (`type: "deeplink"`), Edit Profile → `/profile/edit` (`type: "deeplink"`).

#### 7. `confirm-action` payload shapes & success `data`
* **Status:** **Documented (`API_INTEGRATION_GUIDE.md`); `.NET` Write Calls Kept on Hold**
* **Details:**
  * Documented exact `payload` shapes for all 7 allowlisted actions (`create_rfq`, `update_profile`, `publish_post`, `create_product`, `create_group`, `forward_post`, `create_support_ticket`) and success envelope `{"ok": true, "status": 200, "data": <dotnet_response>}`.
  * **Architectural Note:** `.NET` write endpoints are intentionally kept on hold for Phase 2/3 DTO alignment; deep-links handle user submissions safely without `.NET` changes.

#### 8. Shape of `history` `messages[]`
* **Status:** **Documented (`API_INTEGRATION_GUIDE.md`)**
* **Shape:** `[{"role": "user" | "assistant", "content": "..."}]` (last 8 turns / 16 messages).

#### 9. Is `reply` Markdown or plain text?
* **Status:** **Documented (`API_INTEGRATION_GUIDE.md`)**
* **Answer:** Always **Markdown** (headings, bold, lists, tables).

#### 10. Can cards include an image / thumbnail URL?
* **Status:** **AI Schema Ready; SQL Image Column Mapping Pending**
* **Changes Made:**
  * Added `image_url: str | None` to `RetrievedDoc` (`app/rag/qdrant_store.py`), `_sql_dict_to_doc` & `_build_cards` (`app/engine/pipeline.py`), `sql_reader.py`, and `bonc_tools.py`.
  * Added `CAST(NULL AS nvarchar(500)) AS image_url` placeholder in `dbo.vw_ChatbotVendors` and `dbo.vw_ChatbotProducts` so the schema is non-breaking until DBA maps the exact thumbnail/logo columns.

---

### Login, Sessions & Rate Limiting

#### 11. Bearer token & expired JWT behavior
* **Status:** **Documented (`API_INTEGRATION_GUIDE.md`)**
* **Behavior:** Uses existing BONC login JWT (`Authorization: Bearer <token>`). When `REQUIRE_AUTH=false` (current staging default), an expired/invalid JWT falls back to guest mode (`user_id = None`, no `401`). When `REQUIRE_AUTH=true`, protected intents return `"type": "auth"` (`/login`) and `/confirm-action` + `/resume/analyze` return `401`.

#### 12. Session history retention & list/delete endpoints
* **Status:** **Documented (`API_INTEGRATION_GUIDE.md`)**
* **Behavior:** Stored in Redis/memory for **1 hour (`3600s`)**, max **8 turns (`16` messages)**. No list-sessions or delete-session endpoints exist yet (`GET /api/ai/chat/history/{session_id}` only).

#### 13. Rate limit scope & `Retry-After` header
* **Status:** **Fixed & Documented (`app/api/deps.py`, `API_INTEGRATION_GUIDE.md`)**
* **Behavior:** Tracked per `Authorization` header (first 48 chars) when signed in, or per client IP for guests (`30/min` default). HTTP `429` now includes **`Retry-After: 60`**.

---

## Bonus: `.NET` Staging Swagger Read-Only Alignment (`c6c4362`)

Audited `https://stageapi.boncnetwork.com/swagger/v1/swagger.json` (**742 paths / 782 endpoints**) and mapped `app/tools/bonc_tools.py` + `app/engine/pipeline.py` to real `.NET` endpoints **with zero `.NET` changes**:

| Function (`app/tools/bonc_tools.py`) | Mapped `.NET` Swagger Endpoint |
|---|---|
| `fetch_live_products` | `POST /api/ProductsAndServices/getAllProducts` |
| `fetch_profile_completeness` | `GET /api/UserProfile/GetMyCompleteness` |
| `fetch_user_credits` | `GET /api/PaymentService/credit-token` |
| `fetch_available_campaigns` / `fetch_campaign_report` | `GET /api/campaigns/summary` |
| `fetch_boncme_unread` / `fetch_boncme_messages` | `GET /api/conversations` & `GET /api/Messages/inbox` |
| `search_connections` / `fetch_pending_connections` | `GET /api/DiscoverConnections/search` & `GET /api/Connection/pending/{userId}` |
| `fetch_notifications` | `GET /api/Job/getMyNotifications` |
| `fetch_recent_activity` / `fetch_post_analytics` | `GET /api/NetworkDashboard/stats` |
| `fetch_top_post_analytics` | `GET /api/Post/getFollowStatsPost` |
| `fetch_enquiry_analytics` | `GET /api/InquiriesService/getAllMyInquiriesCount` |

---

## Verification Performed

* `TestClient` suite (`ALL_VERIFICATION_CHECKS_PASSED`): Verified `/careers/job/` route normalization, `image_url` and `owner_user_id` propagation, `actions[].type` values, and HTTP `429` with `Retry-After: 60`.
* `bonc_tools.py` mapping test (`BONC_TOOLS_MAPPING_VERIFIED`): Verified `fetch_live_products` normalization (`Slug`, `UserRowId`, `BusinessStatus`) and `/health` `200 OK`.
* SQL Server (`RN_BoncNetwork_Staging`): Ran diagnostic checks and applied updated `dbo.vw_ChatbotVendors`, `dbo.vw_ChatbotProducts`, `dbo.vw_ChatbotCommunities`, and `GRANT SELECT` to `bonc_ai_reader`.
