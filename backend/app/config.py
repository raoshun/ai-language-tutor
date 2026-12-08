"""環境変数による設定（07 §3）。

相対パスはすべてリポジトリルート基準で解決する。uvicorn をルートからでも backend/ からでも
起動できるようにするため、および pytest のカレントに依存しないため、CWD は使わない。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw not in (None, "") else default


def _path(name: str, default: str | Path) -> Path:
    raw = os.environ.get(name) or str(default)
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (REPO_ROOT / p).resolve()


@dataclass(frozen=True)
class Settings:
    api_host: str = field(default_factory=lambda: os.environ.get("API_HOST", "127.0.0.1"))
    api_port: int = field(default_factory=lambda: _int("API_PORT", 8000))

    db_path: Path = field(default_factory=lambda: _path("DB_PATH", "var/app.db"))
    migrations_dir: Path = field(default_factory=lambda: _path("MIGRATIONS_DIR", "backend/migrations"))
    seed_dir: Path = field(default_factory=lambda: _path("SEED_DIR", "seeds"))
    content_dir: Path = field(default_factory=lambda: _path("CONTENT_DIR", "content"))

    llm_base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL", "http://192.168.11.45:8080/v1"))
    llm_model: str = field(
        default_factory=lambda: os.environ.get("LLM_MODEL", "qwen3.8-flash-next-unsloth-ud-iq4_xs")
    )
    llm_connect_timeout_s: float = field(default_factory=lambda: _float("LLM_CONNECT_TIMEOUT_S", 10.0))
    llm_read_timeout_s: float = field(default_factory=lambda: _float("LLM_READ_TIMEOUT_S", 180.0))
    llm_max_parallel: int = field(default_factory=lambda: _int("LLM_MAX_PARALLEL", 1))
    llm_warmup_at_start: bool = field(default_factory=lambda: _bool("LLM_WARMUP_AT_START", True))

    scene_bank_target: int = field(default_factory=lambda: _int("SCENE_BANK_TARGET", 6))
    scene_max_total: int = field(default_factory=lambda: _int("SCENE_MAX_TOTAL", 120))

    pool_difficulty: str = field(default_factory=lambda: os.environ.get("POOL_DIFFICULTY", "normal"))
    feedback_llm_enabled: bool = field(default_factory=lambda: _bool("FEEDBACK_LLM_ENABLED", True))

    # 開発時の CORS 元（07 §2）。カンマ区切りで上書き可。
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip()
            for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
            if o.strip()
        )
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings_cache() -> None:
    """テストで環境変数を書き換えたときに呼ぶ。"""
    global _settings
    _settings = None
