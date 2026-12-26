"""Minimal JWT (HS256) + HttpOnly cookie auth, stdlib only (§6.1).

student_id is derived ONLY from a verified token. There is no registration and
no implicit account creation; accounts are provisioned by the maintainer CLI.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Request
from sqlalchemy import text

from app.api.errors import ApiError
from app.api.state import auth_config, get_engine


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _signature(signing_input: str, secret: str) -> str:
    return _b64(hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"),
                         hashlib.sha256).digest())


def issue_token(student_id: int, username: str) -> str:
    cfg = auth_config()
    now = int(time.time())
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"sub": str(student_id), "username": username,
                               "iat": now, "exp": now + cfg["ttl"]},
                              separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}"
    return f"{signing_input}.{_signature(signing_input, cfg['secret'])}"


def verify_token(token: str) -> dict:
    cfg = auth_config()
    parts = token.split(".")
    if len(parts) != 3:
        raise ApiError(401, "UNAUTHENTICATED", "invalid session token")
    signing_input = f"{parts[0]}.{parts[1]}"
    if not hmac.compare_digest(_signature(signing_input, cfg["secret"]), parts[2]):
        raise ApiError(401, "UNAUTHENTICATED", "invalid session token")
    try:
        header = json.loads(_unb64(parts[0]))
        payload = json.loads(_unb64(parts[1]))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ApiError(401, "UNAUTHENTICATED", "invalid session token") from exc
    if header.get("alg") != "HS256" or int(payload.get("exp", 0)) <= int(time.time()):
        raise ApiError(401, "UNAUTHENTICATED", "session expired or invalid")
    return payload


def current_student(request: Request) -> dict:
    cfg = auth_config()
    token = request.cookies.get(cfg["cookie_name"])
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "login required")
    payload = verify_token(token)
    try:
        student_id = int(payload["sub"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ApiError(401, "UNAUTHENTICATED", "invalid token subject") from exc
    with get_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT id, username, display_name, is_active FROM students WHERE id=:s
        """), {"s": student_id}).mappings().first()
    if row is None or not row["is_active"]:
        raise ApiError(401, "UNAUTHENTICATED", "account inactive or missing")
    return {"student_id": row["id"], "username": row["username"],
            "display_name": row["display_name"]}
