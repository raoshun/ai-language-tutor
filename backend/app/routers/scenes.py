"""`GET /scenes/next` と `GET /scenes/{id}`（04 §2.2）。

`/scenes/next` は取得時点でシーンを消費する（02 §4）。`SceneOffer` に出すのは
title / level / speakers / turnCount だけ。`text` はもちろん、`summary` も台本の
内容を推測させるので出さない（M2）。
"""

from __future__ import annotations

from sqlite3 import Connection
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from .. import scene_payload as sp
from .. import scene_repository as sc
from ..db import get_db
from ..errors import ApiError

router = APIRouter(prefix="/scenes", tags=["scenes"])

LEVELS = ("A2", "B1", "B2")


@router.get("/next")
def next_scene(
        conn: Annotated[Connection, Depends(get_db)],
    request: Request,
    app: str | None = Query(default=None, description="speaking / listening（シーン共用なので絞り込みには使わない）"),
    level: str | None = Query(default=None),
    speaker_count: int | None = Query(default=None, alias="speakerCount", ge=2, le=3),
) -> dict[str, Any]:
    if level is not None and level not in LEVELS:
        raise ApiError("INVALID_REQUEST", f"level は {', '.join(LEVELS)} のいずれかです")
    row = sc.claim_next_scene(conn, level=level, speaker_count=speaker_count)
    if row is None:
        raise ApiError("NO_SCENE_AVAILABLE", "会話できるシーンの在庫がありません")
    payload = sp.parse_payload(row["payload_json"])
    return {
        "sceneId": row["id"],
        "title": row["title"],
        "level": row["level"],
        "speakers": [sp.speaker_camel(s) for s in sp.speakers(payload)],
        "turnCount": len(sp.turns(payload)),
        "degraded": row["source"] == sc.SEED_SOURCE,
    }


@router.get("/{scene_id}")
def get_scene(scene_id: str, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    """一覧・履歴表示用。`turns[].text` は含まない `ScenePublic`（04 §3.1）。"""
    row = sc.find_scene(conn, scene_id)
    if row is None:
        raise ApiError("NOT_FOUND", f"シーン {scene_id} は存在しません")
    return sp.scene_public(row, degraded=row["source"] == sc.SEED_SOURCE)
