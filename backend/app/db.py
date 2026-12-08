"""SQLite 接続（stdlib `sqlite3` + 生 SQL。ORM は使わない — 04 §4）。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Request

from .config import Settings, get_settings


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    in_memory = str(db_path) == ":memory:"
    # オートコミット。トランザクションは明示的に書く。
    # 接続はリクエスト単位で開閉する。FastAPI は依存解決と同期エンドポイントを
    # 別のスレッドで走らせることがあるため、スレッドチェックは無効にする
    # （接続をリクエスト間で共有することはしない）。
    conn = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not in_memory:
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  name       TEXT PRIMARY KEY,
  applied_at TEXT NOT NULL
);
"""


def apply_migrations(conn: sqlite3.Connection, migrations_dir: Path) -> list[str]:
    """未適用の .sql を名前順に流し込む。適用済みファイル名を返す。"""
    conn.execute(_MIGRATIONS_TABLE)
    applied = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
    done: list[str] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        if path.name in applied:
            continue
        # `executescript` は開始済みトランザクションを暗黙COMMITするので、
        # 明示的な BEGIN/COMMIT で囲まない（囲むとROLLBACKできず元エラーが消える）。
        try:
            conn.executescript(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
                (path.name, utc_now()),
            )
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        done.append(path.name)
    return done


def init_db(settings: Settings | None = None) -> sqlite3.Connection:
    settings = settings or get_settings()
    conn = make_connection(settings.db_path)
    apply_migrations(conn, settings.migrations_dir)
    return conn


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    """リクエストごとに接続を開く（sqlite3 接続はスレッド安全ではないため共有しない）。"""
    conn = make_connection(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


def rows(conn: sqlite3.Connection, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, tuple(params)).fetchall()


def one(conn: sqlite3.Connection, sql: str, params: Iterable = ()) -> sqlite3.Row | None:
    return conn.execute(sql, tuple(params)).fetchone()


def scalar(conn: sqlite3.Connection, sql: str, params: Iterable = (), default=None):
    r = one(conn, sql, params)
    return default if r is None else r[0]


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return one(conn, "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)) is not None
