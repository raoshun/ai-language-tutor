"""テスト用のアプリ作成。ローカル LLM サーバには触れない（FEEDBACK_LLM_ENABLED=false）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("FEEDBACK_LLM_ENABLED", "false")
    monkeypatch.setenv("SEED_DIR", "seeds")

    from app.config import reset_settings_cache

    reset_settings_cache()
    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client

    reset_settings_cache()


@pytest.fixture()
def scene_id(client) -> str:
    """seed から未消費シーンを 1 件取り出す（04 §2.2）。"""
    r = client.get("/api/v1/scenes/next", params={"level": "A2"})
    assert r.status_code == 200, r.text
    return r.json()["sceneId"]


def next_user_turn(client, session_id: str) -> dict:
    """NPC ターンを再生しつつ、次のユーザーターン本体を返すヘルパー。"""
    for _ in range(60):
        r = client.get(f"/api/v1/sessions/{session_id}/turns/next")
        assert r.status_code == 200, r.text
        body = r.json()
        if body["kind"] == "user":
            return body["turn"]
        if body["kind"] == "done":
            pytest.fail("ユーザーターンがすべて終わった後に呼ばれています")
    pytest.fail("ユーザーターンが現れません")
