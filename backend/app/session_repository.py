"""セッション（sessions / attempts）の永続化。

ルータが直接 DB に触れず、ターン進行と「最良採点の採用」をここに集約する（04 §1 / 02 §7）。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .db import one, rows, utc_now
from .errors import ApiError
from .ids import attempt_id, feedback_id, session_id
from .scene_payload import turns


def create_session(conn: sqlite3.Connection, app: str, scene_pk: str, user_speaker_id: str):
    """セッションを作成して行を返す。"""
    sid = session_id()
    conn.execute(
        "INSERT INTO sessions (id, app, scene_id, user_speaker_id, status, current_index, score_total, started_at)"
        " VALUES (?, ?, ?, ?, 'running', 0, 0, ?)",
        (sid, app, scene_pk, user_speaker_id, utc_now()),
    )
    row = one(conn, "SELECT * FROM sessions WHERE id = ?", (sid,))
    assert row is not None
    return row


def session_row_or_404(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return one(conn, "SELECT * FROM sessions WHERE id = ?", (session_id,))


def require_running(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = session_row_or_404(conn, session_id)
    if row is None:
        raise ApiError("NOT_FOUND", f"セッション {session_id} は存在しません")
    if row["status"] != "running":
        raise ApiError("SESSION_NOT_RUNNING", "このセッションはすでに終了しています")
    return row


def set_current_index(conn: sqlite3.Connection, session_id: str, index: int) -> None:
    conn.execute("UPDATE sessions SET current_index = ? WHERE id = ?", (index, session_id))


def finish(conn: sqlite3.Connection, session_id: str, score_total: float) -> None:
    conn.execute(
        "UPDATE sessions SET status = 'finished', score_total = ?, finished_at = ? WHERE id = ?",
        (round(float(score_total), 1), utc_now(), session_id),
    )


def abandon(conn: sqlite3.Connection, session_id: str, score_total: float) -> None:
    conn.execute(
        "UPDATE sessions SET status = 'abandoned', score_total = ?, finished_at = ? WHERE id = ?",
        (round(float(score_total), 1), utc_now(), session_id),
    )


def user_turn_indices(payload: dict[str, Any], user_speaker_id: str) -> list[int]:
    """ユーザーが担当するターンのインデックス一覧。"""
    return [
        int(t["index"])
        for t in turns(payload)
        if t.get("speaker_id") == user_speaker_id and t.get("index") is not None
    ]


def record_attempt(
    conn: sqlite3.Connection,
    session_id: str,
    turn_index: int,
    kind: str,
    payload: dict[str, Any],
    result: dict[str, Any],
    duration_ms: int | None = None,
) -> str:
    """試行を 1 件保存する。同じターンへは何度でも入れてよい（M4）。"""
    attempt_id_ = attempt_id()
    conn.execute(
        "INSERT INTO attempts (id, session_id, turn_index, kind, payload_json, result_json, score,"
        " duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            attempt_id_,
            session_id,
            turn_index,
            kind,
            json.dumps(payload, ensure_ascii=False),
            json.dumps(result, ensure_ascii=False),
            float(result.get("score") or 0.0),
            duration_ms,
            utc_now(),
        ),
    )
    return attempt_id_


def attempts_of_turn(conn: sqlite3.Connection, session_id: str, turn_index: int) -> list[dict[str, Any]]:
    got = rows(
        conn,
        "SELECT result_json FROM attempts WHERE session_id = ? AND turn_index = ? ORDER BY created_at ASC",
        (session_id, turn_index),
    )
    return [json.loads(r["result_json"]) for r in got]


def best_result(conn: sqlite3.Connection, session_id: str, turn_index: int) -> dict[str, Any] | None:
    """M4: 同じターンの複数試行から最良を返す。"""
    results = attempts_of_turn(conn, session_id, turn_index)
    return max(results, key=lambda r: float(r.get("score") or 0.0)) if results else None


def recompute_score_total(
    conn: sqlite3.Connection,
    session_id: str,
    user_indices: list[int],
) -> float:
    """ユーザー担当ターンの最高得点の平均を総合スコアにする（02 §7）。"""
    if not user_indices:
        return 0.0
    total = 0.0
    for index in user_indices:
        best = best_result(conn, session_id, index)
        total += float(best.get("score") or 0.0) if best else 0.0
    return round(total / len(user_indices), 1)


def insert_feedback(conn: sqlite3.Connection, session_id: str, content: str) -> str:
    fid = feedback_id()
    conn.execute(
        "INSERT INTO feedback_messages (id, session_id, content, created_at) VALUES (?, ?, ?, ?)",
        (fid, session_id, content, utc_now()),
    )
    return fid


def list_sessions(
    conn: sqlite3.Connection,
    app: str | None = None,
    status: str | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """履歴一覧（04 §2.4）。行数は 1 回のリクエスト高々 20 件（07 §2）。"""
    sql = "SELECT * FROM sessions"
    cond, params = [], []
    if app:
        cond.append("app = ?")
        params.append(app)
    if status:
        cond.append("status = ?")
        params.append(status)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY started_at DESC LIMIT ?"
    return [dict(r) for r in rows(conn, sql, (*params, int(limit)))]
