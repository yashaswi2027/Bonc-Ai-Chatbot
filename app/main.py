from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.routes_chat import router as chat_router
from app.api.routes_ingest import router as ingest_router
from app.config import get_settings
from app.core.llm_factory import get_llm_factory
from app.tools.bonc_api_client import get_bonc_client
from scripts.sync_from_sql import sync_sql_to_qdrant

settings = get_settings()
STATIC_DIR = Path(__file__).resolve().parent / "static"


async def _periodic_sql_sync() -> None:
    interval = max(60, int(settings.sql_sync_interval_sec))
    while True:
        try:
            await sync_sql_to_qdrant()
        except Exception:
            pass
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_: FastAPI):
    sync_task: asyncio.Task | None = None
    if settings.sql_configured:
        sync_task = asyncio.create_task(_periodic_sql_sync())
    yield
    if sync_task is not None:
        sync_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sync_task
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


@app.get("/demo", include_in_schema=False)
async def demo_ui() -> FileResponse:
    return FileResponse(STATIC_DIR / "demo.html")


@app.get("/health")
async def health() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "profile": settings.app_profile,
        "tier1_model": settings.llm_tier1_model,
        "qdrant_mode": settings.qdrant_mode,
        "cache_backend": settings.cache_backend,
        "sql_configured": settings.sql_configured,
    }
