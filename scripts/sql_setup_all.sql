-- ============================================================================
-- BONC AI Chatbot — Complete SQL Server Setup & Updates
-- Run as admin (sa) in SSMS on:
--   1) RN_BoncNetwork_Staging (to apply view updates)
--   2) RN_BoncNetwork_Prod    (before Production launch)
-- ============================================================================

-- Switch to RN_BoncNetwork_Staging OR RN_BoncNetwork_Prod:
USE RN_BoncNetwork_Staging;
GO

-- 1) Updated Articles View (includes dbo.Articles + dbo.NetworkArticles + published_at + source)
CREATE OR ALTER VIEW dbo.vw_ChatbotArticles AS
SELECT
    CAST(Id AS nvarchar(64)) AS id,
    'article' AS doc_type,
    Title AS title,
    COALESCE(ArticleType, 'Article') AS category,
    'Pan India' AS city,
    CAST(1 AS bit) AS is_verified,
    CONCAT(COALESCE(Hashtags, ''), ' ', LEFT(COALESCE(Body, ''), 1000)) AS content,
    COALESCE(UpdatedAt, CreatedAt) AS published_at,
    COALESCE('/article/' + NULLIF(Slug, ''), '/article/' + CAST(Id AS nvarchar(64))) AS route,
    'bonc' AS source
FROM dbo.Articles
WHERE ISNULL(IsDeleted, 0) = 0
  AND Status IN ('Publish', 'Published', 'Active')

UNION ALL

SELECT
    CAST(Id AS nvarchar(64)) AS id,
    'article' AS doc_type,
    Title AS title,
    COALESCE(ArticleType, 'Network Article') AS category,
    'Pan India' AS city,
    CAST(1 AS bit) AS is_verified,
    CONCAT(COALESCE(Hashtags, ''), ' ', LEFT(COALESCE(Body, ''), 1000)) AS content,
    COALESCE(UpdatedAt, CreatedAt) AS published_at,
    COALESCE('/article/' + NULLIF(Slug, ''), '/article/' + CAST(Id AS nvarchar(64))) + '?source=network' AS route,
    'network' AS source
FROM dbo.NetworkArticles
WHERE ISNULL(IsDeleted, 0) = 0
  AND Status IN ('Publish', 'Published', 'Active');
GO

-- NOTE for DBA / .NET team on dbo.vw_ChatbotProducts:
-- 1) 2,526 / 2,563 products in Stage come from dbo.B2BProducts, which has NO GUID column
--    and empty Slug values (only Id: int and UniqueId: PRD...).
--    Fix options:
--      (a) Allow .NET GetBySlug endpoint to also resolve B2BProducts.UniqueId (PRD...), OR
--      (b) Backfill valid Slug values in dbo.B2BProducts and re-sync Qdrant.
-- 2) B2BProducts.CustomizedPrice stores 'Yes'/'No' flags (2,258 rows in Stage), not prices.
--    Ensure vw_ChatbotProducts maps non-numeric Yes/No values to 'Price on Request'.

-- 2) Updated Communities View (soft-delete filter + GroupType + Slug)
CREATE OR ALTER VIEW dbo.vw_ChatbotCommunities AS
SELECT
    CAST(Id AS nvarchar(64)) AS id,
    'community' AS doc_type,
    GroupName AS title,
    COALESCE(GroupType, 'Community') AS category,
    'India' AS city,
    CAST(1 AS bit) AS is_verified,
    CONCAT(COALESCE(Description, ''), ' ', COALESCE(Purpose, '')) AS content,
    COALESCE('/community/' + NULLIF(Slug, ''), '/community/' + CAST(Id AS nvarchar(64))) AS route
FROM dbo.Groups
WHERE ISNULL(IsDeleted, 0) = 0;
GO

-- 3) Updated Jobs View (routes use /careers/job/{slug|id} to match frontend)
-- NOTE: If dbo.Jobs uses a different slug column name, adjust NULLIF(Slug, '') accordingly.
-- CREATE OR ALTER VIEW dbo.vw_ChatbotJobs AS ... (see DBA view definition; ensure route = COALESCE('/careers/job/' + NULLIF(Slug, ''), '/careers/job/' + CAST(Id AS nvarchar(64))))

-- 4) Frontend-requested View Additions for Products & Vendors (DBA / .NET DB team)
--   a) dbo.vw_ChatbotProducts:
--      - Ensure route uses Slug (not PRD... UniqueId): COALESCE('/product/' + NULLIF(bp.Slug, ''), '/product/' + bp.UniqueId)
--      - Expose owner_user_id (c.UserRowId) so "Continue in BONC.me" opens /bonc-me/chat/{owner_user_id}
--      - Expose image_url (product thumbnail URL) if available in B2BProducts / ProductImages
--   b) dbo.vw_ChatbotVendors:
--      - Expose owner_user_id (c.UserRowId) for BONC.me chat deep-link
--      - Expose image_url (company logo URL) if available in Company
--   c) dbo.vw_ChatbotCommunities:
--      - Already exposes route = COALESCE('/community/' + NULLIF(Slug, ''), '/community/' + CAST(Id AS nvarchar(64)))
--      - Verify dbo.Groups has active rows (IsDeleted = 0) and run Qdrant sync after updating.

-- 5) Ensure least-privilege read-only permissions for bonc_ai_reader
-- (Uncomment if creating on RN_BoncNetwork_Prod for the first time)
-- CREATE USER bonc_ai_reader FOR LOGIN bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotProducts TO bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotVendors TO bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotArticles TO bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotCommunities TO bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotJobs TO bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotBusinessServices TO bonc_ai_reader;
GRANT SELECT ON dbo.vw_ChatbotUserContext TO bonc_ai_reader;
GO

-- 4) Optional Audit & Feedback Schema (Phase 2 — permanent compliance & training logs)
IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'ai_chat')
    EXEC('CREATE SCHEMA ai_chat');
GO

IF OBJECT_ID('ai_chat.AuditLogs', 'U') IS NULL
CREATE TABLE ai_chat.AuditLogs (
    Id BIGINT IDENTITY(1,1) PRIMARY KEY,
    RequestId nvarchar(64) NOT NULL,
    UserIdHash nvarchar(128) NULL,
    SessionId nvarchar(64) NOT NULL,
    Intent nvarchar(50) NOT NULL,
    DocType nvarchar(50) NULL,
    ModelTier nvarchar(20) NULL,
    LatencyMs float NULL,
    ActionType nvarchar(50) NULL,
    ConfirmationStatus nvarchar(30) NULL,
    CreatedAt datetime2 DEFAULT SYSUTCDATETIME()
);
GO

IF OBJECT_ID('ai_chat.ChatFeedback', 'U') IS NULL
CREATE TABLE ai_chat.ChatFeedback (
    Id BIGINT IDENTITY(1,1) PRIMARY KEY,
    RequestId nvarchar(64) NULL,
    SessionId nvarchar(64) NOT NULL,
    UserIdHash nvarchar(128) NULL,
    Rating nvarchar(10) NOT NULL,          -- 'up' | 'down'
    Reason nvarchar(500) NULL,
    CreatedAt datetime2 DEFAULT SYSUTCDATETIME()
);
GO
