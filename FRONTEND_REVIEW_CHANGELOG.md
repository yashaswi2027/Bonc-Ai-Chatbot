# BONC AI Chatbot — 13-Point Frontend Review Changelog (Before vs After)

**Prepared for:** AI Senior Review & Sign-off  
**Branch:** `yashasvi` (Commits: `e9821cc`, `c6c4362`)  
**Rule Followed:** **Zero `.NET` Backend Code Changes** — all fixes are done in Python AI Server, SQL Server read-only views (`dbo.vw_Chatbot*`), and `API_INTEGRATION_GUIDE.md`.

---

## 1. Job Cards Route (`/job/{slug}` → `/careers/job/{slug}`)
* **Pehle kya tha:**
  * `app/engine/pipeline.py` (`_default_route`) aur SQL view `/job/{id}` bhej rahe the, jo frontend par `404` de raha tha.
* **Abhi kya kiya hai:**
  * `app/db/sql_reader.py` (`_normalize_doc`) mein `/job/...` prefix ko `/careers/job/...` mein convert kiya.
  * `app/engine/pipeline.py` mein `_default_route()` aur `_normalize_route()` add kiya jo kisi bhi job route ko `/careers/job/{slug|id}` mein normalize karta hai.
  * `API_INTEGRATION_GUIDE.md` mein `/careers/job/{slug}` update kiya.
* **Status:** **Done (AI Server + Docs)**

---

## 2. Product Cards Route (`/product/PRD...` → `/product/{slug}`)
* **Pehle kya tha:**
  * Product cards mein `/product/PRD...` aa raha tha aur frontend *"Product not found"* dikha raha tha.
* **Root Cause (SQL Check):**
  * `RN_BoncNetwork_Staging` par query chalane par mila ki `dbo.B2BProducts` ke **`2,532 / 2,532` (100%)** rows mein `Slug` column `NULL`/empty hai, isliye `dbo.vw_ChatbotProducts` fallback mein `UniqueId` (`PRD...`) emit kar raha tha.
* **Abhi kya kiya hai:**
  * `app/tools/bonc_tools.py` (`fetch_live_products`) ko `.NET` ke real endpoint `POST /api/ProductsAndServices/getAllProducts` par map kiya aur `Slug` / `slug` ko priority di (fallback `ProductsAndServicesId`).
  * `API_INTEGRATION_GUIDE.md` mein `/product/{slug}` + `B2BProducts.Slug` dependency note ki.
* **Pending (`.NET` / DBA):**
  * `.NET` team ko confirm karna hai ki `POST /api/ProductsAndServices/admin/backfillSlugs` `B2BProducts.Slug` backfill karega ya `B2BProducts` ka frontend route alag hai.

---

## 3. "Continue in BONC.me" (`/bonc-me/chat/{id}` → owner's `UserRowId`)
* **Pehle kya tha:**
  * `build_boncme_deeplink()` vendor/product ki apni `id` bhej raha tha (`/bonc-me/chat/{vendor_id}`), jo frontend par exist nahi karta kyunki frontend ko company owner ka `UserRowId` chahiye.
* **Abhi kya kiya hai:**
  * `app/db/sql_reader.py` & `app/rag/qdrant_store.py`: `owner_user_id` field add kiya (`RetrievedDoc`, Qdrant payload, aur `hybrid_search()`).
  * `app/engine/pipeline.py`: `build_boncme_deeplink(vendor_id=docs[0].owner_user_id or docs[0].id, ...)` update kiya.
  * `app/tools/bonc_tools.py`: `fetch_live_products()` mein `.NET` response ka `UserRowId` → `owner_user_id` extract kiya.
  * **SQL Server (`RN_BoncNetwork_Staging`):** `dbo.vw_ChatbotVendors` aur `dbo.vw_ChatbotProducts` views update karke `CAST(c.UserRowId AS nvarchar(64)) AS owner_user_id` add kiya.
* **Status:** **Done (AI Server + SQL Views Updated; Qdrant server redeploy par auto-sync hoga)**

