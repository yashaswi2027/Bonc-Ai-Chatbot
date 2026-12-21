from __future__ import annotations

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings supporting both low-RAM 'lite' and high-scale 'scale' profiles."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_profile: str = "lite"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    root_path: str = ""
    allowed_origins: str = "*"

    # LLM settings
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_api_key: str = "ollama"
    llm_tier1_model: str = "qwen3.5:2b"
    llm_tier2_model: str = "qwen3.5:2b"
    llm_num_ctx: int = 2048
    llm_max_tokens: int = 220
    llm_timeout_sec: float = 90.0

    # Embeddings & Qdrant
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    qdrant_mode: str = "local"
    qdrant_local_path: str = "./qdrant_data"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: str = ""
    qdrant_collection: str = "bonc_knowledge"

    # Cache & rate limit
    cache_backend: str = "memory"
    redis_url: str = "redis://127.0.0.1:6379/0"
    rate_limit_per_min: int = 30

    # .NET integration
    bonc_dotnet_base_url: str = "http://127.0.0.1:9000"
    bonc_api_timeout_sec: float = 12.0
    require_auth: bool = False
    jwt_secret: str = ""
    jwt_issuer: str = ""
    jwt_audience: str = ""
    ingest_service_key: str = ""

    # Session, idempotency & upload limits
    session_ttl_sec: int = 3600
    idempotency_ttl_sec: int = 600
    max_input_chars: int = 2000
    max_resume_upload_mb: int = 5
    cache_ttl_anon_faq_sec: int = 180
    min_rag_score_entity: float = 0.45

    # Read-only SQL Server integration (no .NET changes)
    sql_server_host: str = ""
    sql_server_port: int = 1433
    sql_server_db: str = "RN_BoncNetwork_Staging"
    sql_server_user: str = "bonc_ai_reader"
    sql_server_password: str = ""
    sql_sync_interval_sec: int = 600

    @property
    def sql_configured(self) -> bool:
        return bool(self.sql_server_host.strip() and self.sql_server_db.strip() and self.sql_server_user.strip())

    @property
    def cors_origins(self) -> list[str]:
        origins = [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        return origins or ["*"]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
