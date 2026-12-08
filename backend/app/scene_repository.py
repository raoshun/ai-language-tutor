"""会話シーン（scenes）と語群（scene_word_pools）の永続化。

API ルータはここを経由してのみ DB に触れ、SQL を分散させない。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .db import one, rows, scalar, utc_now
from .errors import ApiError
from .ids import scene_id as new_scene_id
from .scene_payload import parse_payload, scene_vocabulary_set

SEED_SOURCE = "seed"
GENERATED_SOURCE = "generated"


def _seed_key(payload: dict[str, Any]) -> str | None:
    return payload.get("seed_key")


def insert_scene(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    source: str,
    validation: dict[str, Any] | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> str:
    """ペイロードから scenes に行を作り id を返す。"""
    scene_id = new_scene_id()
    conn.execute(
        """
        INSERT INTO scenes (
            id, title, topic, level, summary, language,
            payload_json, source, status, validation_json,
            prompt_tokens, completion_tokens, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """.strip(),
        (
            scene_id,
            str(payload.get("title") or "")[:80],
            payload.get("topic"),
            payload.get("level"),
            payload.get("summary"),
            payload.get("language") or "en",
            json.dumps(payload, ensure_ascii=False),
            source,
            "unused",
            json.dumps(validation or {}, ensure_ascii=False),
            prompt_tokens,
            completion_tokens,
            utc_now(),
        ),
    )
    return scene_id


def load_seed_dir(conn: sqlite3.Connection, seed_dir: Path) -> dict[str, int]:
    """seed を DB に登録する（起動時に呼ぶ。既存は `seed_key` で同一視し追加しない）。"""
    result = {"loaded": 0, "skipped": 0, "invalid": 0}
    if not seed_dir.is_dir():
        return result
    for path in sorted(seed_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            result["invalid"] += 1
            continue
        payload = dict(payload)
        payload["seed_key"] = path.stem
        payload.setdefault("language", "en")
        key = str(payload["seed_key"])
        existing = one(
            conn,
            "SELECT id FROM scenes WHERE source = 'seed' AND json_extract(payload_json, '$.seed_key') = ?",
            (key,),
        )
        if existing is not None:
            result["skipped"] += 1
            continue
        insert_scene(conn, payload, SEED_SOURCE, {"source_file": path.name})
        result["loaded"] += 1
    return result


def count_by_status(conn: sqlite3.Connection, status: str, source: str | None = None) -> int:
    if source:
        return int(
            scalar(
                conn,
                "SELECT COUNT(*) FROM scenes WHERE status = ? AND source = ?",
                (status, source),
                0,
            )
        )
    return int(scalar(conn, "SELECT COUNT(*) FROM scenes WHERE status = ?", (status,), 0))


def find_scene(conn: sqlite3.Connection, scene_id: str):
    return one(conn, "SELECT * FROM scenes WHERE id = ?", (scene_id,))


def claim_next_scene(
    conn: sqlite3.Connection,
    level: str | None = None,
    speaker_count: int | None = None,
):
    """unused を 1 件選んで consumed にする（02 §4・取得時点で消費）。

    同一レベルのストックが尽きたら他レベルから拾う（03 §6「他レベルを返す」）。
    複数人要求は speakers の人数で絞る。生成シーンと seed が混在するときは生成シーンを先に出す
    （seed は LLM が使えないときのフォールバックなので、03 §9 の順序を守る）。
    """
    where, params = ["status = 'unused'"], []
    if level:
        where.append("level = ?")
        params.append(level)
    order = "ORDER BY (source = ?) DESC, created_at ASC LIMIT 40"
    sql = f"SELECT * FROM scenes WHERE {' AND '.join(where)} {order}"
    order_params = (*params, GENERATED_SOURCE)

    def acceptable(row) -> bool:
        if speaker_count is None:
            return True
        payload = parse_payload(row["payload_json"])
        return len(payload.get("speakers") or []) == speaker_count

    def claim(row):
        # 他の要求と二重に消費しないよう、更新できたときだけ採用する
        cur = conn.execute(
            "UPDATE scenes SET status = 'consumed', consumed_at = ? WHERE id = ? AND status = 'unused'",
            (utc_now(), row["id"]),
        )
        conn.commit()
        if cur.rowcount != 1:
            return None
        return one(conn, "SELECT * FROM scenes WHERE id = ?", (row["id"],))

    candidates = rows(conn, sql, order_params)
    for row in candidates:
        if acceptable(row):
            claimed = claim(row)
            if claimed is not None:
                return claimed

    if speaker_count is not None:
        # 人数指定が厳しすぎても会話は止めない（03 §6：同一レベルがなければ他レベルを提示するだけ）
        return None

    if level:
        other = rows(
            conn,
            f"SELECT * FROM scenes WHERE status = 'unused' {order}",
            (GENERATED_SOURCE,),
        )
        for row in other:
            claimed = claim(row)
            if claimed is not None:
                return claimed
    return None

def scene_row_or_404(conn: sqlite3.Connection, scene_id: str):
    row = find_scene(conn, scene_id)
    if row is None:
        raise ApiError("NOT_FOUND", f"シーン {scene_id} は存在しません")
    return row


# --- 語群（F4 で使う。保存のみここで面倒を見る） ------------------------------

def save_pools(conn: sqlite3.Connection, scene_id: str, pools: list[dict[str, Any]]) -> None:
    now = utc_now()
    for pool in pools:
        conn.execute(
            """
            INSERT INTO scene_word_pools (scene_id, turn_index, pool_json, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(scene_id, turn_index) DO UPDATE SET pool_json = excluded.pool_json
            """.strip(),
            (scene_id, int(pool["turnIndex"]), json.dumps(pool, ensure_ascii=False), now),
        )


def get_pool(conn: sqlite3.Connection, scene_id: str, turn_index: int) -> dict[str, Any] | None:
    row = one(
        conn,
        "SELECT pool_json FROM scene_word_pools WHERE scene_id = ? AND turn_index = ?",
        (scene_id, turn_index),
    )
    return None if row is None else json.loads(row["pool_json"])



def vocabulary_exclusion(conn: sqlite3.Connection, scene) -> frozenset[str]:
    """文脈語集合（06 §4 W5）。"""
    return scene_vocabulary_set(parse_payload(scene["payload_json"]))
