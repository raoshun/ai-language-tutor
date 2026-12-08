"""リクエストボディ（04 §3.3）。レスポンスは dict で組み、 camelCase を明示する。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AppKind = Literal["speaking", "listening"]
AsrProvider = Literal["webspeech", "whisper-local", "none"]
AttemptMode = Literal["asr", "self_eval", "none"]
HintType = Literal["headWord", "translation", "pos", "slow", "reveal"]


class CreateSession(BaseModel):
    app: AppKind
    sceneId: str
    userSpeakerId: str


class ReadAloudAttempt(BaseModel):
    kind: Literal["read_aloud"]
    turnIndex: int
    asrText: str = ""
    asrProvider: AsrProvider = "none"
    mode: AttemptMode = "asr"
    audioDurationMs: int = 0
    silenceGapsMs: list[int | None] = Field(default_factory=list)
    selfRating: Literal["low", "ok", "good"] | None = None
    recordedAt: str | None = None


class AssembleAttempt(BaseModel):
    kind: Literal["assemble"]
    turnIndex: int
    pickedTokens: list[dict[str, object]] = Field(default_factory=list)
    hintsUsed: int = 0
    msElapsed: int = 0
    # ヒント使用の内訳（06 §7）。`headWord` は回数、他は 0/1。
    # `reveal`（正解表示）が立っているターンはサーバ側で 40 点に上限をかける。
    hintBreakdown: dict[str, int] = Field(default_factory=dict)


class SkipAttempt(BaseModel):
    kind: Literal["skip"]
    turnIndex: int


class HintRequest(BaseModel):
    turnIndex: int
    hint: HintType
    slot: int | None = None


class FinishRequest(BaseModel):
    reason: Literal["user", "complete"] = "complete"
