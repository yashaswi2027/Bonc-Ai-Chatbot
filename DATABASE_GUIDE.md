# BONC AI Chatbot — Database Integration Guide

This document describes the SQL Server schema (`RN_BoncNetwork_Staging`, SQL Server 16.0) and the **7 SQL Views** created in the Staging database for the BONC AI Chatbot microservice (`app/engine/pipeline.py`, `app/api/routes_ingest.py`, `app/tools/bonc_tools.py`).

---

## 1. What Was Created in Stage DB (`RN_BoncNetwork_Staging`)

No existing tables were modified and no duplicate physical tables were created. Instead, **7 read-only SQL Views** and a least-privilege SQL login (`bonc_ai_reader`, granted `SELECT` only on these 7 views) were created in `RN_BoncNetwork_Staging`:

| View Name (in `RN_BoncNetwork_Staging`) | Verified Row Count | `doc_type` / Purpose | What It Reads From |
|---|---:|---|---|
| `dbo.vw_ChatbotProducts` | 2,563 | `product` | `dbo.ProductsAndServices` + `dbo.Company` + `dbo.AddressDetails` + `dbo.Category`/`SubCategory`/`Industry` **UNION ALL** `dbo.B2BProducts` + `dbo.B2BCompanies` |
| `dbo.vw_ChatbotVendors` | 36 | `vendor` | `dbo.Company` (`Status = 'Verified'`) + `dbo.Category` + `dbo.AddressDetails` |
| `dbo.vw_ChatbotArticles` | 28 | `article` (with `published_at`) | `dbo.Articles` (`Status IN ('Publish', 'Published', 'Active')`, `IsDeleted = 0`) |
| `dbo.vw_ChatbotCommunities` | 22 | `community` | `dbo.Groups` |
| `dbo.vw_ChatbotJobs` | 7 | `job` (non-expired `Active`) | `dbo.Jobs` (`Status IN ('Publish', 'Published', 'Active', 'Open')`, `IsDeleted = 0`, non-expired) |
| `dbo.vw_ChatbotBusinessServices` | 51 | Business comparison | `dbo.Company` (`Verified`) + `dbo.AddressDetails` + `dbo.BusinessAdditionalDetails` + `dbo.ProductsAndServices` |
| `dbo.vw_ChatbotUserContext` | 70 | User personalization | `dbo.BoncUser` + `dbo.Industry` + `dbo.CandidateProfiles` + `dbo.CareerPreferences` + `dbo.CandidateSkills` + `dbo.GroupMembers` |

> **Deployment note:** When moving from Staging to Production (`RN_BoncNetwork_Prod`), run the view-creation SQL in Section 5 on `RN_BoncNetwork_Prod` as well.

### View Columns

#### `dbo.vw_ChatbotProducts`
| Column | Type / Values | Purpose in Chatbot |
|---|---|---|
| `id` | `nvarchar(64)` | `ProductsAndServicesId` or `B2BProducts.UniqueId` |
| `doc_type` | `'product'` | Card & Qdrant `doc_type` |
| `title` | `nvarchar(500)` | Product title shown in cards & prompt context |
| `vendor_name` | `nvarchar(500)` | `Company.BusinessName` or `B2BProducts.BusinessName` |
| `category` | `nvarchar(300+)` | Category name |
| `subcategory` | `nvarchar(300+)` | Subcategory name |
| `industry` | `nvarchar(300+)` | Industry name |
| `city` | `nvarchar(200)` | Company city (from `AddressDetails` or `B2BCompanies`) |
| `state` | `nvarchar(200)` | Company state |
| `price` | `nvarchar` | Formatted range/price (e.g. `INR ...`) or `'Price on Request'` |
| `is_verified` | `bit` | `1` when `Company.Status = 'Verified'`, else `0` |
| `is_featured` | `bit` | `1` when `Company.IsPopular = 1` or `Company.IsPremium = 1` |
| `content` | `nvarchar(max)` | Concatenated description, key features, and keywords |
| `route` | `nvarchar` | `/product/<Slug>` (falls back to `/product/<id>`) |

