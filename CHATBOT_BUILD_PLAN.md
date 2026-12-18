# BONC AI Chatbot — Developer Build-Up Plan (No `.NET` Changes Architecture)

This plan implements the three core assistant pillars (**Universal Search**, **Comparison**, and **Recommendation**) entirely inside the Python `Bonc-Ai-Chatbot` microservice + read-only SQL Server views on `RN_BoncNetwork_Staging`—**without requiring any changes to the `.NET` backend** (see [DATABASE_GUIDE.md](DATABASE_GUIDE.md)).

---

## 1. Architecture Overview (Python + Read-Only SQL + Qdrant)

Instead of waiting on new `.NET` API endpoints or `.NET` ingestion webhooks:
1. **Read-Only SQL Server Reader (`app/db/sql_reader.py`):** Python connects directly to SQL Server using a least-privilege `bonc_ai_reader` login (`SELECT`-only on `dbo.vw_Chatbot*` views and user preference tables) via `pymssql` or `pyodbc` wrapped in `asyncio.to_thread(...)`.
2. **Automated Python Qdrant Sync (`scripts/sync_from_sql.py` + background scheduler):** Python periodically reads `dbo.vw_Chatbot*` views (~2,650+ rows) and upserts embeddings into Qdrant every 5–15 minutes—no `.NET` webhook needed.
3. **Zero-`.NET` User Personalization:** Python verifies the frontend's existing `Authorization: Bearer <JWT>` token using `PyJWT` + `JWT_SECRET` (already configured in `app/config.py`) to extract `UserRowId`, then reads the user's skills/preferences/groups from SQL.
4. **Safe Write Handling:** Python **never** writes directly to SQL Server (`Inquiries`, `Company`, etc.). RFQ, Profile Update, and BONC.me actions continue returning pre-filled deep-link action cards (`/quick-quote`, `/profile/edit`, `/bonc-me/chat/{vendor_id}`) or calling existing `.NET` endpoints.

---

## 2. Target Capabilities & Gap Analysis

| Assistant | Target Prompt Examples | Current State | Python + SQL Solution |
|---|---|---|---|
| **1. Universal Search** | • *"Search for Flutter Developer jobs in Lucknow."*<br>• *"Show me the latest articles related to AI."*<br>• *"Find businesses that provide digital marketing services."* | • `dbo.Jobs` (33 rows) has no chatbot view yet.<br>• `dbo.vw_ChatbotArticles` lacks `published_at`.<br>• `pipeline.py` runs `rag.hybrid_search()` with no `doc_type`, `city`, or `sort_by` filter, and calls `.NET` `/api/products/search` only. | 1. Add `dbo.vw_ChatbotJobs` + `published_at` on `vw_ChatbotArticles`.<br>2. Extract `doc_type`, `city`, and `sort_by="latest"` in `router.py`.<br>3. Query Qdrant with payload filters + live SQL reader (`sql_reader.py`) for exact city & recency sorting. |
| **2. Comparison** | • *"Compare Product A and Product B."*<br>• *"Explain the difference between Flutter and React Native."*<br>• *"Compare the services and pricing of two businesses."* | • `pipeline.py` runs **one** search with `verified_only=True`.<br>• `system_prompts.yaml` `compare` forbids answering if items are absent from Context (breaks *"Flutter vs React Native"*). | 1. Add `dbo.vw_ChatbotBusinessServices` for business services + pricing.<br>2. Run **separate** retrieval per compared entity.<br>3. Split `compare_entity` (DB items) vs `compare_concept` (general tech/business concepts). |
| **3. Recommendation** | • *"Suggest relevant jobs for me."*<br>• *"Recommend articles related to AI and technology."*<br>• *"Suggest communities based on my interests."* | • `CandidateProfiles`, `CandidateSkills`, `CareerPreferences`, `BoncUser`, and `GroupMembers` exist in SQL, but Python doesn't read them yet. | 1. Decode `UserRowId` from JWT via `PyJWT` (or accept optional frontend context / guest follow-up).<br>2. Read `dbo.vw_ChatbotUserContext` via `sql_reader.py`.<br>3. Expand search query with user skills/roles/city and exclude joined `GroupMembers`. |

---

## 3. Phase 1 — Database Setup (SQL Server Views & Read-Only User)

