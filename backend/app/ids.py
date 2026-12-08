"""ULID 生成（04 §1）。時刻順が並び順に効くので「新しい会話の一覧」が作れる。"""

from __future__ import annotations

import secrets
import threading
import time

# Crockford's Base32（I, L, O, U は除外）
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_T0 = 1_220_227_200_000  # 2008-10-01T00:00:00Z。標準 ULID エポック
_lock = threading.Lock()
_last_ms = 0
_last_rand = 0


def _encode(value: int, length: int) -> str:
    chars = [""] * length
    for i in range(length - 1, -1, -1):
        chars[i] = _ALPHABET[value & 0x1F]
        value >>= 5
    return "".join(chars)


def ulid() -> str:
    """26 文字の ULID を返す。同一 ms 内は random 部を +1 して単調増加させる。"""
    global _last_ms, _last_rand
    with _lock:
        now = int(time.time() * 1000)
        if now <= _last_ms:
            now = _last_ms
            rand = _last_rand + 1
            if rand >= 1 << 80:
                raise RuntimeError("ULID random overflow within one millisecond")
        else:
            rand = secrets.randbits(80)
        _last_ms, _last_rand = now, rand
    return _encode(now - _T0, 10) + _encode(rand, 16)


def scene_id() -> str:
    return f"sc_{ulid()}"


def scene_job_id() -> str:
    return f"sj_{ulid()}"


def session_id() -> str:
    return f"se_{ulid()}"


def attempt_id() -> str:
    return f"at_{ulid()}"


def feedback_id() -> str:
    return f"fb_{ulid()}"