---

## 4. Community Route Confirmation & Empty Test Search
* **Pehle kya tha:**
  * Frontend ko community card route format confirm nahi tha aur test search mein community cards nahi aaye the.
* **Abhi kya kiya hai:**
  * Route format confirm kiya: **`/community/{slug}`** (fallback `/community/{id}`).
  * `RN_BoncNetwork_Staging` par `dbo.Groups` check kiya: **`active_communities = 14`** (`ISNULL(IsDeleted, 0) = 0`).
  * `dbo.vw_ChatbotCommunities` ko `RN_BoncNetwork_Staging` aur `scripts/sql_setup_all.sql` mein update kiya (`ISNULL(IsDeleted, 0) = 0` + `/community/{Slug}`).
  * `API_INTEGRATION_GUIDE.md` mein route document kiya.
* **Status:** **Done (SQL View Updated; Qdrant server redeploy par auto-sync hoga)**

---

## 5. Full List of Values: `intent`, `doc_type`, and `card.type`
* **Pehle kya tha:**
  * Guide mein sirf 1–2 example values the; frontend ko poori list nahi pata thi.
* **Abhi kya kiya hai:**
  * `API_INTEGRATION_GUIDE.md` (Section 7) mein **saari categories aur values** add kar di hain:
  * **`doc_type` values:** `"job"`, `"article"`, `"vendor"`, `"product"`, `"community"`, `null`.
  * **`card.type` values:** `"job"`, `"article"`, `"vendor"`, `"product"`, `"community"` (businesses `"vendor"` ke naam se aate hain).
  * **`intent` values (by category):**
    * *Search / Compare / Recommend:* `"search"`, `"count"`, `"compare_entity"`, `"compare_concept"`, `"recommend"`
    * *Content / Career / Media:* `"content_create"`, `"profile_completeness"`, `"profile_bio"`, `"career_roadmap"`, `"resume_help"`, `"media_qa"`
    * *Account / BONC.me / Analytics / Help:* `"icp_customers"`, `"boncme_unread"`, `"boncme_summary"`, `"boncme_forward"`, `"campaigns_available"`, `"campaign_report"`, `"credits_balance"`, `"notifications"`, `"pending_connections"`, `"recent_activity"`, `"analytics_posts"`, `"analytics_enquiries"`, `"help_faq"`
    * *HITL Actions:* `"action_rfq"`, `"action_profile"`, `"action_publish_post"`, `"action_create_product"`, `"action_create_group"`, `"action_support_ticket"`
    * *System / Guardrails:* `"general"`, `"cached"`, `"input_too_long"`, `"empty_or_emoji"`, `"prompt_injection_or_privacy"`, `"destructive_action_blocked"`, `"bulk_scraping_blocked"`, `"off_topic"`
* **Status:** **Done (Docs)**

---

## 6. All `actions[].type` Values & All Action Routes (incl. Quick Quote & Edit Profile)
* **Pehle kya tha:**
  * Sirf `upload_resume` mein `"type"` field tha; baaki sab actions (`Open Quick Quote`, `Edit Profile`, `Continue in BONC.me`, `Sign In to BONC`, etc.) mein `"type"` key missing thi aur saare routes ek jagah listed nahi the.
* **Abhi kya kiya hai:**
  * `app/tools/bonc_tools.py`: `build_boncme_deeplink()` mein `"type": "bonc_me"` add kiya.
  * `app/engine/pipeline.py`: Har `actions[]` item mein `"type"` add kiya. Ab **4 action types** hain:
    1. `"deeplink"` — standard in-app navigation:
       * **Quick Quote:** `{"type": "deeplink", "label": "Open Quick Quote", "route": "/quick-quote"}`
       * **Edit Profile:** `{"type": "deeplink", "label": "Edit Profile", "route": "/profile/edit"}`
       * **Product Images:** `/products/new`
       * **Support Center:** `/support`
       * **Create Post:** `/posts/new`
       * **BONC.me Inbox:** `/bonc-me`
       * **Credits & Campaigns:** `/credits`, `/campaigns`
       * **Notifications & Connections:** `/notifications`, `/connections`
    2. `"bonc_me"` — BONC.me direct chat (`/bonc-me/chat/{owner_user_id}` + `draft_message`)
    3. `"upload_resume"` — file picker trigger (`/api/ai/resume/analyze`)
    4. `"auth"` — sign-in prompt (`/login`, jab `REQUIRE_AUTH=true` ho)
  * `API_INTEGRATION_GUIDE.md` mein saare 4 types aur unke exact routes list kiye.