Run the SQL setup script (provided by DBA) on `RN_BoncNetwork_Staging` to add:
1. **`dbo.vw_ChatbotJobs`** (`dbo.Jobs`): exposes `id`, `doc_type='job'`, `title`, `company_name`, `category`, `city`, `state`, `work_mode`, `employment_type`, `experience_min`, `experience_max`, `salary_display`, `skills`, `content`, `published_at`, `route`.
2. **`dbo.vw_ChatbotArticles` (updated)**: adds `published_at` (`COALESCE(UpdatedAt, CreatedAt)`) for `"latest"` sorting.
3. **`dbo.vw_ChatbotBusinessServices`**: joins `dbo.Company` + `dbo.AddressDetails` + `dbo.BusinessAdditionalDetails` + `dbo.ProductsAndServices` so business capabilities, payment/delivery terms, and service pricing are queryable in one view.
4. **`dbo.vw_ChatbotUserContext`**: aggregates `BoncUser`, `CandidateProfiles`, `CandidateSkills`, `CareerPreferences`, and joined `GroupMembers` per `UserRowId` (as JSON/concatenated columns) for 1-query personalization lookups.
5. **Read-only login `bonc_ai_reader`**: granted `SELECT` **only** on `dbo.vw_ChatbotProducts`, `dbo.vw_ChatbotVendors`, `dbo.vw_ChatbotArticles`, `dbo.vw_ChatbotCommunities`, `dbo.vw_ChatbotJobs`, `dbo.vw_ChatbotBusinessServices`, and `dbo.vw_ChatbotUserContext`.

---

## 4. Phase 2 — Python SQL Reader & Sync Worker (`app/db/`, `scripts/`)

### A. Add Dependencies (`requirements.txt`) & Settings (`app/config.py`)
- Add `pymssql>=2.3.0` (or `pyodbc>=5.1.0`) and uncomment `PyJWT>=2.9.0`.
- Add env settings in `app/config.py` and `.env.example`:
  - `SQL_SERVER_HOST`, `SQL_SERVER_PORT=1433`, `SQL_SERVER_DB=RN_BoncNetwork_Staging`, `SQL_SERVER_USER=bonc_ai_reader`, `SQL_SERVER_PASSWORD`, `SQL_SYNC_INTERVAL_SEC=600`

### B. Build `app/db/sql_reader.py`
Async wrapper (`asyncio.to_thread` + short-lived or pooled connections with 5s timeout) exposing:
- `fetch_all_knowledge_docs() -> list[dict]` (reads `vw_ChatbotProducts`, `vw_ChatbotVendors`, `vw_ChatbotArticles`, `vw_ChatbotCommunities`, `vw_ChatbotJobs`)
- `search_jobs(query: str, city: str | None, limit: int = 5)`
- `search_articles(query: str, sort_by: str = "relevance", limit: int = 5)`
- `search_businesses(query: str, city: str | None, limit: int = 5)`
- `compare_businesses(names_or_ids: list[str])` -> queries `vw_ChatbotBusinessServices`
- `fetch_user_context(user_id: str)` -> queries `vw_ChatbotUserContext` (cached in Redis/memory for 5 min)

### C. Build `scripts/sync_from_sql.py` + Startup/Periodic Sync
- Reads all rows from the 5 views, strips HTML (`re.sub(r"<[^>]+>", " ", ...)` + `html.unescape`), and calls `QdrantRAGStore.upsert_documents(...)`.
- Trigger once on app startup (non-blocking `asyncio.create_task`) and repeat every `SQL_SYNC_INTERVAL_SEC` seconds in `app/main.py` lifespan.

---

## 5. Phase 3 — Qdrant & RAG Upgrades (`app/rag/qdrant_store.py`)

1. **Extend Qdrant Payload:**
   - Store `city_norm` (lowercase), `created_at_ts` (epoch int), `vendor_name`, `price`, `skills`, `is_featured`.
   - Create Qdrant payload indexes on `doc_type`, `city_norm`, `is_verified`, and `created_at_ts`.
2. **HTML Sanitization in `upsert_documents()`:**
   - Clean HTML markup from `B2BCompanies.BusinessDescription`, `Articles.Body`, and `ProductsAndServices.Description` before generating FastEmbed embeddings.
3. **Upgrade `hybrid_search()`:**
   - Support filters: `doc_types: list[str] | None`, `city: str | None`, `exclude_ids: set[str] | None`.
   - Support `sort_by: Literal["relevance", "latest"] = "relevance"` (re-rank top candidates by `created_at_ts DESC` when `sort_by="latest"`).

---

## 6. Phase 4 — Router & Guardrails (`app/engine/router.py`, `app/core/guardrails.py`)

