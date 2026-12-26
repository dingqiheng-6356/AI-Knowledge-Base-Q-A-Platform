"""Gate 2 review fixes: tests that FAIL on the previous chat.py behaviour.

Covers P0-A (query embedding identity), P0-B (real turn lease heartbeat under
slow requests/retries), P0-C (failure ownership + transaction rollback), replay
source ordering and error classification. The FakeConnection only records SQL
text/params and control flow; it never connects to a DB and never returns a
fake vector as a RAG result. Real answers/evidence stay in logs/gate2_*.log.
"""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import ConfigError, Settings  # noqa: E402
from app.providers.base import EmbeddingResult, ProviderError  # noqa: E402
from app.providers.generation import GenerationResult  # noqa: E402
from app.rag import chat  # noqa: E402
from app.rag.chat import (AskError, LeaseLost, TurnIdentity, TurnLease,
                          _fail, _sources, classify_error)
from app.rag.retriever import RetrievedChunk  # noqa: E402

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
    "GENERATION_MODEL": "chat-a",
    "GENERATION_MODEL_VERSION": "chat-a-v1",
    "GENERATION_API_KEY": "placeholder-not-a-real-key",
    "PROMPT_VERSION": "grounded-v1",
    "TURN_LEASE_TTL_SECONDS": "120",
    "GENERATION_TIMEOUT_SECONDS": "90",
    "TURN_LEASE_RENEW_INTERVAL_SECONDS": "30",
}


def settings(**overrides) -> Settings:
    env = dict(ENV)
    env.update({k: str(v) for k, v in overrides.items()})
    with patch.dict(os.environ, env, clear=True):
        return Settings.from_env()


def identity() -> TurnIdentity:
    return TurnIdentity(21, 31, 32, 11, 1, "owner-A")