#### `dbo.vw_ChatbotVendors`, `dbo.vw_ChatbotArticles`, `dbo.vw_ChatbotCommunities`
All three expose the core `IngestDocument` fields:
`id`, `doc_type`, `title`, `category`, `city`, `is_verified`, `content`, `route`.

> **Note on `dbo.vw_ChatbotCommunities`:** Check `ISNULL(IsDeleted, 0) = 0` if soft-deleted groups are added later; `dbo.Groups` also has `Slug`, `GroupType`, `Rules`, and `Guidelines` columns if needed.

---

## 2. Underlying Table Architecture (Important Details)

### Two Parallel Product/Company Table Sets
`RN_BoncNetwork_Staging` contains **two separate** product/company datasets (and `dbo.Products` has **0 rows** — do not use it):

1. **Normalized Core App Tables (Foreign-Key Linked)**
   - `dbo.ProductsAndServices` (135 total rows; 31 active published after filtering `IsDeleted = 0` and active `Company`)
     - PK: `ProductsAndServicesId` (`uniqueidentifier`)
     - Joins: `BusinessId -> dbo.Company(BusinessId)`, `CategoryId -> dbo.Category(CategoryId)`, `SubCategoryId -> dbo.SubCategory(SubCategoryId)`, `IndustryId -> dbo.Industry(IndustryId)`
     - Extra detail tables: `dbo.Features` (120 rows), `dbo.Specifications` (85 rows), `dbo.ProductDisposition` (185 rows) -> `dbo.Disposition` (66,643 rows)
   - `dbo.Company` (41 total rows; 36 `Verified`, 4 `Pending`, 1 `Rejected`)
     - PK: `BusinessId` (`uniqueidentifier`)
     - Joins: `UserRowId -> dbo.BoncUser(UserRowId)`, `BusinessTypeId -> dbo.BusinessType`, `OrganizationType -> dbo.OrganizationType`
     - Extra detail tables: `dbo.CompanyUSPs` (2 rows), `dbo.CompanyProductRanges` (6 rows), `dbo.BusinessAdditionalDetails` (41 rows), `dbo.BusinessDocuments` (29 rows)
   - `dbo.AddressDetails` (134 rows) — **polymorphic location table**
     - Join for companies using: `EntityType = 'Company'` AND `EntityTypeId = Company.BusinessId` (prefer `IsDefault = 1`).

2. **Denormalized B2B Catalog Tables (No Foreign Keys)**
   - `dbo.B2BProducts` (2,922 total rows; 2,532 with `Status IN ('Publish', 'Published')`)
     - PK: `Id` (`int`), `UniqueId` (`nvarchar(64)`)
     - Stores `IndustryName`, `CategoryName`, `SubCategoryName`, `DispositionName`, `ProductName`, `BusinessName`, `Description`, `KeyWords`, `MinPrice`, `MaxPrice`, `CustomizedPrice`, `MinimumOrderQuantity`, `AverageDeliveryTime`, `ShipsGlobally`, `Slug`, `ImagePath`, `Status` directly as columns.
     - **Important:** `B2BProducts` has **no `BusinessId` column** — joining to `dbo.B2BCompanies` must match on `BusinessName`.
   - `dbo.B2BCompanies` (331 rows)
     - PK: `Id` (`int`), `BusinessId` (`nvarchar(36)`), `BusinessName`, `BusinessSlug`, `Tagline`, `AboutBrief`, `BusinessDescription`, `City`, `State`, `Country`, `Pincode`.

### Additional Tables for Chatbot Features