* **Status:** **Done (AI Server + Docs)**

---

## 7. `confirm-action` Payload Shapes & Success `data` (All 7 Types)
* **Pehle kya tha:**
  * Guide mein sirf `create_rfq` ka example tha; baaki 6 `action_type` ke payload shapes aur success `data` ka format nahi tha.
* **Abhi kya kiya hai:**
  * `API_INTEGRATION_GUIDE.md` (Section 7) mein **saare 7 `action_type` ke exact `payload` shapes** aur response format `{"ok": true, "status": 200, "data": <json_from_dotnet>}` document kiye:
    1. `create_rfq` → `{"requirement": str, "topic": str, "quantity": "Standard"}`
    2. `update_profile` → `{"bio_note": str}`
    3. `publish_post` → `{"title": str, "body": str, "visibility": "Public"}`
    4. `create_product` → `{"name": str, "description": str, "price": "Price on Request"}`
    5. `create_group` → `{"name": str, "description": str, "visibility": "Public"}`
    6. `forward_post` → `{"post_id": str, "target": str}`
    7. `create_support_ticket` → `{"issue_category": "Account/Support", "description": str, "priority": "normal" | "high"}`
  * **Architectural Note:** `.NET` write endpoints abhi intentional HOLD par hain (bina `.NET` changes ke); frontend deep-link buttons (`/quick-quote`, `/profile/edit`, etc.) already active hain.
* **Status:** **Done (Docs)**

---

## 8. History `messages[]` Item Shape
* **Pehle kya tha:**
  * Guide mein `messages: [...]` likha tha, item ke fields nahi the.
* **Abhi kya kiya hai:**
  * `API_INTEGRATION_GUIDE.md` (Section 6) mein exact shape add kiya:
    `[{"role": "user" | "assistant", "content": "..."}]`
* **Status:** **Done (Docs)**

---

## 9. `reply` Format (Markdown vs Plain Text)
* **Pehle kya tha:**
  * Guide mein explicitly mention nahi tha ki `reply` / `token.text` kaise render karna hai.
* **Abhi kya kiya hai:**
  * `API_INTEGRATION_GUIDE.md` (Section 7) mein confirm kiya: `reply` aur `token.text` **Markdown** mein aate hain (headings, `**bold**`, lists, tables) — frontend ko Markdown renderer use karna chahiye.
* **Status:** **Done (Docs)**

---

## 10. Card Image / Thumbnail URL (`image_url`)
* **Pehle kya tha:**
  * Card object mein image URL ke liye koi field hi nahi tha.
* **Abhi kya kiya hai:**
  * `app/rag/qdrant_store.py`, `app/db/sql_reader.py`, `app/engine/pipeline.py`, aur `app/tools/bonc_tools.py`: Har card mein `"image_url": <string | null>` field add kiya.
  * **SQL Server:** `dbo.vw_ChatbotVendors` aur `dbo.vw_ChatbotProducts` mein `CAST(NULL AS nvarchar(500)) AS image_url` placeholder add kiya taaki schema ready rahe.
  * `API_INTEGRATION_GUIDE.md` mein `card.image_url` (`string | null`) document kiya.
* **Pending (DBA):**
  * Jab DBA `Company` / `ProductsAndServices` ka exact image/logo column name views mein map karega, tab real image URLs aane lagenge (abhi `null` aata hai).

---

