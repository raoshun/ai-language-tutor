"""会話セッション API（04 §2.2 / §2.3 / §2.4）。

サーバーは進行位置、試行の最良採用（M4）、総合点だけを管理する。
採点そのものは `services/scoring/` の決定的な式が行い、ここでは呼ぶだけにする。

`turns/next` が `kind:"npc"` を返すとき、現在の位置から次のユーザーターンまでに
話される NPC の台詞をまとめて返す。ユーザーターンを通すまで `current_index` は
進まないので、取りこぼして再取得しても台詞が欠けない。
"""

from __future__ import annotations

from sqlite3 import Connection
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from .. import scene_payload as sp
from .. import scene_repository as sc
from .. import session_repository as repo
from ..config import get_settings
from ..db import get_db, one, utc_now
from ..errors import ApiError
from ..schemas import (
    AssembleAttempt,
    CreateSession,
    FinishRequest,
    HintRequest,
    ReadAloudAttempt,
    SkipAttempt,
)
from ..services.feedback import build_feedback
from ..services.pool import build_pool, public_pool
from ..services.scoring.assemble import score_assemble
from ..services.scoring.read_aloud import score_read_aloud

router = APIRouter(prefix="/sessions", tags=["sessions"])

AttemptInput = ReadAloudAttempt | AssembleAttempt | SkipAttempt


# ---------------------------------------------------------------- 内部ヘルパー


def scene_row_or_404(conn: Connection, scene_id: str):
    row = sc.find_scene(conn, scene_id)
    if row is None:
        raise ApiError("NOT_FOUND", f"シーン {scene_id} は存在しません")
    return row


def session_context(conn: Connection, session) -> tuple[Any, dict[str, Any], list[int]]:
    """(シーン行, ペイロード, ユーザー担当ターンの index 一覧)。"""
    row = scene_row_or_404(conn, session["scene_id"])
    payload = sp.parse_payload(row["payload_json"])
    return row, payload, repo.user_turn_indices(payload, session["user_speaker_id"])


def speaker_of(payload: dict[str, Any], speaker_id: str) -> dict[str, Any]:
    for item in payload.get("speakers") or []:
        if item.get("id") == speaker_id:
            return sp.speaker_camel(item)
    return {"id": speaker_id, "name": speaker_id, "roleLabel": None, "persona": None}


def to_public(conn: Connection, session) -> dict[str, Any]:
    scene = scene_row_or_404(conn, session["scene_id"])
    return {
        "id": session["id"],
        "app": session["app"],
        "sceneBrief": sp.scene_brief(scene, degraded=scene["source"] == "seed"),
        "userSpeakerId": session["user_speaker_id"],
        "currentIndex": int(session["current_index"]),
        "status": session["status"],
        "startedAt": session["started_at"],
        "finishedAt": session["finished_at"],
        "scoreTotal": session["score_total"],
        "lastResult": None,  # 04 §3.3: attempts を返したときだけ入れる
    }


def pool_for_turn(
    conn: Connection,
    session,
    payload: dict[str, Any],
    turn_index: int,
    lexicon,
) -> dict[str, Any] | None:
    """保存済みの語群を返す。無ければ作って保存する（作成忘れへの保険）。"""
    pool = sc.get_pool(conn, session["scene_id"], turn_index)
    if pool is not None:
        return pool
    settings = get_settings()
    answer = " ".join(sp.expected_words(payload, turn_index))
    if not answer:
        return None
    built = build_pool(
        session["scene_id"],
        turn_index,
        answer,
        sc.vocabulary_exclusion(conn, scene_row_or_404(conn, session["scene_id"])),
        lexicon,
        difficulty=settings.pool_difficulty,
    )
    sc.save_pools(conn, session["scene_id"], [built])
    conn.commit()
    return built


# ---------------------------------------------------------------- API


