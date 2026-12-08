"""履歴一覧・タイムライン・統計（04 §2.4）。

練習中のAPIではなく、終わったセッションを振り返るための読み取り専用ルータ。
`/timeline` の台本全文はセッション終了後だけ返す（04 §2.4）。
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from sqlite3 import Connection
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from .. import scene_repository as scene_repo
from .. import session_repository as repo
from ..db import get_db, rows
from ..errors import not_found
from ..scene_payload import parse_payload, scene_brief, turns

router = APIRouter(tags=["history"])


def _scene_of(conn: sqlite3.Connection, scene_pk: str) -> sqlite3.Row:
    row = scene_repo.find_scene(conn, scene_pk)
    if row is None:
        raise not_found("scene", scene_pk)
    return row


def _user_result(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "app": row["app"],
        "status": row["status"],
        "currentIndex": row["current_index"],
        "scoreTotal": row["score_total"],
        "startedAt": row["started_at"],
        "finishedAt": row["finished_at"],
    }


@router.get("/sessions")
def list_sessions(
        conn: Annotated[Connection, Depends(get_db)],
    request: Request,
    app: str | None = Query(default=None, pattern="^(speaking|listening)$"),
    status: str | None = Query(default=None, pattern="^(running|finished|abandoned)$"),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    items = []
    for row in repo.list_sessions(conn, app=app, status=status, limit=limit):
        scene = _scene_of(conn, row["scene_id"])
        items.append({**_user_result(row), "sceneBrief": scene_brief(scene, degraded=scene["source"] == "seed")})
    return {"sessions": items}


@router.get("/sessions/{session_id}/timeline")
def get_timeline(
        conn: Annotated[Connection, Depends(get_db)],
    session_id: str,
    request: Request,
) -> dict[str, Any]:
    row = repo.session_row_or_404(conn, session_id)
    if row is None:
        raise not_found("session", session_id)

    scene = _scene_of(conn, row["scene_id"])
    payload = parse_payload(scene["payload_json"])
    finished = row["status"] != "running"

    entries = []
    for turn in turns(payload):
        index = int(turn["index"])
        attempts = repo.attempts_of_turn(conn, session_id, index)
        entry: dict[str, Any] = {
            "turnIndex": index,
            "speakerId": turn["speaker_id"],
            "isUser": turn["speaker_id"] == row["user_speaker_id"],
            "stageNote": turn.get("stage_note") or "",
            "ja": turn.get("ja") or "",
            "attempts": attempts,
        }
        # 終了後だけ台本全文（解答）を開示する（04 §2.4）
        entry["text"] = turn["text"] if finished else None
        entries.append(entry)

    feedback = rows(conn, "SELECT content, created_at FROM feedback_messages WHERE session_id = ?", (session_id,))
    return {
        "session": _user_result(dict(row)),
        "sceneBrief": scene_brief(scene, degraded=scene["source"] == "seed"),
        "scriptRevealed": finished,
        "turns": entries,
        "feedback": [{"body": f["content"], "createdAt": f["created_at"]} for f in feedback],
    }


@router.get("/stats/summary")
def stats_summary(
        conn: Annotated[Connection, Depends(get_db)],
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
) -> dict[str, Any]:
    """直近 N 日の練習回数・平均スコア・弱点カテゴリ（04 §2.4）。"""
    sessions = rows(
        conn,
        "SELECT * FROM sessions WHERE status = 'finished' AND started_at >= date('now', ?) ORDER BY started_at DESC",
        (f"-{int(days)} days",),
    )
    by_app = Counter()
    for s in sessions:
        by_app[s["app"]] += 1
    scores = [float(s["score_total"]) for s in sessions]

    weaknesses = Counter()
    for s in sessions:
        indices = user_indices_of(conn, s)
        for index in indices:
            best = repo.best_result(conn, s["id"], index)
            if not best:
                continue
            for key, value in (best.get("breakdown") or {}).items():
                if float(value) < 70:
                    weaknesses[key] += 1

    return {
        "days": days,
        "sessionCount": len(sessions),
        "byApp": dict(by_app),
        "averageScore": round(sum(scores) / len(scores), 1) if scores else None,
        "weakCategories": [
            {"category": key, "count": count} for key, count in weaknesses.most_common(5)
        ],
    }


def user_indices_of(conn: sqlite3.Connection, session: sqlite3.Row) -> list[int]:
    scene = scene_repo.find_scene(conn, session["scene_id"])
    if scene is None:
        return []
    return repo.user_turn_indices(parse_payload(scene["payload_json"]), session["user_speaker_id"])
