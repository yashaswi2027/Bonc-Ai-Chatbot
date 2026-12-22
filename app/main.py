from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.api.routes_chat import router as chat_router
from app.api.routes_ingest import router as ingest_router
from app.config import get_settings
from app.core.cache import get_cache
from app.core.llm_factory import get_llm_factory
from app.db.sql_reader import get_sql_reader
from app.rag.qdrant_store import get_rag_store
from app.tools.bonc_api_client import get_bonc_client
from scripts.sync_from_sql import sync_sql_to_qdrant

logger = logging.getLogger("bonc.main")
settings = get_settings()
STATIC_DIR = Path(__file__).resolve().parent / "static"


async def _periodic_sql_sync() -> None:
    interval = max(300, int(settings.sql_sync_interval_sec))
    existing = await get_rag_store().count_points()
    if existing > 0:
        logger.info(
            "Qdrant already has %d indexed points; skipping immediate startup sync (next in %ds).",
            existing,
            interval,
        )
        await asyncio.sleep(interval)

    sweep_counter = 0
    while True:
        try:
            # Run tombstone sweep on first sync and roughly once per day
            cycles_per_day = max(1, 86400 // interval)
            await sync_sql_to_qdrant(sweep_stale=(sweep_counter % cycles_per_day == 0))
            sweep_counter += 1
        except Exception as exc:
            logger.warning("Periodic SQL sync failed (%s): %s", type(exc).__name__, exc)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_: FastAPI):
    sync_task = asyncio.create_task(_periodic_sql_sync())
    yield
    sync_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await sync_task
    await get_llm_factory().close()
    await get_bonc_client().close()


app = FastAPI(
    title="BONC Network AI Chatbot",
    version="2.0.0",
    description="Low-RAM & horizontally scalable FastAPI + Qdrant + Qwen AI microservice.",
    root_path=settings.root_path,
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


@app.get("/ready")
async def ready() -> JSONResponse:
    qdrant_ok = await get_rag_store().ping()
    sql_ok = await get_sql_reader().ping() if settings.sql_configured else True
    cache_ok = True
    try:
        await get_cache().set_json("ready:probe", {"ok": True}, ttl_sec=10)
    except Exception:
        cache_ok = False
    all_ok = qdrant_ok and sql_ok and cache_ok
    payload: dict[str, Any] = {
        "status": "ready" if all_ok else "degraded",
        "qdrant": qdrant_ok,
        "sql": sql_ok if settings.sql_configured else "not_configured",
        "cache": cache_ok,
    }
    return JSONResponse(content=payload, status_code=200 if all_ok else 503)