def create_session(body: CreateSession, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    if body.app not in ("speaking", "listening"):
        raise ApiError("INVALID_REQUEST", "app は speaking か listening を指定してください")
    scene = scene_row_or_404(conn, body.sceneId)
    payload = sp.parse_payload(scene["payload_json"])
    speaker_ids = [s.get("id") for s in payload.get("speakers") or []]
    if body.userSpeakerId not in speaker_ids:
        raise ApiError(
            "INVALID_REQUEST",
            f"話者 {body.userSpeakerId} はこのシーンにいません（{', '.join(map(str, speaker_ids))}）",
        )
    # `/scenes/next` が先行して consumed にしているので、ここでは「会話が既に無いこと」だけ見る
    existing = one(conn, "SELECT 1 FROM sessions WHERE scene_id = ?", (scene["id"],))
    if existing is not None:
        raise ApiError("INVALID_REQUEST", "このシーンではすでに会話が作られています")

    session = repo.create_session(conn, body.app, scene["id"], body.userSpeakerId)
    conn.execute(
        "UPDATE scenes SET status = 'consumed', consumed_at = COALESCE(consumed_at, ?) WHERE id = ?",
        (utc_now(), scene["id"]),
    )
    conn.commit()
    return to_public(conn, session)


def get_session(session_id: str, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    session = repo.session_row_or_404(conn, session_id)
    if session is None:
        raise ApiError("NOT_FOUND", f"セッション {session_id} は存在しません")
    return to_public(conn, session)


def abandon_session(session_id: str, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> None:
    session = repo.require_running(conn, session_id)
    _, _, user_indices = session_context(conn, session)
    repo.abandon(conn, session_id, repo.recompute_score_total(conn, session_id, user_indices))
    conn.commit()


def next_turn(session_id: str, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    """次のターンを返す。ユーザーターンを 1 回以上試行済みならそこを通過して進む。"""
    session = repo.require_running(conn, session_id)
    _, payload, user_indices = session_context(conn, session)
    if not user_indices:
        raise ApiError("INVALID_REQUEST", "このシーンにはユーザーのターンがありません")

    index = int(session["current_index"])
    # 試行済みのユーザーターンをまとめて通過する
    while index in user_indices and repo.attempts_of_turn(conn, session_id, index):
        index += 1

    next_user = next((i for i in user_indices if i >= index), None)
    if next_user is None:
        if index != int(session["current_index"]):
            repo.set_current_index(conn, session_id, index)
            conn.commit()
        return {"kind": "done", "reason": "complete"}

    scene_turns = []
    for i in range(index, next_user):
        turn = sp.turn_at(payload, i)
        if turn is None:
            continue
        scene_turns.append(
            {
                "turnIndex": int(turn.get("index") or i),
                "speaker": speaker_of(payload, str(turn.get("speaker_id") or "")),
                "audioUrl": None,  # 04 §5.1: TTS を作らないので常に null
                "ja": turn.get("ja"),
                "text": turn.get("text"),
                "stageNote": turn.get("stage_note"),
            }
        )
    if scene_turns:
        # NPC 区間を進めておくと、次からユーザーターンだけ返せる
        repo.set_current_index(conn, session_id, next_user)
        conn.commit()
        return {"kind": "npc", "scene": scene_turns, "nextUserIndex": next_user}

    turn = sp.turn_at(payload, next_user)
    assert turn is not None
    if session["app"] == "speaking":
        turn_body = {
            "turnIndex": next_user,
            "text": turn.get("text"),
            "ja": turn.get("ja"),
            "stageNote": turn.get("stage_note"),
        }
    else:
        pool = pool_for_turn(conn, session, payload, next_user, request.app.state.lexicon)
        turn_body = {
            "turnIndex": next_user,
            "audioUrl": None,  # 04 §5.1
            "expectedWordCount": len(sp.expected_words(payload, next_user)),
            "wordPool": public_pool(pool) if pool else None,
            "hintSlots": [s["slot"] for s in (pool or {}).get("slotPos") or []],
        }
        # listening のユーザーターンに本文は一切入れない（04 §3.3 のシークレット表）
    return {"kind": "user", "turn": turn_body}


def submit_attempt(session_id: str, body: AttemptInput, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    """1 試行を保存し、`ScoringResult` をそのまま返す（04 §2.4）。"""
    session = repo.require_running(conn, session_id)
    _, payload, user_indices = session_context(conn, session)

    turn_index = int(body.turnIndex)
    current = int(session["current_index"])
    # 1 つ前のターンへの送信は「さっき通したターンのやり直し」として許す（M4 は
    # 最高得点採用）。それ以外はずれたターンなので 409 を返し、クライアントは
    # turns/next を取り直して復旧する（04 §2.5 の TURN_MISMATCH の意味）
    if turn_index not in (current, current - 1):
        raise ApiError(
            "TURN_MISMATCH",
            f"現在はターン {current} です（送信: {turn_index}）。turns/next を取り直してください",
            retryable=True,
        )
    if turn_index not in user_indices:
        raise ApiError("INVALID_REQUEST", f"ターン {turn_index} はユーザーのターンではありません")

    expected = sp.expected_text(payload, turn_index)
    attempt = body.model_dump(exclude={"kind"})
    duration_ms = None
    if isinstance(body, ReadAloudAttempt):
        result = score_read_aloud(attempt, expected)
        duration_ms = int(body.audioDurationMs or 0)
    elif isinstance(body, AssembleAttempt):
        pool = pool_for_turn(conn, session, payload, turn_index, request.app.state.lexicon)
        result = score_assemble(attempt, expected, pool)
        duration_ms = int(body.msElapsed or 0)
    else:
        result = {"score": 0, "breakdown": {}, "detail": {"skipped": True}, "accepted": True}

    result["nextIndex"] = turn_index + 1 if result.get("accepted") else turn_index
    repo.record_attempt(
        conn, session_id, turn_index, body.kind, attempt, result, duration_ms=duration_ms
    )
    if result["accepted"] and turn_index == current:
        repo.set_current_index(conn, session_id, turn_index + 1)
    elif result["accepted"]:
        repo.set_current_index(conn, session_id, max(current, turn_index + 1))
    conn.commit()
    return result


def finish_session(session_id: str, body: FinishRequest, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    """会話を終えて振り返りを 1 枚返す（04 §2.4）。

    同期エンドポイントにしている。LLM を呼ぶのはここだけで、ブロッキング版
    （`complete_text_sync`）を使う。非同期にすると、リクエストを処理中の event
    loop の中で別の loop を回すことになっていた。
    """
    session = repo.require_running(conn, session_id)
    scene, _, user_indices = session_context(conn, session)
    title, _ = sp.title_and_summary(scene)
    total = repo.recompute_score_total(conn, session_id, user_indices)

    kind = "read_aloud" if session["app"] == "speaking" else "assemble"
    attempts = []
    for index in user_indices:
        best = repo.best_result(conn, session_id, index)
        if best is not None:
            # services.feedback が欲しがる形（kind / score / breakdown / detail）に寄せる
            attempts.append(
                {
                    "kind": kind,
                    "turnIndex": index,
                    "score": best.get("score"),
                    "breakdown": best.get("breakdown") or {},
                    "detail": best.get("detail") or {},
                }
            )

    settings = get_settings()
    llm = None
    if settings.feedback_llm_enabled:
        client = getattr(request.app.state, "llm", None)

        def llm(prompt: str) -> str:
            assert client is not None
            return client.complete_text_sync(prompt)

    feedback = build_feedback(session["app"], title, attempts, reason=body.reason, llm=llm)
    repo.insert_feedback(conn, session_id, feedback["body"])
    repo.finish(conn, session_id, total)
    conn.commit()
    return feedback


def get_hint(session_id: str, body: HintRequest, request: Request, conn: Annotated[Connection, Depends(get_db)]) -> dict[str, Any]:
    """ヒント 1 つの内容を返す（06 §7）。

    サーバーにヒント使用の状態は持たない。使用歴は attempts の
    `hintsUsed` / `hintBreakdown` に乗り、採点側がそこから減点を数え直す（M4 と一致）。
    `reveal`（台本全文）を返すのはユーザー担当ターンだけ。
    """
    session = repo.require_running(conn, session_id)
    _, payload, user_indices = session_context(conn, session)
    turn_index = int(body.turnIndex)
    if turn_index not in user_indices:
        raise ApiError("INVALID_REQUEST", f"ヒントはユーザー担当ターンだけで使えます（{turn_index}）")

    words = sp.expected_words(payload, turn_index)
    turn = sp.turn_at(payload, turn_index) or {}
    slot = int(body.slot or 0)
    value: Any = None
    if body.hint == "translation":
        value = turn.get("ja")
    elif body.hint == "reveal":
        value = turn.get("text")
    elif body.hint == "slow":
        value = None  # 実際の遅延再生はクライアント側の再生処理
    elif body.hint == "pos":
        word = words[slot] if slot < len(words) else ""
        lexicon = getattr(request.app.state, "lexicon", None)
        value = lexicon.pos_of(word) if lexicon is not None else None
    else:  # headWord
        word = words[slot] if slot < len(words) else ""
        value = word[:1]
    return {"hint": body.hint, "slot": slot, "value": value}


# ---------------------------------------------------------------- ルート登録
# 関数を素で書いてここにまとめて貼る。デコレータを関数に直接付けると、
# 検証の並び（404 → 409 → 採点）が読みづらくなるため。

router.add_api_route("", create_session, methods=["POST"], status_code=201)
router.add_api_route("/{session_id}", get_session, methods=["GET"])
router.add_api_route("/{session_id}/abandon", abandon_session, methods=["POST"], status_code=204)
router.add_api_route("/{session_id}/turns/next", next_turn, methods=["GET"])
router.add_api_route("/{session_id}/attempts", submit_attempt, methods=["POST"])
router.add_api_route("/{session_id}/finish", finish_session, methods=["POST"])
router.add_api_route("/{session_id}/hints", get_hint, methods=["POST"])
