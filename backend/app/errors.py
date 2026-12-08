"""API エラー（04 §2.5）。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# code -> HTTP status（04 §2.5）
STATUS = {
    "LLM_UNREACHABLE": 503,
    "LLM_TIMEOUT": 504,
    "SCENE_VALIDATION_FAILED": 422,
    "NO_SCENE_AVAILABLE": 409,
    "TURN_MISMATCH": 409,
    "SESSION_NOT_RUNNING": 409,
    "ASR_UNAVAILABLE": 501,
    "NOT_FOUND": 404,
    "INVALID_REQUEST": 422,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable

    @property
    def status(self) -> int:
        return STATUS.get(self.code, 400)

    def to_body(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "retryable": self.retryable}}


def not_found(resource: str, resource_id: str) -> ApiError:
    return ApiError("NOT_FOUND", f"{resource} {resource_id} が見つかりません")


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.to_body())