class Result:
    def __init__(self, rowcount=1, *, first=None, one=None, scalar=None, all_rows=None):
        self.rowcount = rowcount
        self._first, self._one, self._scalar, self._all = first, one, scalar, all_rows

    def mappings(self):
        return self

    def first(self):
        return self._first

    def one(self):
        return self._one

    def all(self):
        return self._all or []

    def scalar(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar


class FakeConn:
    """SQL recorder with SQLAlchemy-ish transaction rollback semantics."""

    def __init__(self, handler=None):
        self.calls: list[tuple[str, dict]] = []
        self.handler = handler
        self.rolled_back = 0
        self.committed = 0

    @contextmanager
    def begin(self):
        try:
            yield self
        except BaseException:
            self.rolled_back += 1
            raise
        else:
            self.committed += 1

    @contextmanager
    def connect(self):
        yield self

    def execute(self, clause, params=None):
        sql = str(clause)
        params = params or {}
        self.calls.append((sql, params))
        if self.handler:
            return self.handler(sql, params, self)
        return Result()

    def matching(self, needle: str):
        return [(s, p) for s, p in self.calls if needle in s]


class FakeEngine:
    def __init__(self, conn: FakeConn):
        self.conn = conn

    def begin(self):
        return self.conn.begin()

    def connect(self):
        return self.conn.connect()


def default_handler(sql, params, conn):
    """Minimal successful path for _bootstrap / _finalize / _rewrite."""
    s = " ".join(sql.split())
    if "UPDATE chat_turns" in s and "lease_until=now()" in s:
        return Result(rowcount=1)  # renewal / ownership check
    if "SELECT id, is_active FROM students" in s:
        return Result(first={"id": 1, "is_active": True})
    if "SELECT is_active FROM students" in s:
        return Result(scalar=True)
    if "SELECT id, is_open FROM courses" in s:
        return Result(first={"id": 1, "is_open": True})
    if "SELECT is_open FROM courses" in s:
        return Result(scalar=True)
    if "INSERT INTO conversations" in s:
        return Result(scalar=11)
    if "INSERT INTO chat_turns" in s:
        return Result(scalar=21)
    if "INSERT INTO messages" in s and "'user'" in s:
        return Result(scalar=31)
    if "INSERT INTO messages" in s and "'assistant'" in s:
        return Result(scalar=32)
    if "SELECT role, content FROM messages" in s:
        return Result(all_rows=[])
    if "INSERT INTO message_sources" in s:
        return Result(scalar=100 + params.get("n", 0))
    return Result()


def embedding_result(s: Settings, *, response_model=None) -> EmbeddingResult:
    # A config-fallback identity: response_model=None makes space_id equal the
    # configured fingerprint. This is exactly the P0-A bypass.
    return EmbeddingResult(
        vectors=[[0.1, 0.2, 0.3, 0.4]], provider=s.embedding_provider,
        model=s.embedding_model, model_version=s.embedding_model_version,
        base_url_id=s.embedding_base_url_id, normalize_mode=s.normalize_mode,
        pooling_mode=s.pooling_mode, latency_ms=3.0, response_model=response_model,
    )


def generation_result(text="答案 [1]") -> GenerationResult:
    return GenerationResult(text=text, provider="openai_compatible", model="chat-a",
                            model_version="chat-a-v1", base_url_id="openai-official",
                            prompt_version="grounded-v1", latency_ms=5.0,
                            response_model="chat-a", identity_verified=True, usage={})


def chunk(n=1) -> RetrievedChunk:
    return RetrievedChunk(n, 100 + n, 1, 2, 1, "data_structures.pdf", 7, 8,
                          "中序遍历访问左子树、根节点、右子树。", 0.34)


class StubEmbeddingProvider:
    def __init__(self, result):
        self.result, self.calls = result, []

    def embed(self, texts):
        self.calls.append(list(texts))
        return self.result


class StubGenerationProvider:
    def __init__(self, result=None, *, delay=0.0, error=None):
        self.result, self.delay, self.error = result, delay, error
        self.calls = 0

    def generate(self, messages, prompt_version):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.result or generation_result()


class OkGuard:
    ok, message, space_id, measured_dim = True, "", "ok", 4


class TestP0A_QueryEmbeddingIdentity(unittest.TestCase):
    def test_unverified_identity_refuses_retrieval_even_with_matching_space_id(self):
        s = settings()
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        unverified = embedding_result(s, response_model=None)
        self.assertEqual(unverified.space_id, s.space_id, "the P0-A fallback really matches config")
        self.assertFalse(unverified.identity_verified)
        with patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider", return_value=StubEmbeddingProvider(unverified)), \
             patch.object(chat, "build_generation_provider", return_value=StubGenerationProvider()), \
             patch.object(chat, "retrieve") as retrieve:
            out = chat.ask(engine, s, course_code="DS2026", question="中序遍历是什么？")
        self.assertEqual(retrieve.call_count, 0, "retrieval must not run on an unverified query vector")
        self.assertFalse(out["ok"])
        self.assertEqual(out["code"], "MODEL_IDENTITY_UNVERIFIED")
        self.assertEqual(out["error_kind"], "config")
        self.assertTrue(conn.matching("UPDATE messages SET status='failed'"))

    def test_explicit_opt_in_allows_retrieval_and_is_visible_in_config(self):
        s = settings(EMBEDDING_ALLOW_UNVERIFIED_IDENTITY="true")
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        with patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider",
                          return_value=StubEmbeddingProvider(embedding_result(s))), \
             patch.object(chat, "build_generation_provider",
                          return_value=StubGenerationProvider()), \
             patch.object(chat, "retrieve", return_value=[chunk()]) as retrieve:
            out = chat.ask(engine, s, course_code="DS2026", question="中序遍历是什么？")
        self.assertEqual(retrieve.call_count, 1)
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "completed")
        self.assertEqual(s.public_dict()["model_identity_verification"], "opt-in-degraded")

    def test_verified_identity_is_required_by_worker_contract_too(self):
        # Consistency with Gate 1 worker: the same flag gates both paths.
        worker = (ROOT / "backend/app/ingest/worker.py").read_text(encoding="utf-8")
        self.assertIn("identity_verified", worker)
        self.assertIn("allow_unverified_identity", worker)
        source = (ROOT / "backend/app/rag/chat.py").read_text(encoding="utf-8")
        self.assertIn("not embedded.identity_verified and not settings.allow_unverified_identity", source)


