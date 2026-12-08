"""バックエンドのエントリポイント（07 §2）。

起動時に DB をマイグレーションして seed を登録し、状態（設定・DB パス・LLM クライアント・語彙データ）はすべて `app.state` に置く。
`get_settings()` は `create_app()` で一度だけ読み、以後は `app.state.settings` を参照する。
テストで環境変数を差し替えたときに、キャッシュ済みの設定と DB パスがずれないため。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .db import init_db
from .errors import install_error_handlers
from .llm_client import LLMClient
from .routers import health, history, scenes, sessions
from .scene_repository import load_seed_dir
from .services.lexicon import load_lexicon

logger = logging.getLogger("app")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = init_db(settings)
        app.state.db_conn = conn
        result = load_seed_dir(conn, settings.seed_dir)
        logger.info(
            "seed 登録: 追加 %(loaded)d 件、既存 %(skipped)d 件、不正 %(invalid)d 件",
            result,
        )
        yield
        conn.close()

    app = FastAPI(title="Conversation Practice API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db_path = settings.db_path
    app.state.llm = LLMClient(settings)
    app.state.llm_reachable = False
    app.state.lexicon = load_lexicon(str(settings.content_dir))

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)

    api = "/api/v1"
    app.include_router(health.router, prefix=api)
    app.include_router(scenes.router, prefix=api)
    app.include_router(sessions.router, prefix=api)
    app.include_router(history.router, prefix=api)

    @app.get("/")
    def root() -> JSONResponse:
        return JSONResponse({"name": "conversation-practice-api", "docs": "/docs", "api": api})

    return app


app = create_app()
