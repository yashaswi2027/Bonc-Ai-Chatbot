from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.db.sql_reader import get_sql_reader
from app.rag.qdrant_store import get_rag_store

logger = logging.getLogger("bonc.sql_sync")


async def sync_sql_to_qdrant() -> int:
    """Fetch all rows from dbo.vw_Chatbot* views and upsert into Qdrant."""
    settings = get_settings()
    if not settings.sql_configured:
        logger.info("SQL_SERVER_HOST not set; skipping SQL-to-Qdrant sync.")
        return 0

    docs = await get_sql_reader().fetch_all_knowledge_docs()
    if not docs:
        logger.warning("SQL sync fetched 0 documents from dbo.vw_Chatbot* views.")
        return 0

    total = 0
    batch_size = 200
    rag = get_rag_store()
    for i in range(0, len(docs), batch_size):
        total += await rag.upsert_documents(docs[i : i + batch_size])
    logger.info("Synced %d documents from SQL Server views into Qdrant.", total)
    return total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    count = asyncio.run(sync_sql_to_qdrant())
    print(f"Indexed {count} documents from SQL Server into Qdrant.")