| Chatbot Feature | Relevant Tables | Key Columns |
|---|---|---|
| **Network Articles** | `dbo.NetworkArticles` (107 rows) | `Id`, `Title`, `Body`, `ArticleType`, `Status`, `Visibility`, `Hashtags`, `Slug`, `GroupId`, `IsDeleted` *(not yet unioned into `vw_ChatbotArticles`)* |
| **RFQs / Enquiries** | `dbo.Inquiries` (142 rows), `dbo.B2BProposals` (9 rows) | `Inquiries`: `InquiriesId`, `EntityType`, `RequestType`, `CompanyId`, `ProductsAndServicesId`, `UserRowId`, `RequestedByBusinessId`, `Quantity`, `Units`, `Description`, `Status`<br>`B2BProposals`: `B2BProposalId`, `SenderUserRowId`, `SenderBusinessId`, `RecipientUserRowId`, `ProposalType`, `Description`, `Status` |
| **Credits & Plans** | `dbo.UserCredit` (23 rows), `dbo.UserSubscription` (114 rows), `dbo.Plan` (4 rows) | `UserCredit`: `UserRowId`, `Amount`, `CreditToken`, `ExpiryDate`, `IsActive`, `IsDeleted`<br>`Plan`: `PlanId`, `Name`, `Price`, `Duration`, `IsActive` |
| **Ranking / Trending** | `dbo.TopInDemand` (94 rows), `dbo.TopInSearch` (2,353 rows) | `ProductsAndServicesId`, `BusinessId`, `DispositionId`, `UserRowId` |
| **Existing Search Config** | `searchai.SearchAISettings` (1 row) | `SettingId`, `Version`, `SettingsJson`, `UpdatedAtUtc`, `UpdatedBy` |

---

## 3. Mapping to Chatbot Code & Response Styling

In `Bonc-Ai-Chatbot`, database records flow into two places:

1. **Vector RAG Ingestion (`POST /api/ai/ingest/sync` in `app/api/routes_ingest.py`):**
   - Expects `id`, `doc_type`, `title`, `content`, `category`, `city`, `is_verified`, `rating`, `route`.
   - `QdrantRAGStore.upsert_documents` embeds `"{title}. {category}. {city}. {content}"`.
2. **Live Product Search (`GET /api/products/search` in `app/tools/bonc_tools.py` & `mock_backend/mock_dotnet.py`):**
   - Expects JSON `{ "success": true, "items": [ ... ] }` with `id`, `title`, `vendor_name`, `category`, `city`, `price`, `is_verified`.
   - `app/engine/pipeline.py` uses:
     - `_build_cards()` -> renders clickable cards (`type`, `id`, `title`, `subtitle` = `"{vendor_name} • {city}"`, `route` = `"/product/{id}"` or view `route`).
     - `_format_docs_for_prompt()` -> feeds `title`, `vendor_name`, `city`, `price`, `is_verified`, `rating`, and `content[:140]` into the LLM prompt.
     - `compare` prompt (`app/core/prompts/system_prompts.yaml`) -> formats a Markdown comparison table (`Name`, `Category/City`, `Rating/Verification`, `Key Strength`).

---

## 4. Data-Quality & Implementation Gotchas

1. **HTML tags inside text columns:**
   - `B2BCompanies.BusinessDescription`, `Articles.Body`, and `ProductsAndServices.Description` contain HTML markup (e.g. `<h2><em>...</em></h2>`, `<p>`, `&nbsp;`).
   - **Action for developer:** Strip HTML tags and unescape HTML entities before indexing into Qdrant or returning `content` / `subtitle` to the LLM.