class TestP0B_TurnLeaseHeartbeat(unittest.TestCase):
    def test_worst_case_exceeds_ttl_so_a_single_lease_is_not_enough(self):
        s = settings()
        worst = s.worst_case_generation_seconds()
        self.assertGreater(worst, s.turn_lease_ttl_seconds)
        self.assertLess(s.turn_lease_renew_interval_seconds, s.turn_lease_ttl_seconds)
        s.validate_turn_lease_contract()  # hard timeout + margin still fits
        bad = settings(TURN_LEASE_TTL_SECONDS=60)
        with self.assertRaises(ConfigError):
            bad.validate_turn_lease_contract()

    def test_renew_sql_requires_owner_status_and_live_lease(self):
        s = settings(TURN_LEASE_RENEW_INTERVAL_SECONDS=1)
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        with TurnLease(engine, s, identity()):
            time.sleep(1.25)  # real heartbeat interval, no fake clock
        renewals = conn.matching("lease_until=now()")
        self.assertGreaterEqual(len(renewals), 2, "entry check + at least one timed renewal")
        for sql, params in renewals:
            self.assertIn("owner=:o", sql)
            self.assertIn("status='pending'", sql)
            self.assertIn("lease_until>now()", sql)
            self.assertEqual(params["o"], "owner-A")
            self.assertEqual(params["ttl"], 120)

    def test_slow_generation_gets_heartbeats_and_still_finalizes(self):
        s = settings(TURN_LEASE_RENEW_INTERVAL_SECONDS=1)
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        slow = StubGenerationProvider(delay=1.2)
        with patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider",
                          return_value=StubEmbeddingProvider(
                              embedding_result(s, response_model="model-a"))), \
             patch.object(chat, "build_generation_provider", return_value=slow), \
             patch.object(chat, "retrieve", return_value=[chunk()]):
            out = chat.ask(engine, s, course_code="DS2026", question="中序遍历是什么？")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["status"], "completed")
        self.assertGreaterEqual(out["diagnostics"]["latency_ms"].get("lease_renewals", 0), 2)
        self.assertTrue(conn.matching("UPDATE chat_turns SET status=:s"))

    def test_provider_retries_are_covered_by_renewals_and_checks(self):
        """A real generate() with two network retries + backoff still holds the lease."""
        import httpx
        s = settings(TURN_LEASE_RENEW_INTERVAL_SECONDS=1)

        class Client:
            responses = [httpx.ConnectError("n1"), httpx.ConnectError("n2"),
                         {"choices": [{"message": {"content": "答案 [1]"}}],
                          "model": "chat-a", "usage": {}}]

            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, *a, **kw):
                item = Client.responses.pop(0)
                if isinstance(item, Exception):
                    raise item

                class R:
                    def raise_for_status(self):
                        return None

                    def json(self):
                        return item

                return R()

        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        from app.providers.generation import OpenAICompatibleChatProvider
        with patch("app.providers.generation.httpx.Client", Client), \
             patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider",
                          return_value=StubEmbeddingProvider(
                              embedding_result(s, response_model="model-a"))), \
             patch.object(chat, "build_generation_provider",
                          return_value=OpenAICompatibleChatProvider(s)), \
             patch.object(chat, "retrieve", return_value=[chunk()]):
            out = chat.ask(engine, s, course_code="DS2026", question="中序遍历是什么？")
        self.assertTrue(out["ok"], out)
        self.assertEqual(Client.responses, [])
        self.assertGreaterEqual(out["diagnostics"]["latency_ms"].get("lease_renewals", 0), 3,
                                "retries/backoff must be covered by heartbeat renewals")

    def test_lost_heartbeat_stops_writes_and_returns_lease_lost(self):
        def handler(sql, params, conn):
            if "lease_until=now()" in sql:
                return Result(rowcount=0)  # ownership lost
            return default_handler(sql, params, conn)

        s = settings(TURN_LEASE_RENEW_INTERVAL_SECONDS=1)
        conn, engine = FakeConn(handler), None
        engine = FakeEngine(conn)
        with patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider"), \
             patch.object(chat, "retrieve") as retrieve:
            out = chat.ask(engine, s, course_code="DS2026", question="中序遍历是什么？")
        self.assertEqual(out["code"], "LEASE_LOST")
        self.assertEqual(retrieve.call_count, 0)
        self.assertFalse(conn.matching("UPDATE messages SET content="))
        self.assertFalse(conn.matching("INSERT INTO message_sources"))

    def test_check_raises_and_marks_lost_when_update_affects_zero_rows(self):
        s = settings(TURN_LEASE_RENEW_INTERVAL_SECONDS=1)
        conn = FakeConn(lambda sql, p, c: Result(rowcount=0))
        lease = TurnLease(FakeEngine(conn), s, identity())
        with self.assertRaises(LeaseLost):
            lease.check()
        self.assertTrue(lease._lost.is_set())
        self.assertEqual(lease.renewals, 0)


