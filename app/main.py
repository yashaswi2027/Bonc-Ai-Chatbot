from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes_chat import router as chat_router
from app.api.routes_ingest import router as ingest_router
from app.config import get_settings
from app.core.llm_factory import get_llm_factory
from app.tools.bonc_api_client import get_bonc_client

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await get_llm_factory().close()
    await get_bonc_client().close()


app = FastAPI(
    title="BONC Network AI Chatbot",
    version="2.0.0",
    description="Low-RAM & horizontally scalable FastAPI + Qdrant + Qwen AI microservice.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(chat_router)
app.include_router(ingest_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {
        "status": "ok",
        "profile": settings.app_profile,
        "tier1_model": settings.llm_tier1_model,
        "qdrant_mode": settings.qdrant_mode,
        "cache_backend": settings.cache_backend,
    }