2. **No `Rating` column in SQL:**
   - Neither `ProductsAndServices`, `B2BProducts`, `Company`, nor `B2BCompanies` currently has a numeric `Rating` column.
   - **Action for developer:** Default `rating` to `0.0` (or omit numeric ratings from comparison tables so the LLM doesn't invent them, per `system_prompts.yaml`) and rank using `is_verified`, `is_featured` (`IsPopular` / `IsPremium`), `TopInDemand`, and `TopInSearch`.
3. **Price = `0.00` or `NULL`:**
   - Many `B2BProducts` rows have `MinPrice = 0.00` and `MaxPrice = 0.00`. `vw_ChatbotProducts` maps these to `'Price on Request'`. Do not display `0.00` as a price.
4. **Status filtering is mandatory:**
   - `ProductsAndServices.Status` values: `Publish` (72), `Published` (5), `Draft` (36), `Submit` (18), `Reject` (2), `Verify` (2).
   - `B2BProducts.Status` values: `Publish` (2,531), `Published` (1), `Submit` (347), `Draft` (33), `Reject` (10).
   - `Articles.Status` values: `Published` (24), `Active` (2), `Draft` (9), `Spam` (1), `string` (2). Note that `Articles.Visibility` holds values like `'Public'`, `'Header'`, `'ShortDescription'`, and `''` (not just `'Public'`).
   - **Always** read from the `vw_Chatbot*` views (or apply the same `Status` and `IsDeleted` filters) so drafts, rejected items, and spam never reach users.
5. **Staging test data:**
   - `RN_BoncNetwork_Staging` contains QA/test entries (e.g., `Test new voilin` / `test65 business`, `Silver Bangle` / `business test 58`, `Amazon-Stage-1`, `new article` / `string`). Remember to re-run the view creation script on `RN_BoncNetwork_Prod` when moving to production.
6. **Least-privilege DB access:**
   - Create a dedicated read-only SQL login/user granted `SELECT` only on `dbo.vw_ChatbotProducts`, `dbo.vw_ChatbotVendors`, `dbo.vw_ChatbotArticles`, `dbo.vw_ChatbotCommunities` (and specific write tables/stored procedures via the `.NET` API) rather than using `sa` in application config.

---

## 5. SQL Definitions of the Views Created in Stage DB

The following exact SQL views were created in `RN_BoncNetwork_Staging` (and can be run on `RN_BoncNetwork_Prod` when deploying to production):

```sql
-- 1) Products View (2,563 rows in Staging)
CREATE OR ALTER VIEW dbo.vw_ChatbotProducts AS
SELECT
    CAST(p.ProductsAndServicesId AS nvarchar(64)) AS id,
    'product' AS doc_type,
    p.ProductsAndServicesName AS title,
    c.BusinessName AS vendor_name,
    COALESCE(cat.CategoryName, '') AS category,
    COALESCE(sub.SubCategoryName, '') AS subcategory,
    COALESCE(ind.IndustryName, '') AS industry,
    COALESCE(addr.City, '') AS city,
    COALESCE(addr.State, '') AS state,
    CASE 
        WHEN p.SalePrice > 0 THEN CONCAT(COALESCE(c.Currency, 'INR'), ' ', p.SalePrice)
        WHEN p.MinPrice > 0 AND p.MaxPrice > p.MinPrice THEN CONCAT(COALESCE(c.Currency, 'INR'), ' ', p.MinPrice, ' - ', p.MaxPrice)
        WHEN p.MinPrice > 0 THEN CONCAT(COALESCE(c.Currency, 'INR'), ' ', p.MinPrice)
        ELSE 'Price on Request'
    END AS price,
    CAST(CASE WHEN c.Status = 'Verified' THEN 1 ELSE 0 END AS bit) AS is_verified,
    CAST(CASE WHEN c.IsPopular = 1 OR c.IsPremium = 1 THEN 1 ELSE 0 END AS bit) AS is_featured,
    CONCAT(
        COALESCE(p.Description, ''), ' ',
        COALESCE(p.KeyFeatures, ''), ' ',
        COALESCE(p.KeyWords, '')
    ) AS content,
    COALESCE('/product/' + NULLIF(p.Slug, ''), '/product/' + CAST(p.ProductsAndServicesId AS nvarchar(64))) AS route
FROM dbo.ProductsAndServices p
INNER JOIN dbo.Company c ON p.BusinessId = c.BusinessId
LEFT JOIN dbo.Category cat ON p.CategoryId = cat.CategoryId
LEFT JOIN dbo.SubCategory sub ON p.SubCategoryId = sub.SubCategoryId
LEFT JOIN dbo.Industry ind ON p.IndustryId = ind.IndustryId
OUTER APPLY (
    SELECT TOP 1 City, State
    FROM dbo.AddressDetails a
    WHERE a.EntityTypeId = c.BusinessId
      AND a.EntityType = 'Company'
    ORDER BY ISNULL(a.IsDefault, 0) DESC
) addr
WHERE ISNULL(p.IsDeleted, 0) = 0
  AND ISNULL(c.IsDeleted, 0) = 0
  AND p.Status IN ('Publish', 'Published')

UNION ALL

SELECT
    bp.UniqueId AS id,
    'product' AS doc_type,
    bp.ProductName AS title,
    COALESCE(bp.BusinessName, '') AS vendor_name,
    COALESCE(bp.CategoryName, '') AS category,
    COALESCE(bp.SubCategoryName, '') AS subcategory,
    COALESCE(bp.IndustryName, '') AS industry,
    COALESCE(bc.City, '') AS city,
    COALESCE(bc.State, '') AS state,
    CASE
        WHEN bp.MinPrice > 0 AND bp.MaxPrice > bp.MinPrice THEN CONCAT('INR ', bp.MinPrice, ' - ', bp.MaxPrice)
        WHEN bp.MinPrice > 0 THEN CONCAT('INR ', bp.MinPrice)
        WHEN NULLIF(LTRIM(RTRIM(bp.CustomizedPrice)), '') IS NOT NULL THEN bp.CustomizedPrice
        ELSE 'Price on Request'
    END AS price,
    CAST(0 AS bit) AS is_verified,
    CAST(0 AS bit) AS is_featured,
    CONCAT(
        COALESCE(bp.Description, ''), ' ',
        COALESCE(bp.KeyWords, '')
    ) AS content,
    COALESCE('/product/' + NULLIF(bp.Slug, ''), '/product/' + bp.UniqueId) AS route
FROM dbo.B2BProducts bp
OUTER APPLY (
    SELECT TOP 1 City, State
    FROM dbo.B2BCompanies c2
    WHERE c2.BusinessName = bp.BusinessName
) bc
WHERE bp.Status IN ('Publish', 'Published');
GO

-- 2) Vendors View (36 rows in Staging)
CREATE OR ALTER VIEW dbo.vw_ChatbotVendors AS
SELECT
    CAST(c.BusinessId AS nvarchar(64)) AS id,
    'vendor' AS doc_type,
    c.BusinessName AS title,
    COALESCE(cat.CategoryName, '') AS category,
    COALESCE(addr.City, '') AS city,
    CAST(CASE WHEN c.Status = 'Verified' THEN 1 ELSE 0 END AS bit) AS is_verified,
    CONCAT(COALESCE(c.Tagline, ''), ' ', COALESCE(c.AboutBrief, ''), ' ', COALESCE(c.BusinessDescription, '')) AS content,
    COALESCE('/business/' + NULLIF(c.BusinessSlug, ''), '/business/' + CAST(c.BusinessId AS nvarchar(64))) AS route
FROM dbo.Company c
LEFT JOIN dbo.Category cat ON c.CategoryId = cat.CategoryId
OUTER APPLY (
    SELECT TOP 1 City FROM dbo.AddressDetails a
    WHERE a.EntityTypeId = c.BusinessId AND a.EntityType = 'Company'
    ORDER BY ISNULL(a.IsDefault, 0) DESC
) addr
WHERE ISNULL(c.IsDeleted, 0) = 0
  AND c.Status = 'Verified';
GO

-- 3) Articles View (28 rows in Staging)
CREATE OR ALTER VIEW dbo.vw_ChatbotArticles AS
SELECT
    CAST(Id AS nvarchar(64)) AS id,
    'article' AS doc_type,
    Title AS title,
    COALESCE(ArticleType, 'Article') AS category,
    'Pan India' AS city,
    CAST(1 AS bit) AS is_verified,
    CONCAT(COALESCE(Hashtags, ''), ' ', LEFT(COALESCE(Body, ''), 1000)) AS content,
    COALESCE('/article/' + NULLIF(Slug, ''), '/article/' + CAST(Id AS nvarchar(64))) AS route
FROM dbo.Articles
WHERE ISNULL(IsDeleted, 0) = 0
  AND Status IN ('Publish', 'Published', 'Active');
GO

-- 4) Communities View (22 rows in Staging)
CREATE OR ALTER VIEW dbo.vw_ChatbotCommunities AS
SELECT
    CAST(Id AS nvarchar(64)) AS id,
    'community' AS doc_type,
    GroupName AS title,
    'Community' AS category,
    'India' AS city,
    CAST(1 AS bit) AS is_verified,
    CONCAT(COALESCE(Description, ''), ' ', COALESCE(Purpose, '')) AS content,
    '/community/' + CAST(Id AS nvarchar(64)) AS route
FROM dbo.Groups;
GO
```
