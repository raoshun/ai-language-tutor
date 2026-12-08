"""DialogueScene payload（snake_case、03 §4）の読み出しと API 変換。

保存形式は LLM 出力のまま（snake_case）。キャメルケースの変換はこのモジュールだけを
経由させ、クライアントに snake_case を漏らさない（04 §2 冒頭）。
`payload_json` をパースした結果はプロセス内でキャッシュする。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from .services.text import normalize_word

_TOKEN_RE = re.compile(r"[A-Za-z’']+")


def parse_payload(payload_json: str | dict[str, Any]) -> dict[str, Any]:
    """payload をパースする。同じ文字列オブジェクトなら再パースを避ける。"""
    if isinstance(payload_json, dict):
        return payload_json
    return _cached_parse(payload_json)


@lru_cache(maxsize=256)
def _cached_parse(payload_json: str) -> dict[str, Any]:
    return json.loads(payload_json)


def speakers(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return list(payload.get("speakers") or [])


def turns(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return list(payload.get("turns") or [])


def turn_at(payload: dict[str, Any], index: int) -> dict[str, Any] | None:
    for t in turns(payload):
        if t.get("index") == index:
            return t
    return None


def first_user_index(payload: dict[str, Any], user_speaker_id: str) -> int:
    """ユーザー役割の最初のターン位置。NPC が 1 分以上話す形で始まることを保証する（02 §5）。"""
    for t in turns(payload):
        if t.get("speaker_id") == user_speaker_id:
            return int(t.get("index") or 0)
    return len(turns(payload))


def speaker_camel(sp: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": sp.get("id"),
        "name": sp.get("name"),
        "roleLabel": sp.get("role_label"),
        "persona": sp.get("persona"),
    }


def vocabulary_camel(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"word": v.get("word"), "meaningJa": v.get("meaning_ja")}
        for v in (payload.get("vocabulary") or [])
    ]


def warnings_from(validation_json: str | None) -> list[str]:
    if not validation_json:
        return []
    try:
        v = json.loads(validation_json)
    except json.JSONDecodeError:
        return []
    return [str(w) for w in (v.get("warnings") or [])]


def scene_brief(row, degraded: bool = False) -> dict[str, Any]:
    """SceneOffer（04 §3.1）。台本は一切含まない。"""
    payload = parse_payload(row["payload_json"])
    return {
        "sceneId": row["id"],
        "title": row["title"],
        "level": row["level"],
        "speakers": [speaker_camel(sp) for sp in speakers(payload)],
        "turnCount": len(turns(payload)),
        "degraded": degraded,
    }


def scene_public(row, degraded: bool = False) -> dict[str, Any]:
    """ScenePublic（04 §3.1）。`turns[].text` は常に返さないため turnCount だけ出す。"""
    payload = parse_payload(row["payload_json"])
    return {
        "id": row["id"],
        "title": row["title"],
        "topic": row["topic"],
        "level": row["level"],
        "summary": row["summary"] or "",
        "language": row["language"] or "en",
        "speakers": [speaker_camel(sp) for sp in speakers(payload)],
        "vocabulary": vocabulary_camel(payload),
        "turnCount": len(turns(payload)),
        "warnings": warnings_from(row["validation_json"]),
        "degraded": degraded,
    }


def expected_text(payload: dict[str, Any], index: int) -> str:
    t = turn_at(payload, index)
    return str((t or {}).get("text") or "")


def expected_words(payload: dict[str, Any], index: int) -> list[str]:
    """正解文の語列（標点は保持、大文字は小文字化）。06 §3 §5 の `A` に対応。"""
    text = expected_text(payload, index)
    return [normalize_word(m.group(0)) for m in _TOKEN_RE.finditer(text)]


def scene_vocabulary_set(payload: dict[str, Any]) -> frozenset[str]:
    """シーン語彙集合（文脈語・回答語・vocabulary）。語群ノイズの除外に使う（06 §4 W5）。

    03 §7 の `base_words_json` は作らない。ランタイム導出が正（04 §1 に準拠）。
    """
    words: set[str] = set()
    for t in turns(payload):
        for m in _TOKEN_RE.finditer(str(t.get("text") or "")):
            words.add(normalize_word(m.group(0)))
    for v in payload.get("vocabulary") or []:
        w = normalize_word(str(v.get("word") or ""))
        if w:
            words.add(w)
    for sp in speakers(payload):
        # 呼び名（"Alex" 等）がノイズとして混入しないように除く
        for m in _TOKEN_RE.finditer(str(sp.get("name") or "")):
            words.add(normalize_word(m.group(0)))
    return frozenset(words)


def title_and_summary(row) -> tuple[str, str]:
    return str(row["title"]), str(row["summary"] or "")