Upgrade `RouteDecision` to return structured slots:
- `intent`: `search | compare_entity | compare_concept | recommend | action_rfq | action_profile | credits_campaign | general`
- `doc_type`: `job | article | vendor | product | community | None`
- `city`: extracted from `in <City>` (e.g., `"lucknow"`) and stripped from semantic `topic`
- `sort_by`: `"latest"` when query contains `latest | recent | newest`
- `personalized`: `True` when query contains `for me | my interests | my profile | based on my`
- `compare_items`: parsed pair `(item_a, item_b)` from `compare X and Y` / `difference between X and Y`

Update `app/core/guardrails.py`:
- Ensure career/tech/community keywords (`job`, `jobs`, `career`, `developer`, `flutter`, `community`, `communities`, `marketing`) are never blocked by the off-topic check.

---

## 7. Phase 5 — Assistant Pipelines & Prompt Styling (`app/engine/pipeline.py`, `app/core/prompts/system_prompts.yaml`)

### 1. Universal Search Assistant
- Route by `(doc_type, city, sort_by)`:
  - Run `rag.hybrid_search(...)` and the matching `sql_reader` live query in parallel via `asyncio.gather(...)`.
  - Format typed cards (`/job/{id}`, `/article/{id}`, `/business/{id}`, `/product/{id}`, `/community/{id}`) with clean subtitles (never raw HTML or `₹0.00`).

### 2. Comparison Assistant
- **`compare_entity` (`Compare Product A and Product B`, `Compare services and pricing of two businesses`):**
  - Run separate lookups for `compare_items[0]` and `compare_items[1]` (do **not** force `verified_only=True` if items come from `B2BProducts`/`B2BCompanies`; show `Verified: Yes/No` in Context instead).
  - For business comparisons, call `sql_reader.compare_businesses(...)` so each business's services and pricing tiers appear in Context.
- **`compare_concept` (`Explain the difference between Flutter and React Native`):**
  - Trigger when items are general tech/concepts (or DB/Qdrant entity lookup scores `< 0.45`).
  - Add a `compare_concept` prompt in `system_prompts.yaml` that produces a concise Markdown comparison table + practical B2B/engineering takeaway (and attaches related BONC jobs/articles as secondary cards if found).

### 3. Recommendation Assistant
- **Personalized (`Suggest relevant jobs for me`, `Suggest communities based on my interests`):**
  - Decode `UserRowId` from `token` via `PyJWT` (`JWT_SECRET`).
  - Call `sql_reader.fetch_user_context(user_id)` -> build query from `skills + target_roles + preferred_cities` (for jobs) or `industries + skills + profession` (for communities).
  - Exclude `joined_group_ids` for communities.
  - Skip anonymous response caching whenever `token is not None` or `decision.personalized` is `True`.
  - **Guest / missing-profile fallback:** If no JWT or empty profile, ask 1 concise question for skills/interests/city instead of guessing.
- **Topic-based (`Recommend articles related to AI and technology`):**
  - Filter `doc_type="article"` with `topic="AI technology"`, optionally boosted by user interests if signed in.

---

## 8. Phase 6 — Verification & Benchmark Checklist

1. **DB Smoke Test:** Verify `bonc_ai_reader` can `SELECT` from all `vw_Chatbot*` views and **cannot** `INSERT`/`UPDATE`/`DELETE` or read unrelated tables.
2. **Sync Test:** Run `python scripts/sync_from_sql.py` and confirm Qdrant indexes all products, vendors, articles, communities, and jobs with zero HTML tags in payloads.
3. **E2E Benchmark (`evals/run_benchmark.py`):** Test all 9 prompts (both unauthenticated and with a test JWT) and verify:
   - `"Search for Flutter Developer jobs in Lucknow."` -> `job` cards filtered to Lucknow.
   - `"Show me the latest articles related to AI."` -> `article` cards sorted newest first.
   - `"Find businesses that provide digital marketing services."` -> `vendor`/business cards.
   - `"Compare Product A and Product B."` -> both products retrieved and compared in Markdown table.
   - `"Explain the difference between Flutter and React Native."` -> clean conceptual Markdown comparison table.
   - `"Compare the services and pricing of two businesses."` -> services & pricing from `vw_ChatbotBusinessServices`.
   - `"Suggest relevant jobs for me."` -> personalized from `CandidateProfiles`/`CandidateSkills`/`CareerPreferences` (or graceful guest prompt).
   - `"Recommend articles related to AI and technology."` -> AI/tech articles.
   - `"Suggest communities based on my interests."` -> matching `vw_ChatbotCommunities` excluding already-joined `GroupMembers`.