class TestP0C_FailOwnership(unittest.TestCase):
    def test_failure_without_ownership_rolls_back_before_touching_assistant(self):
        def handler(sql, params, conn):
            if "UPDATE chat_turns SET updated_at=now()" in sql:
                return Result(rowcount=0)
            return default_handler(sql, params, conn)

        conn, engine = FakeConn(handler), None
        engine = FakeEngine(conn)
        with self.assertRaises(LeaseLost):
            _fail(engine, identity(), "GENERATION_FAILED", "boom")
        self.assertFalse(conn.matching("UPDATE messages SET status='failed'"),
                         "late worker must not blank the new owner's assistant message")
        self.assertFalse(conn.matching("SET status='failed', error_code=:c"))
        self.assertEqual(conn.rolled_back, 1, "whole transaction must roll back")

    def test_owned_failure_updates_assistant_then_turn_in_one_transaction(self):
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        out = _fail(engine, identity(), "EMBEDDING_FAILED", "boom", kind="provider")
        self.assertEqual(out["code"], "EMBEDDING_FAILED")
        self.assertTrue(out["retryable"])
        self.assertEqual(conn.committed, 1)
        calls = [s for s, _ in conn.calls]
        self.assertLess(next(i for i, s in enumerate(calls) if "UPDATE chat_turns SET updated_at=now()" in s),
                        next(i for i, s in enumerate(calls) if "UPDATE messages SET status='failed'" in s))
        self.assertLess(next(i for i, s in enumerate(calls) if "UPDATE messages SET status='failed'" in s),
                        next(i for i, s in enumerate(calls) if "UPDATE chat_turns SET status='failed'" in s))

    def test_source_order_is_unchanged_between_first_response_and_replay(self):
        rows = [{"id": 100 + n, "citation_index": n, "chunk_id": 100 + n,
                 "document_version_id": 1, "document_id": 2, "version_no": 1,
                 "source_filename": "data_structures.pdf", "page_start": 7, "page_end": 8,
                 "snippet": "片段"} for n in (1, 3, 4, 5)]

        def handler(sql, params, conn):
            if "FROM message_sources" in sql:
                return Result(all_rows=rows)
            return default_handler(sql, params, conn)

        conn = FakeConn(handler)
        answer = "依据 [1] 与 [5]，另见 [3] 和 [4]"
        got = _sources(conn, 32, answer)
        self.assertEqual([x["id"] for x in got], [1, 5, 3, 4])
        # _finalize writes message_sources in first-appearance order too.
        s = settings()
        with patch.object(chat, "snapshot_dict", return_value={}):
            out = chat._finalize(FakeEngine(conn), s, identity(), status="completed",
                                 answer=answer, chunks=[chunk(n) for n in (1, 2, 3, 4, 5)],
                                 valid=(1, 5, 3, 4), generation_model="chat-a",
                                 generation_provider="openai_compatible",
                                 latency={}, raw_answer=answer, invalid=())
        self.assertEqual([x["id"] for x in out["sources"]], [1, 5, 3, 4])
        self.assertEqual(out["sources"], got, "first response and replay must be field-identical")
        # old behaviour (ORDER BY citation_index only) would have been [1,3,4,5]
        self.assertNotEqual([x["id"] for x in _sources(conn, 32, None)], [1, 5, 3, 4])

    def test_no_implicit_student_creation_and_api_uses_student_id(self):
        source = (ROOT / "backend/app/rag/chat.py").read_text(encoding="utf-8")
        self.assertNotIn("INSERT INTO students", source)
        self.assertIn("student account not found", source)
        self.assertIn("student_id = student[\"id\"]", source)
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        with patch.object(chat, "check_current_versions", return_value=OkGuard()):
            # _bootstrap is exercised through ask() with an injected student_id;
            # the SQL must never query by username in the API path.
            with patch.object(chat, "build_provider"), patch.object(chat, "retrieve"):
                chat.ask(engine, settings(), course_id=1, student_id=1,
                         question="中序遍历是什么？")
        self.assertFalse(conn.matching("FROM students WHERE username"))


