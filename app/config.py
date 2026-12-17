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
    jwt_secret: str = ""

    @property
    def cors_origins(self) -> list[str]:
        origins = [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        return origins or ["*"]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
