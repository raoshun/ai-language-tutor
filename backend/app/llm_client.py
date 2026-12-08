"""OpenAI 互換のローカル LLM サーバを呼ぶ薄いクライアント（01 §3 / 03 §4）。

生成は 1 シーン 80〜150 s かかる（01 §3 の実測）。同期処理の中に閉じ込めると
他のリクエストを止めるので、`async` で書き、同時度はセマフォ 1 に絞る（03 §5）。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from .config import Settings


class LLMError(Exception):
    """LLM が使えないこと。`code` は 04 §2.5 のエラーコードを入れる。"""

    def __init__(self, code: str, message: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class LLMClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._semaphore = asyncio.Semaphore(max(1, settings.llm_max_parallel))

    @property
    def models_url(self) -> str:
        base = self.settings.llm_base_url.rstrip("/")
        return base if base.endswith("/models") else f"{base}/models"

    async def reachable(self, timeout: float = 3.0) -> bool:
        """モデル一覧が取れるか。`/health` 用（04 §2.1）。"""
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(self.models_url)
        except (httpx.HTTPError, OSError):
            return False
        return resp.status_code < 400

    async def complete(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.9,
        max_tokens: int = 2600,
        json_schema: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> tuple[str, dict[str, int | float]]:
        """1 回呼んで `(content, usage)` を返す。usage に `seconds` も入れる。

        `finish_reason == "length"` は切り詰めなので `LLMError` に変換する（03 §4）。
        """
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_schema:
            payload["response_format"] = json_schema
        read = timeout or self.settings.llm_read_timeout_s
        import time

        started = time.monotonic()
        async with self._semaphore:
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(read, connect=self.settings.llm_connect_timeout_s)
                ) as client:
                    resp = await client.post(
                        f"{self.settings.llm_base_url.rstrip('/')}/chat/completions",
                        json=payload,
                    )
            except httpx.TimeoutException as exc:
                raise LLMError("LLM_TIMEOUT", f"生成が {read:.0f} s を超えました") from exc
            except (httpx.HTTPError, OSError) as exc:
                raise LLMError("LLM_UNREACHABLE", "LLM サーバに接続できません") from exc

        if resp.status_code >= 400:
            raise LLMError("LLM_UNREACHABLE", f"LLM サーバがエラーを返しました（{resp.status_code}）")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("LLM_UNREACHABLE", "LLM の応答に本文がありません")
        choice = choices[0]
        if choice.get("finish_reason") == "length":
            raise LLMError("SCENE_VALIDATION_FAILED", "生成が語数上限で途切れました")
        message = choice.get("message") or {}
        content = message.get("content") or ""
        usage = dict(data.get("usage") or {})
        usage["seconds"] = round(time.monotonic() - started, 1)
        return content, usage

    def complete_text_sync(self, prompt: str, max_tokens: int = 420) -> str:
        """終了時の振り返りなど、ブロッキング可能な場所から 1 回呼ぶ同期版。"""
        payload = {
            "model": self.settings.llm_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.6,
            "max_tokens": max_tokens,
        }
        try:
            with httpx.Client(
                timeout=httpx.Timeout(60.0, connect=self.settings.llm_connect_timeout_s)
            ) as client:
                resp = client.post(
                    f"{self.settings.llm_base_url.rstrip('/')}/chat/completions", json=payload
                )
        except (httpx.HTTPError, OSError) as exc:
            raise LLMError("LLM_UNREACHABLE", "LLM サーバに接続できません") from exc
        if resp.status_code >= 400:
            raise LLMError("LLM_UNREACHABLE", f"LLM サーバがエラーを返しました（{resp.status_code}）")
        choices = (resp.json() or {}).get("choices") or []
        if not choices:
            raise LLMError("LLM_UNREACHABLE", "LLM の応答に本文がありません")
        return str((choices[0].get("message") or {}).get("content") or "")

    async def complete_json(
        self, messages: list[dict[str, str]], **kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, int | float]]:
        """JSON 1 個を期待する終了系（振り返りなど。strict スキーマなしで使える）。"""
        content, usage = await self.complete(messages, temperature=kwargs.pop("temperature", 0.6), **kwargs)
        return parse_json_object(content), usage


def parse_json_object(content: str) -> dict[str, Any]:
    """応答本文から JSON オブジェクト 1 個を取り出す。

    コードフェンスや前置きが付くことがあるため、最初の `{` から対応する `}` までを拾う。
    """
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    start = text.find("{")
    if start < 0:
        raise LLMError("SCENE_VALIDATION_FAILED", "LLM 応答に JSON がありません")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    value = json.loads(text[start : i + 1])
                except json.JSONDecodeError as exc:
                    raise LLMError("SCENE_VALIDATION_FAILED", "LLM 応答の JSON が壊れています") from exc
                if not isinstance(value, dict):
                    raise LLMError("SCENE_VALIDATION_FAILED", "LLM 応答がオブジェクトではありません")
                return value
    raise LLMError("SCENE_VALIDATION_FAILED", "LLM 応答の JSON が途中で終わっています")
