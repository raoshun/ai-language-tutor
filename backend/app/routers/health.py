"""`GET /health`（04 §2.1）。LLM が使えなくても 200 を返す。"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ..db import get_db
from ..scene_repository import count_by_status

router = APIRouter()


@router.get("/health")
async def health(request: Request, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> dict[str, Any]:
    llm = getattr(request.app.state, "llm", None)
    reachable = await llm.reachable() if llm is not None else False
    bank_unused = count_by_status(conn, "unused")
    seed_loaded = count_by_status(conn, "unused", source="seed") > 0 or count_by_status(
        conn, "consumed", source="seed"
    ) > 0
    status = "ok" if reachable and (bank_unused > 0 or seed_loaded) else "degraded"
    return {
        "status": status,
        "llmReachable": reachable,
        "bankUnused": bank_unused,
        "seedLoaded": seed_loaded,
    }
