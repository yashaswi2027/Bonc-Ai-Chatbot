from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.rag.qdrant_store import get_rag_store


async def main() -> None:
    data_path = ROOT / "data" / "sample_bonc_data.json"
    docs = json.loads(data_path.read_text(encoding="utf-8"))
    count = await get_rag_store().upsert_documents(docs)
    print(f"Seeded {count} BONC documents into Qdrant.")


if __name__ == "__main__":
    asyncio.run(main())
