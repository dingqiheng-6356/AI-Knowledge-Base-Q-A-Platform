"""Unified error body and §6.4 status-code mapping."""

from __future__ import annotations

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.constants import (ERROR_CONFIG_ERROR, ERROR_EMBEDDING_SPACE_MISMATCH,
                           ERROR_LEASE_LOST, ERROR_MODEL_IDENTITY_UNVERIFIED)

CONFIG_CODES = frozenset({
    ERROR_CONFIG_ERROR, ERROR_EMBEDDING_SPACE_MISMATCH, "DIM_MISMATCH",
    "EMBEDDING_MODEL_MISMATCH", ERROR_MODEL_IDENTITY_UNVERIFIED,
    # "other issues": check_current_versions() reports a DB outage with its
    # own code; it must be 503 CONFIG, not 502 supplier failure.
    "DB_UNAVAILABLE",
})


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *,
                 retryable: bool = False, **extra):
        self.status, self.code, self.message = status, code, message
        self.retryable, self.extra = retryable, extra
        super().__init__(message)


def error_body(code: str, message: str, *, status: str = "error",
               retryable: bool = False, **extra) -> dict:
    body = {"status": status, "code": code, "message": message, "retryable": retryable}
    body.update(extra)
    return body


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status,
                        content=error_body(exc.code, exc.message,
                                           status="error" if exc.status < 500 else "failed",
                                           retryable=exc.retryable, **exc.extra))


async def validation_error_handler(request: Request,
                                   exc: RequestValidationError) -> JSONResponse:
    # §6.4: Pydantic structural validation failures stay 422.
    return JSONResponse(status_code=422,
                        content=error_body("INVALID_ARGUMENT", "request body validation failed",
                                           retryable=False))


def chat_http_status(result: dict) -> int:
    """Map the RAG service's structured result to the frozen HTTP matrix."""
    if result.get("ok"):
        return 200
    code = result.get("code")
    if code == "turn_in_progress":
        return 409
    if code == "NOT_FOUND":
        return 404
    if code in ("INVALID_ARGUMENT", "QUESTION_TOO_LONG"):
        return 400
    if code == ERROR_LEASE_LOST or result.get("error_kind") == "lease":
        return 409
    if result.get("error_kind") == "config" or code in CONFIG_CODES:
        return 503
    if result.get("status") == "failed":
        return 502
    return 500


def chat_error_body(result: dict) -> dict:
    status = "pending" if result.get("code") == "turn_in_progress" else "failed"
    body = error_body(result.get("code", "INTERNAL_ERROR"),
                      result.get("message", "chat failed"), status=status,
                      retryable=bool(result.get("retryable", False)))
    for key in ("message_id", "turn_id", "conversation_id"):
        if key in result:
            body[key] = result[key]
    return body


def chat_success_body(result: dict) -> dict:
    """Strict §6.4 success body: identical fields for first call and replay."""
    return {key: result[key] for key in
            ("message_id", "conversation_id", "turn_id", "status", "answer", "sources")}
