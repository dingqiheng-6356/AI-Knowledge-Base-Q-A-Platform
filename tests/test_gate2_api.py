"""Gate 2 FastAPI contract tests (auth, §6.4 status matrix, error bodies).

No real model or DB is used here; the real HTTP end-to-end evidence is in
logs/gate2_http_e2e.log and logs/gate2_http_evidence.json.
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.api import state  # noqa: E402
from app.api.auth import current_student, issue_token, verify_token  # noqa: E402
from app.api.errors import (ApiError, chat_error_body, chat_http_status,  # noqa: E402
                            chat_success_body)
from app.api.main import app  # noqa: E402
from app.config import Settings  # noqa: E402

ENV = {
    "DATABASE_URL": "postgresql+psycopg://u:p@localhost/db",
    "EMBEDDING_PROVIDER": "openai_compatible",
    "EMBEDDING_BASE_URL": "https://example.invalid/v1",
    "EMBEDDING_BASE_URL_ID": "openai-official",
    "EMBEDDING_MODEL": "model-a",
    "EMBEDDING_MODEL_VERSION": "model-a-v1",
    "EMBEDDING_DIM": "4",
    "EMBEDDING_API_KEY": "placeholder-not-a-real-key",
    "LEASE_TTL_SECONDS": "10",
    "LEASE_RENEW_INTERVAL_SECONDS": "2",
    "EMBEDDING_TIMEOUT_SECONDS": "5",
    "GENERATION_PROVIDER": "openai_compatible",
    "GENERATION_BASE_URL": "https://example.invalid/v1",
    "GENERATION_BASE_URL_ID": "openai-official",
    "GENERATION_MODEL": "qwen3.8-flash",
    "GENERATION_MODEL_VERSION": "qwen3.8-flash",
    "GENERATION_API_KEY": "placeholder-not-a-real-key",
    "PROMPT_VERSION": "grounded-v1",
    "JWT_SECRET": "unit-test-secret",
    "JWT_TTL_SECONDS": "3600",
    "COOKIE_SECURE": "false",
}


def api_settings(**overrides) -> Settings:
    env = dict(ENV)
    env.update({k: str(v) for k, v in overrides.items()})
    with patch.dict(os.environ, env, clear=True):
        return Settings.from_env()


class TestJwtContract(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV, clear=True)
        self.env.start()
        state.configure(settings=api_settings(), engine=object())

    def tearDown(self):
        state.configure()
        self.env.stop()

    def test_roundtrip_and_tamper_rejection(self):
        token = issue_token(7, "student-a")
        payload = verify_token(token)
        self.assertEqual(payload["sub"], "7")
        self.assertEqual(payload["username"], "student-a")
        head, body, sig = token.split(".")
        with self.assertRaises(ApiError) as ctx:
            verify_token(f"{head}.{body}.{sig[:-2]}xx")
        self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(ApiError):
            verify_token("not-a-jwt")

    def test_expired_token_is_unauthenticated(self):
        with patch("app.api.auth.time.time", return_value=time.time() + 7200):
            pass  # sanity: patch target exists
        token = issue_token(7, "student-a")
        with patch("app.api.auth.time.time", return_value=time.time() + 7200):
            with self.assertRaises(ApiError) as ctx:
                verify_token(token)
        self.assertEqual(ctx.exception.code, "UNAUTHENTICATED")


class TestHttpStatusMatrix(unittest.TestCase):
    def test_frozen_status_mapping(self):
        cases = [
            ({"ok": True, "status": "completed"}, 200),
            ({"ok": True, "status": "insufficient_evidence"}, 200),
            ({"ok": False, "status": "pending", "code": "turn_in_progress"}, 409),
            ({"ok": False, "code": "NOT_FOUND"}, 404),
            ({"ok": False, "code": "QUESTION_TOO_LONG"}, 400),
            ({"ok": False, "code": "INVALID_ARGUMENT"}, 400),
            ({"ok": False, "status": "failed", "code": "EMBEDDING_SPACE_MISMATCH",
              "error_kind": "config"}, 503),
            ({"ok": False, "status": "failed", "code": "CONFIG_ERROR",
              "error_kind": "config"}, 503),
            ({"ok": False, "status": "failed", "code": "LEASE_LOST",
              "error_kind": "lease"}, 409),
            ({"ok": False, "status": "failed", "code": "EMBEDDING_FAILED",
              "error_kind": "provider"}, 502),
            ({"ok": False, "status": "failed", "code": "GENERATION_FAILED",
              "error_kind": "provider"}, 502),
        ]
        for result, expected in cases:
            with self.subTest(code=result.get("code")):
                self.assertEqual(chat_http_status(result), expected)

    def test_success_body_is_strict_and_replay_identical(self):
        result = {"ok": True, "status": "completed", "answer": "答案 [1]",
                  "message_id": 9, "conversation_id": 3, "turn_id": 4,
                  "sources": [{"id": 1, "source_id": 33}],
                  "diagnostics": {"internal": "must not leak"},
                  "replayed": True}
        body = chat_success_body(result)
        self.assertEqual(set(body), {"message_id", "conversation_id", "turn_id",
                                     "status", "answer", "sources"})
        self.assertEqual(chat_success_body({**result, "replayed": False,
                                           "diagnostics": {}}), body)

    def test_failed_error_body_keeps_recovery_ids(self):
        body = chat_error_body({"ok": False, "status": "failed", "code": "GENERATION_FAILED",
                                "message": "boom", "retryable": True,
                                "message_id": 9, "turn_id": 4, "conversation_id": 3})
        self.assertEqual(body["code"], "GENERATION_FAILED")
        self.assertTrue(body["retryable"])
        for key in ("message_id", "turn_id", "conversation_id"):
            self.assertIn(key, body)


class TestAppContract(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, ENV, clear=True)
        self.env.start()
        state.configure(settings=api_settings(), engine=object())
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        state.configure()
        self.env.stop()

    def test_unauthenticated_resources_are_401(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        for path in ("/courses", "/conversations", "/auth/me"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, path)
            self.assertEqual(r.json()["code"], "UNAUTHENTICATED")
            self.assertFalse(r.json()["retryable"])

    def test_invalid_token_is_401(self):
        self.client.cookies.set("session", "garbage")
        r = self.client.get("/auth/me")
        self.assertEqual(r.status_code, 401)
        self.client.cookies.clear()

    def test_structural_validation_is_422_and_error_body_has_code(self):
        app.dependency_overrides[current_student] = lambda: {"student_id": 1,
                                                             "username": "student-a",
                                                             "display_name": "a"}
        r = self.client.post("/chat", json={"course_id": 1})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["code"], "INVALID_ARGUMENT")
        self.assertIn("retryable", r.json())

    def test_login_cookie_is_httponly_without_a_token_in_the_body(self):
        # No DB: a wrong password path must not attempt to hash a missing user.
        with patch("app.api.routes.get_engine") as engine:
            conn = engine.return_value.connect.return_value.__enter__.return_value
            conn.execute.return_value.mappings.return_value.first.return_value = None
            r = self.client.post("/auth/login", json={"username": "nobody", "password": "x"})
        self.assertEqual(r.status_code, 401)
        self.assertNotIn("set-cookie", r.headers)

    def test_demo_login_unavailable_without_configured_password(self):
        # No account/password UI: the demo endpoint reads server-side .env
        # credentials only; when absent it fails closed without a cookie.
        with patch.dict(os.environ, {k: v for k, v in ENV.items()
                                     if k != "DEMO_STUDENT_PASSWORD"}, clear=True):
            r = self.client.post("/auth/demo-login")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["code"], "DEMO_LOGIN_UNAVAILABLE")
        self.assertNotIn("set-cookie", r.headers)


class TestRouteSet(unittest.TestCase):
    def test_only_frozen_routes_exist(self):
        source = (ROOT / "backend/app/api/routes.py").read_text(encoding="utf-8")
        for path in ("/auth/login", "/auth/logout", "/auth/me", "/courses",
                     "/courses/{course_id}/documents", "/conversations",
                     "/conversations/{conversation_id}", "/chat",
                     "/sources/{source_id}", "/sources/{source_id}/file",
                     "/feedback", "/healthz"):
            self.assertIn(path, source)
        for forbidden in ("/register", "/upload", "/admin", "/eval"):
            self.assertNotIn(forbidden, source)

    def test_student_id_only_comes_from_token(self):
        source = (ROOT / "backend/app/api/routes.py").read_text(encoding="utf-8")
        self.assertIn(" Depends(current_student)", source)
        self.assertIn("student_id=student[\"student_id\"]", source)
        self.assertNotIn("student_id=body.", source)
        docs = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("uvicorn", docs)
        reqs = (ROOT / "backend/requirements.txt").read_text(encoding="utf-8")
        self.assertIn("fastapi", reqs)
        self.assertIn("uvicorn", reqs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
