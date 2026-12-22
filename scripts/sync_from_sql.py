from __future__ import annotations

import asyncio
import json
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
HELP_KB_PATH = ROOT / "data" / "help_center_kb.json"


async def sync_help_kb() -> int:
    if not HELP_KB_PATH.exists():
        return 0
    docs = json.loads(HELP_KB_PATH.read_text(encoding="utf-8"))
    if not isinstance(docs, list) or not docs:
        return 0
    return await get_rag_store().upsert_documents(docs)


async def sync_sql_to_qdrant(sweep_stale: bool = False) -> int:
    """Fetch all rows from dbo.vw_Chatbot* views + Help KB and upsert into Qdrant."""
    total = await sync_help_kb()
    settings = get_settings()
    if not settings.sql_configured:
        logger.info("SQL_SERVER_HOST not set; synced %d Help KB docs only.", total)
        return total

    docs = await get_sql_reader().fetch_all_knowledge_docs()
    if not docs:
        logger.warning("SQL sync fetched 0 documents from dbo.vw_Chatbot* views.")
        return total

    batch_size = 64
    rag = get_rag_store()
    for i in range(0, len(docs), batch_size):
        total += await rag.upsert_documents(docs[i : i + batch_size])
        # Yield briefly so live API requests aren't starved on CPU-constrained VPS hosts
        await asyncio.sleep(0.1)

    if sweep_stale:
        active_keys = {f"{d['doc_type']}:{d['id']}" for d in docs if d.get("id")}
        valid_types = {str(d["doc_type"]) for d in docs if d.get("doc_type")}
        removed = await rag.delete_stale_points(active_keys, valid_types=valid_types)
        if removed:
            logger.info("Tombstone sweep removed %d stale Qdrant points.", removed)

    logger.info("Synced %d documents (SQL + Help KB) into Qdrant.", total)
    return total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    count = asyncio.run(sync_sql_to_qdrant(sweep_stale=True))
    print(f"Indexed {count} documents into Qdrant.")