class TestErrorClassification(unittest.TestCase):
    def test_stage_and_marker_decide_code_not_a_blanket_generation_failed(self):
        cases = [
            (ProviderError("embedding call failed"), "embedding", "EMBEDDING_FAILED", "provider"),
            (ProviderError("chat call failed"), "generation", "GENERATION_FAILED", "provider"),
            (ProviderError("GENERATION_MODEL_MISMATCH: x"), "generation",
             "GENERATION_MODEL_MISMATCH", "provider"),
            (ProviderError("MODEL_IDENTITY_UNVERIFIED: no identity"), "embedding",
             "MODEL_IDENTITY_UNVERIFIED", "config"),
            (ProviderError("read timed out"), "generation", "PROVIDER_TIMEOUT", "provider"),
            (ConfigError("missing key"), "setup", "CONFIG_ERROR", "config"),
            (LeaseLost("lost"), "finalize", "LEASE_LOST", "lease"),
            (ValueError("query vector dimension differs"), "retrieval", "DIM_MISMATCH", "config"),
            (RuntimeError("boom"), "generation", "INTERNAL_ERROR", "internal"),
        ]
        for exc, stage, code, kind in cases:
            with self.subTest(exc=type(exc).__name__, stage=stage):
                self.assertEqual(classify_error(exc, stage), (code, kind))

    def test_ask_maps_embedding_failure_to_embdding_code(self):
        s = settings()
        conn, engine = FakeConn(default_handler), None
        engine = FakeEngine(conn)
        failing = StubEmbeddingProvider(None)
        failing.embed = lambda texts: (_ for _ in ()).throw(ProviderError("embedding call failed"))
        with patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider", return_value=failing), \
             patch.object(chat, "build_generation_provider", return_value=StubGenerationProvider()), \
             patch.object(chat, "retrieve") as retrieve:
            out = chat.ask(engine, s, course_code="DS2026", question="中序遍历是什么？")
        self.assertEqual(out["code"], "EMBEDDING_FAILED")
        self.assertEqual(out["error_kind"], "provider")
        self.assertEqual(retrieve.call_count, 0)


class TestFrozenDefaultModel(unittest.TestCase):
    def test_default_model_is_frozen_and_override_still_exists(self):
        real = (ROOT / ".env").read_text(encoding="utf-8-sig")
        self.assertIn("\nGENERATION_MODEL=qwen3.8-flash\n", real)
        cli = (ROOT / "backend/app/cli.py").read_text(encoding="utf-8")
        self.assertIn("--model", cli)
        self.assertIn("generation_model=args.model", cli)
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("qwen3.8-flash", example)
        self.assertIn("qwen3.7-plus", example)


if __name__ == "__main__":
    unittest.main(verbosity=2)