## 11. Bearer Token & Expired JWT Behavior
* **Pehle kya tha:**
  * Frontend ko clear nahi tha ki kaunsa token bhejna hai aur expire hone par `401` aayega ya nahi.
* **Abhi kya kiya hai:**
  * `API_INTEGRATION_GUIDE.md` (Overview & Section 7) mein clarify kiya:
    * Existing **BONC login JWT** hi `Authorization: Bearer <token>` mein bhejna hai.
    * Jab `REQUIRE_AUTH=false` (current staging default) ho, toh expired/invalid JWT par **`401` nahi aata**, request guest mode (`user_id = None`) mein chalti hai.
    * Jab `REQUIRE_AUTH=true` ho, toh protected intents `"type": "auth"` (`/login`) action card dete hain, aur `/confirm-action` + `/resume/analyze` `401` return karte hain.
* **Status:** **Done (Docs)**

---

## 12. Session History Retention & List/Delete Past Sessions
* **Pehle kya tha:**
  * Retention time aur list/delete API availability documented nahi thi.
* **Abhi kya kiya hai:**
  * `API_INTEGRATION_GUIDE.md` (Section 6) mein add kiya:
    * History & session state Redis/memory mein **1 hour (`3600` seconds)** tak, max **8 turns (`16` messages)** save rehti hai.
    * Abhi **list-sessions** ya **delete-session** endpoint nahi hai (sirf `GET /api/ai/chat/history/{session_id}` hai).
* **Status:** **Done (Docs)**

---

## 13. Rate Limit Scope (Per User vs Per IP) & `Retry-After` Header
* **Pehle kya tha:**
  * `app/api/deps.py` mein `429` par `Retry-After` header nahi tha, aur guide mein rate-limit scope clear nahi tha.
* **Abhi kya kiya hai:**
  * `app/api/deps.py`: `429 Too Many Requests` response par `headers={"Retry-After": "60"}` add kiya.
  * `API_INTEGRATION_GUIDE.md` (Section 2): Document kiya ki rate limit (`30/min` default) signed-in user ke liye **per `Authorization` header** (first 48 chars) aur guest ke liye **per client IP** count hota hai, aur `429` par `Retry-After: 60` aata hai.
* **Status:** **Done (AI Server + Docs)**

---

## Bonus: `.NET` Staging Swagger Read-Only Mapping (`c6c4362`)
* **Pehle kya tha:** `app/tools/bonc_tools.py` mein guessed URLs (`/api/products/search`, `/api/profile/completeness`, `/api/user/credits`, etc.) the jo staging `.NET` Swagger par exist nahi karte the.
* **Abhi kya kiya hai:** `https://stageapi.boncnetwork.com/swagger/v1/swagger.json` ke real endpoints se saare read-only calls map kar diye:
  * `POST /api/ProductsAndServices/getAllProducts`
  * `GET /api/UserProfile/GetMyCompleteness`
  * `GET /api/PaymentService/credit-token`
  * `GET /api/campaigns/summary`
  * `GET /api/conversations` & `GET /api/Messages/inbox`
  * `GET /api/DiscoverConnections/search` & `GET /api/Connection/pending/{userId}`
  * `GET /api/Job/getMyNotifications`
  * `GET /api/NetworkDashboard/stats`, `GET /api/Post/getFollowStatsPost`, `GET /api/InquiriesService/getAllMyInquiriesCount`

---

## Verification Summary
* `TestClient` suite (`ALL_VERIFICATION_CHECKS_PASSED`): `/careers/job/` normalization, `image_url`, `owner_user_id`, `actions[].type`, aur `429` `Retry-After: 60` verified.
* `bonc_tools.py` unit test (`BONC_TOOLS_MAPPING_VERIFIED`): `fetch_live_products` normalization aur `/health` `200 OK` verified.
* SQL Server (`RN_BoncNetwork_Staging`): `dbo.vw_ChatbotVendors`, `dbo.vw_ChatbotProducts`, `dbo.vw_ChatbotCommunities`, aur `bonc_ai_reader` grants executed.
