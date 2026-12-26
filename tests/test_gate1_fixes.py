"""Gate 1 re-review fixes: executable unit tests (NOT RAG evidence).

These tests run real control flow (chunker, provider response parsing/retries,
worker snapshot gate, write ownership, lease guard, error classification,
Alembic offline SQL compilation). They use in-memory fakes for DB *connections*
and HTTP *transports* only. They do NOT connect to PostgreSQL, do NOT produce
RAG evidence and do NOT install a fake embedding Provider in production code.
Response fixture numbers in this file never leave the test process and are never
written to pgvector; they exist solely to assert parameter plumbing.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.cli import alembic_ini_path, cmd_upgrade  # noqa: E402
from app.config import ConfigError, Settings, compute_space_id  # noqa: E402
from app.constants import (ERROR_DB_ERROR, ERROR_DIM_MISMATCH,  # noqa: E402
                           ERROR_EMBEDDING_SPACE_MISMATCH, ERROR_INTERNAL_ERROR,
                           ERROR_MAX_ATTEMPTS, ERROR_MODEL_IDENTITY_MISMATCH,
                           ERROR_MODEL_IDENTITY_UNVERIFIED, ERROR_SNAPSHOT_MISMATCH,
                           ERROR_STORAGE_MISSING)
from app.ingest.importer import register_import  # noqa: E402
from app.ingest.storage import StorageConflict  # noqa: E402
from app.ingest.worker import (LeaseGuard, LeaseLost, SnapshotMismatch,  # noqa: E402
                               VersionSnapshot, _confirm_ownership, _verify_chunks,
                               _write_chunk, claim_task, classify_error,
                               heartbeat, process_version, switch_version,
                               validate_snapshot)
from app.providers.base import EmbeddingResult, ProviderError  # noqa: E402
from app.providers.openai_compatible import OpenAICompatibleEmbeddingProvider  # noqa: E402
from app.providers.registry import verify_probe  # noqa: E402
from app.rag.chunker import chunk_blocks, normalized_source  # noqa: E402
from app.rag.parser import ParsedBlock, ParsedDocument  # noqa: E402
from app.sql import statement_of  # noqa: E402

try:
    import httpx
except ImportError:
    httpx = None

BASE_ENV = {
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
    "MAX_ATTEMPTS": "3",
}


def settings(**overrides) -> Settings:
    env = dict(BASE_ENV)
    env.update({k: str(v) for k, v in overrides.items()})
    with patch.dict(os.environ, env, clear=True):
        return Settings.from_env()


class FakeResult:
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


class FakeConnection:
    """Records SQL statements; never executes them against a database."""

    def __init__(self, handler=None):
        self.calls: list[tuple[str, dict]] = []
        self.handler = handler
        self._in_tx = False

    def in_transaction(self):
        return self._in_tx

    @contextmanager
    def begin(self):
        self._in_tx = True
        try:
            yield self
        finally:
            self._in_tx = False

    def commit(self):
        self._in_tx = False

    def rollback(self):
        self._in_tx = False

    def execute(self, clause, params=None):
        sql, params = statement_of(clause), params or {}
        self.calls.append((sql, params))
        if self.handler:
            return self.handler(sql, params, self)
        return FakeResult()

    def matching(self, needle: str) -> list[tuple[str, dict]]:
        return [(s, p) for s, p in self.calls if needle in s]


class RecordingProvider:
    def __init__(self, result=None, error: Exception | None = None):
        self.calls: list[list[str]] = []
        self.result, self.error = result, error

    def embed(self, texts):
        self.calls.append(list(texts))
        if self.error:
            raise self.error
        return self.result


def snapshot_row(s: Settings, **overrides) -> dict:
    row = {
        "id": 7, "document_id": 3, "version_no": 1, "status": "pending",
        "attempt_count": 0, "storage_path": "/data/storage/1/3/v1/abc.txt",
        "chunker_version": s.chunker_version, "chunk_size": s.chunk_size,
        "chunk_overlap": s.chunk_overlap, "embedding_provider": s.embedding_provider,
        "embedding_model": s.embedding_model,
        "embedding_model_version": s.embedding_model_version,
        "embedding_dim": s.embedding_dim,
        "embedding_base_url_id": s.embedding_base_url_id,
        "embedding_space_id": s.space_id,
    }
    row.update(overrides)
    return row


def result_fixture(s: Settings, *, response_model="model-a", vector=None, latency_ms=1.0):
    """A parsed-response-shaped fixture for control-flow assertions only."""
    return EmbeddingResult(
        vectors=[vector or [0.1, 0.2, 0.3, 0.4]],
        provider=s.embedding_provider, model=s.embedding_model,
        model_version=s.embedding_model_version, base_url_id=s.embedding_base_url_id,
        normalize_mode=s.normalize_mode, pooling_mode=s.pooling_mode,
        latency_ms=latency_ms, response_model=response_model,
    )


def one_block(text: str, page=1) -> list[ParsedBlock]:
    return [ParsedBlock(page=page, text=text, char_start=0, char_end=len(text))]


# ---------------------------------------------------------------------------
# P0-1 chunker
# ---------------------------------------------------------------------------
class TestP0_1_Chunker(unittest.TestCase):
    def test_300_chars_no_oversize_no_double_overlap(self):
        blocks = one_block("甲" * 300)
        source, _ = normalized_source(blocks)
        chunks = chunk_blocks(blocks, size=100, overlap=20)
        self.assertEqual(len(chunks), 4)
        self.assertEqual([len(c.content) for c in chunks], [100, 100, 100, 60])
        self.assertTrue(all(len(c.content) <= 100 for c in chunks))
        # old implementation: 420 chars of source text embedded in 4 chunks
        self.assertEqual(sum(len(c.content) for c in chunks), 300 + 20 * (len(chunks) - 1))
        for c in chunks:
            self.assertEqual(c.content, source[c.char_start:c.char_end],
                             "content must be exactly one contiguous source slice")
        for a, b in zip(chunks, chunks[1:]):
            self.assertEqual(a.char_end - b.char_start, 20, "exactly one overlap")
            self.assertEqual(a.content[-20:], b.content[:20])
        self.assertTrue(all(len(c.content) > 20 for c in chunks), "no carry-only junk chunk")
        self.assertTrue(all("\n\n" not in c.content for c in chunks), "no fabricated separator")

    def test_3000_chars_length_bound_and_total(self):
        blocks = one_block("乙" * 3000)
        source, _ = normalized_source(blocks)
        chunks = chunk_blocks(blocks, size=100, overlap=20)
        self.assertEqual(len(chunks), 38)
        self.assertEqual(max(len(c.content) for c in chunks), 100)
        self.assertTrue(all(len(c.content) <= 100 for c in chunks),
                        "old implementation produced 36 chunks over 100 chars")
        self.assertEqual(sum(len(c.content) for c in chunks), 3000 + 20 * (len(chunks) - 1))
        for c in chunks:
            self.assertEqual(c.content, source[c.char_start:c.char_end])
            self.assertGreater(len(c.content), 20)
        self.assertEqual({a.char_end - b.char_start for a, b in zip(chunks, chunks[1:])}, {20})

    def test_multi_page_ranges_come_from_real_source_characters(self):
        blocks = [ParsedBlock(page=2, text="丙" * 300, char_start=0, char_end=300),
                  ParsedBlock(page=3, text="丁" * 100, char_start=302, char_end=402)]
        source, intervals = normalized_source(blocks)
        chunks = chunk_blocks(blocks, size=100, overlap=20)
        self.assertTrue(all(c.content == source[c.char_start:c.char_end] for c in chunks))
        # Independent expectation: pages of blocks actually touched by [s,e),
        # separators attributed to the preceding block (documented in chunker).
        for c in chunks:
            touched = []
            for i, b in enumerate(blocks):
                end = blocks[i + 1].char_start if i + 1 < len(blocks) else len(source)
                if b.char_start < c.char_end and end > c.char_start:
                    touched.append(b.page)
            self.assertEqual((c.page_start, c.page_end), (min(touched), max(touched)))
        cross = [c for c in chunks if c.char_start < 302 and c.char_end > 302]
        self.assertTrue(cross, "overlap window must cross the page boundary")
        self.assertTrue(all(c.page_start == 2 and c.page_end == 3 for c in cross),
                        "overlap carry keeps the page it actually came from")
        self.assertTrue(all(c.page_start >= 1 for c in chunks))

    def test_invalid_chunk_config_rejected(self):
        with self.assertRaises(ValueError):
            chunk_blocks(one_block("甲" * 10), size=10, overlap=10)
        with self.assertRaises(ConfigError):
            settings(CHUNK_SIZE="100", CHUNK_OVERLAP="100")
        with self.assertRaises(ConfigError):
            settings(LEASE_RENEW_INTERVAL_SECONDS="900", LEASE_TTL_SECONDS="900")

    def test_normalized_source_rejects_fake_offsets(self):
        bad = [ParsedBlock(page=1, text="abc", char_start=99, char_end=102)]
        with self.assertRaises(ValueError):
            normalized_source(bad)


# ---------------------------------------------------------------------------
# P0-2 version snapshot
# ---------------------------------------------------------------------------
class TestP0_2_VersionSnapshot(unittest.TestCase):
    def test_changed_chunk_size_rejected_before_any_model_call(self):
        s0 = settings(CHUNK_SIZE="100", CHUNK_OVERLAP="20")
        row = snapshot_row(s0)
        s1 = settings(CHUNK_SIZE="200", CHUNK_OVERLAP="20")  # same space, different split
        conn, provider = FakeConnection(), RecordingProvider()
        report = process_version(conn, s1, provider, row, "worker-1")
        self.assertEqual(report.status, "failed")
        self.assertIn("chunk_size", report.message)
        self.assertEqual(report.code, ERROR_SNAPSHOT_MISMATCH)
        self.assertEqual(provider.calls, [], "must fail BEFORE calling the model")
        failed_updates = conn.matching("SET status='failed'")
        self.assertTrue(failed_updates)
        self.assertEqual(failed_updates[0][1]["c"], ERROR_SNAPSHOT_MISMATCH)
        self.assertNotIn(ERROR_STORAGE_MISSING, json.dumps(conn.calls, default=str))

    def test_same_dimension_different_model_rejected_before_any_model_call(self):
        s0 = settings()
        row = snapshot_row(s0)
        s1 = settings(EMBEDDING_MODEL="model-b", EMBEDDING_MODEL_VERSION="model-b-v1")
        conn, provider = FakeConnection(), RecordingProvider()
        report = process_version(conn, s1, provider, row, "worker-1")
        self.assertEqual(report.code, ERROR_SNAPSHOT_MISMATCH)
        self.assertIn("embedding_model", report.message)
        self.assertIn("embedding_space_id", report.message)
        self.assertEqual(provider.calls, [])

    def test_validate_snapshot_is_pure_and_lists_every_difference(self):
        s = settings()
        row = snapshot_row(s)
        snap = validate_snapshot(s, row)
        self.assertEqual(snap.chunk_size, row["chunk_size"])
        self.assertEqual(snap.embedding_space_id, s.space_id)
        changed = settings(CHUNK_SIZE="400", EMBEDDING_MODEL="model-b")
        differences = snap.mismatches(changed)
        self.assertTrue(any("chunk_size" in d for d in differences))
        self.assertTrue(any("embedding_space_id" in d for d in differences))
        with self.assertRaises(SnapshotMismatch) as ctx:
            validate_snapshot(changed, row)
        self.assertTrue(ctx.exception.differences)
        self.assertIsInstance(validate_snapshot(s, snap), VersionSnapshot)

    def test_claim_task_selects_full_snapshot_and_enforces_max_attempts(self):
        s = settings()
        conn = FakeConnection(handler=lambda sql, p, c: FakeResult(first=None) if "FOR UPDATE SKIP LOCKED" in sql else FakeResult())
        self.assertIsNone(claim_task(conn, s, "worker-1"))
        selects = conn.matching("FOR UPDATE SKIP LOCKED")
        self.assertEqual(len(selects), 1)
        sql, params = selects[0]
        for column in ("chunker_version", "chunk_size", "chunk_overlap", "embedding_provider",
                       "embedding_model", "embedding_model_version", "embedding_dim",
                       "embedding_base_url_id", "embedding_space_id"):
            self.assertIn(column, sql, f"snapshot column {column} must be claimed")
        self.assertIn("attempt_count < :max", sql)
        self.assertEqual(params["max"], s.max_attempts)
        exhaust = conn.matching("attempt_count >= :max")
        self.assertTrue(exhaust, "stale over-attempt tasks must be failed explicitly")
        self.assertEqual(exhaust[0][1]["c"], ERROR_MAX_ATTEMPTS)

    def test_chunking_and_writes_use_snapshot_not_current_settings(self):
        s = settings(CHUNK_SIZE="800", CHUNK_OVERLAP="120")
        row = snapshot_row(s)
        snap = VersionSnapshot.from_row(row)
        # 1. parse/chunk call must use snapshot values (no vectors involved).
        seen = {}

        def fake_chunk(blocks, **kwargs):
            seen.update(kwargs)
            return []

        conn, provider = FakeConnection(), RecordingProvider()
        with patch("app.ingest.worker.parse_document",
                   return_value=ParsedDocument("f.txt", "text/plain", one_block("text"), "text")), \
             patch("app.ingest.worker.chunk_blocks", side_effect=fake_chunk):
            process_version(conn, s, provider, row, "worker-1")
        self.assertEqual(seen["size"], snap.chunk_size)
        self.assertEqual(seen["overlap"], snap.chunk_overlap)
        self.assertEqual(seen["chunker_version"], snap.chunker_version)
        self.assertEqual(provider.calls, [])

        # 2. Written columns must come from the snapshot, even if that snapshot
        #    differs from the current settings (the gate above would refuse that
        #    at runtime; here we exercise _write_chunk's parameter plumbing).
        other = settings(CHUNK_SIZE="400", EMBEDDING_MODEL="model-b")
        c2 = FakeConnection()
        chunk = chunk_blocks(one_block("甲乙"), size=100, overlap=20)[0]
        _write_chunk(c2, snap, "worker-1", chunk, [0.1, 0.2, 0.3, 0.4])
        sql, params = c2.calls[0]
        self.assertEqual(params["size"], snap.chunk_size)
        self.assertEqual(params["cv"], snap.chunker_version)
        self.assertEqual(params["sid"], snap.embedding_space_id)
        self.assertEqual(params["model_version"], snap.embedding_model_version)
        self.assertNotEqual(params["sid"], other.space_id)
        self.assertNotEqual(params["size"], other.chunk_size)
        self.assertIn("dv.worker_id = :w", sql)
        self.assertIn("dv.status='processing'", sql)
        self.assertIn("dv.lease_until>now()", sql)

        # 3. Verification must compare against the snapshot space/dim.
        c3 = FakeConnection(handler=lambda sql, p, c: FakeResult(
            one={"total": 1, "with_vector": 1, "min_dim": snap.embedding_dim,
                 "max_dim": snap.embedding_dim, "wrong_space": 0}))
        out = _verify_chunks(c3, snap, snap.version_id, 1)
        self.assertEqual(c3.calls[0][1]["sid"], snap.embedding_space_id)
        self.assertEqual(out["space_id"], snap.embedding_space_id)

    def test_idempotency_key_includes_split_config(self):
        s = settings(CHUNK_SIZE="800", CHUNK_OVERLAP="120")
        captured = {}

        def handler(sql, params, conn):
            if "SELECT id, version_no, storage_path FROM document_versions" in sql:
                captured.update(params)
                return FakeResult(first=None)
            if "SELECT COALESCE(MAX(version_no)" in sql:
                return FakeResult(scalar=1)
            if "INSERT INTO document_versions" in sql:
                return FakeResult(scalar=42)
            if "SELECT id FROM courses" in sql:
                return FakeResult(first={"id": 1})
            if "SELECT id FROM documents" in sql:
                return FakeResult(first={"id": 3})
            return FakeResult()

        import tempfile
        conn = FakeConnection(handler)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.txt"
            path.write_text("real fixture text", encoding="utf-8")
            with patch("app.ingest.importer.store_source", return_value="/tmp/fake.txt"), \
                 patch("app.ingest.importer.version_storage_path", return_value="/tmp/fake.txt"):
                result = register_import(conn, s, course_code="DS", file_path=path)
        self.assertTrue(result.created)
        self.assertIn("chunk_size=:size AND chunk_overlap=:overlap",
                      " ".join(sql for sql, _ in conn.calls))
        self.assertEqual(captured["size"], s.chunk_size)
        self.assertEqual(captured["overlap"], s.chunk_overlap)
        self.assertEqual(captured["cv"], s.chunker_version)
        self.assertEqual(captured["sid"], s.space_id)


# ---------------------------------------------------------------------------
# P0-3 provider identity
# ---------------------------------------------------------------------------
class TestP0_3_ProviderIdentity(unittest.TestCase):
    def _provider(self, s=None):
        return OpenAICompatibleEmbeddingProvider(s or settings())

    def _body(self, model="model-a", *, values=None, count=1, indices=None, include_model=True):
        body = {"data": [{"index": (indices or list(range(count)))[i],
                          "embedding": values or [0.1, 0.2, 0.3, 0.4]}
                         for i in range(count)]}
        if include_model:
            body["model"] = model
        return body

    def test_matching_response_model_passes_and_observed_space_is_real(self):
        s = settings()
        result = self._provider(s)._parse(self._body(), 1, 1.0)
        self.assertTrue(result.identity_verified)
        self.assertEqual(result.response_model, "model-a")
        self.assertEqual(result.observed_space_id, s.space_id)
        report = verify_probe(s, result)
        self.assertTrue(report.ok)
        self.assertTrue(report.details["full_fingerprint_verified"])
        self.assertTrue(report.details["model_identity_verified"])
        self.assertEqual(report.details["observed_space_id"], s.space_id)

    def test_same_dimension_but_different_response_model_rejected(self):
        s = settings()
        with self.assertRaises(ProviderError) as ctx:
            self._provider(s)._parse(self._body("model-b"), 1, 1.0)
        self.assertIn(ERROR_MODEL_IDENTITY_MISMATCH, str(ctx.exception))
        result = result_fixture(s, response_model="model-b")
        self.assertFalse(result.identity_verified)
        self.assertIsNone(result.observed_space_id)
        self.assertNotEqual(result.space_id, s.space_id)

    def test_dim_mismatch_and_space_verification_still_hold(self):
        s = settings()
        self.assertEqual(verify_probe(s, result_fixture(s, vector=[0.1, 0.2])).code,
                         ERROR_DIM_MISMATCH)
        r = verify_probe(s, result_fixture(s, response_model="model-b"))
        self.assertIn(r.code, (ERROR_MODEL_IDENTITY_UNVERIFIED, ERROR_EMBEDDING_SPACE_MISMATCH))
        self.assertFalse(r.details["full_fingerprint_verified"])

    def test_missing_model_identity_is_explicitly_not_full_fingerprint_verification(self):
        s = settings()
        result = self._provider(s)._parse(self._body(include_model=False), 1, 1.0)
        self.assertIsNone(result.response_model)
        self.assertFalse(result.identity_verified)
        self.assertEqual(result.metadata["model_identity_status"], "not_independently_verified")
        report = verify_probe(s, result)
        self.assertFalse(report.ok)
        self.assertEqual(report.code, ERROR_MODEL_IDENTITY_UNVERIFIED)
        self.assertIn("模型身份未独立验证", report.message)
        self.assertFalse(report.details["full_fingerprint_verified"])
        degraded = verify_probe(settings(EMBEDDING_ALLOW_UNVERIFIED_IDENTITY="true"), result)
        self.assertTrue(degraded.ok)
        self.assertEqual(degraded.code, "OK_IDENTITY_UNVERIFIED")
        self.assertFalse(degraded.details["full_fingerprint_verified"])

    def test_response_shape_validation_is_hard_rejection(self):
        p = self._provider()
        for body, expected in ((self._body(count=2), 1),
                               (self._body(indices=[0, 0], count=2), 2),
                               ({"model": "model-a", "data": [{"index": 0, "embedding": [float("nan")]}]}, 1),
                               ({"model": "model-a", "data": [{"index": 0, "embedding": []}]}, 1)):
            with self.assertRaises(ProviderError):
                p._parse(body, expected, 1.0)
        self.assertEqual(classify_error(ProviderError(f"{ERROR_MODEL_IDENTITY_MISMATCH}: x"))[0],
                         ERROR_MODEL_IDENTITY_MISMATCH)

    @unittest.skipUnless(httpx is not None, "httpx not installed")
    def test_retry_branch_and_identity_rejection_not_retried(self):
        s = settings(EMBEDDING_MAX_RETRIES="2")
        real_client = httpx.Client
        calls = []

        def flaky(request):
            calls.append(request)
            if len(calls) < 3:
                return httpx.Response(503, json={"error": "busy"})
            return httpx.Response(200, json=self._body())

        with patch("app.providers.openai_compatible.httpx.Client",
                   side_effect=lambda **kw: real_client(transport=httpx.MockTransport(flaky), **kw)), \
             patch("app.providers.openai_compatible.time.sleep"):
            result = self._provider(s).embed(["hello"])
        self.assertEqual(len(calls), 3, "two retries then success")
        self.assertTrue(result.identity_verified)

        bad_calls = []

        def wrong_model(request):
            bad_calls.append(request)
            return httpx.Response(200, json=self._body("model-b"))

        with patch("app.providers.openai_compatible.httpx.Client",
                   side_effect=lambda **kw: real_client(transport=httpx.MockTransport(wrong_model), **kw)):
            with self.assertRaises(ProviderError) as ctx:
                self._provider(s).embed(["hello"])
        self.assertIn(ERROR_MODEL_IDENTITY_MISMATCH, str(ctx.exception))
        self.assertEqual(len(bad_calls), 1, "identity mismatch must never be retried")


# ---------------------------------------------------------------------------
# P1-3 worker concurrency
# ---------------------------------------------------------------------------
class TestP1_3_WorkerConcurrency(unittest.TestCase):
    def test_write_transaction_ownership_and_late_worker(self):
        s = settings()
        snap = VersionSnapshot.from_row(snapshot_row(s))
        chunk = chunk_blocks(one_block("甲乙"), size=100, overlap=20)[0]
        c = FakeConnection(handler=lambda sql, p, conn: FakeResult(rowcount=0))
        with self.assertRaises(LeaseLost):
            _write_chunk(c, snap, "late-worker", chunk, [0.1, 0.2, 0.3, 0.4])
        self.assertEqual(c.calls[0][1]["w"], "late-worker")
        c2 = FakeConnection(handler=lambda sql, p, conn: FakeResult(rowcount=0))
        with self.assertRaises(LeaseLost):
            _confirm_ownership(c2, snap.version_id, "late-worker")
        self.assertIn("lease_until>now()", c2.calls[0][0])

    def test_late_worker_cannot_switch_and_no_failed_fabrication(self):
        s = settings()
        snap = VersionSnapshot.from_row(snapshot_row(s))
        c = FakeConnection(handler=lambda sql, p, conn: FakeResult(first=None) if "FOR UPDATE" in sql else FakeResult())
        with self.assertRaises(LeaseLost):
            switch_version(c, snap, "late-worker", {})
        self.assertFalse(c.matching("status='replaced'"))

    def test_lease_guard_renews_by_interval_and_forced_checks(self):
        s = settings()
        clock = [100.0]
        conn = FakeConnection()
        guard = LeaseGuard(conn, s, 7, "worker-1", clock=lambda: clock[0])
        self.assertFalse(guard.check())
        clock[0] += 1
        self.assertFalse(guard.check())
        clock[0] += 1
        self.assertTrue(guard.check(), f"interval={s.lease_renew_interval_seconds}")
        self.assertEqual(guard.renewals, 1)
        self.assertTrue(guard.check(force=True))
        self.assertEqual(guard.renewals, 2)
        heartbeats = conn.matching("SET lease_until=now()")
        self.assertEqual(len(heartbeats), 2)
        self.assertEqual(heartbeats[0][1]["w"], "worker-1")
        lost = FakeConnection(handler=lambda sql, p, conn: FakeResult(rowcount=0))
        with self.assertRaises(LeaseLost):
            LeaseGuard(lost, s, 7, "worker-1", clock=lambda: clock[0]).check(force=True)

    def test_heartbeat_requires_ownership(self):
        s = settings()
        c = FakeConnection(handler=lambda sql, p, conn: FakeResult(rowcount=0))
        with self.assertRaises(LeaseLost):
            heartbeat(c, s, 7, "late-worker")
        sql, params = c.calls[0]
        self.assertIn("worker_id=:w", sql)
        self.assertIn("status='processing'", sql)
        self.assertIn("lease_until>now()", sql)
        self.assertEqual(params["w"], "late-worker")

    def test_lost_lease_during_provider_call_stops_writes_and_does_not_mark_failed(self):
        s = settings()
        row = snapshot_row(s)
        state = {"heartbeats": 0}

        def handler(sql, params, conn):
            if "SET lease_until=now()" in sql:
                state["heartbeats"] += 1
                # Lose ownership on the forced check AFTER the provider call.
                return FakeResult(rowcount=0 if state["heartbeats"] >= 4 else 1)
            return FakeResult()

        provider = RecordingProvider(result=result_fixture(s))
        conn = FakeConnection(handler)
        with patch("app.ingest.worker.parse_document",
                   return_value=ParsedDocument("f.txt", "text/plain", one_block("原文"), "原文")), \
             patch("app.ingest.worker._write_chunk") as write:
            report = process_version(conn, s, provider, row, "worker-1")
        self.assertEqual(provider.calls, [["原文"]], "provider was called before the lease was lost")
        self.assertEqual(report.code, "LEASE_LOST")
        self.assertEqual(report.status, "processing")
        self.assertEqual(write.call_count, 0)
        self.assertFalse(conn.matching("SET status='failed'"))

    def test_happy_path_control_flow_uses_snapshot_and_records_batches(self):
        s = settings()
        row = snapshot_row(s)
        snap = VersionSnapshot.from_row(row)
        conn, provider = FakeConnection(), RecordingProvider(result=result_fixture(s))
        with patch("app.ingest.worker.parse_document",
                   return_value=ParsedDocument("f.txt", "text/plain", one_block("原文"), "原文")), \
             patch("app.ingest.worker._write_chunk") as write, \
             patch("app.ingest.worker._verify_chunks",
                   return_value={"chunks": 1, "measured_dim": s.embedding_dim, "space_id": s.space_id}) as verify, \
             patch("app.ingest.worker.switch_version") as switch:
            report = process_version(conn, s, provider, row, "worker-1")
        self.assertEqual(report.status, "ready")
        self.assertEqual(report.details["snapshot"], snap.public_dict())
        self.assertEqual(report.details["batches"][0]["observed_model"], "model-a")
        self.assertTrue(report.details["batches"][0]["model_identity_verified"])
        self.assertEqual(write.call_args[0][1], snap)
        self.assertEqual(verify.call_args[0][1], snap)
        self.assertEqual(switch.call_args[0][1], snap)
        self.assertTrue(conn.matching("SET heartbeat_at=now()"),
                        "ownership is confirmed inside the write transaction")
        self.assertEqual(provider.calls, [["原文"]], "real text is passed to the provider")


# ---------------------------------------------------------------------------
# P1-5 exception classification
# ---------------------------------------------------------------------------
class TestP1_5_ErrorClassification(unittest.TestCase):
    class DBAPIError(Exception):
        """Name mirrors SQLAlchemy's DBAPIError for classification tests."""
        pass

    def test_classify_error_never_fabricates_storage_missing(self):
        cases = [
            (RuntimeError("boom"), ERROR_INTERNAL_ERROR),
            (ValueError("bad bind"), ERROR_INTERNAL_ERROR),
            (KeyError("jsonb"), ERROR_INTERNAL_ERROR),
            (self.DBAPIError("syntax error"), ERROR_DB_ERROR),
            (StorageConflict("missing file"), ERROR_STORAGE_MISSING),
            (FileNotFoundError("x.pdf"), ERROR_STORAGE_MISSING),
        ]
        for exc, expected in cases:
            code, message = classify_error(exc)
            self.assertEqual(code, expected, type(exc).__name__)
            self.assertIn(type(exc).__name__, message)
        self.assertEqual(classify_error(ProviderError("measured dim 3 != 4"))[0], ERROR_DIM_MISMATCH)
        self.assertEqual(classify_error(ProviderError("provider space_id differs"))[0],
                         ERROR_EMBEDDING_SPACE_MISMATCH)

    def test_process_version_generic_exception_is_internal_error(self):
        s = settings()
        row = snapshot_row(s)
        conn = FakeConnection(handler=lambda sql, p, c: (_ for _ in ()).throw(RuntimeError("boom"))
                              if "SET lease_until=now()" in sql else FakeResult())
        with patch("app.ingest.worker.parse_document",
                   return_value=ParsedDocument("f.txt", "text/plain", one_block("原文"), "原文")):
            report = process_version(conn, s, RecordingProvider(), row, "worker-1")
        self.assertEqual(report.code, ERROR_INTERNAL_ERROR)
        self.assertIn("RuntimeError", report.message)
        failed = conn.matching("SET status='failed'")
        self.assertTrue(failed)
        self.assertEqual(failed[0][1]["c"], ERROR_INTERNAL_ERROR)
        self.assertNotEqual(failed[0][1]["c"], ERROR_STORAGE_MISSING)
        self.assertEqual(report.details["error"]["type"], "RuntimeError")


class TestRealParserFixture(unittest.TestCase):
    """Real PyMuPDF engine on a SYNTHETIC two-page PDF (not course material)."""

    def test_real_pdf_page_numbers_and_cross_page_chunk(self):
        import importlib.util
        if importlib.util.find_spec("pymupdf") is None and importlib.util.find_spec("fitz") is None:
            self.skipTest("PyMuPDF not installed")
        import tempfile
        import pymupdf
        from app.rag.parser import parse_pdf
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-fixture.pdf"
            doc = pymupdf.open()
            p1 = doc.new_page()
            p1.insert_text((72, 72), "Page one paragraph one.\n\nPage one paragraph two.")
            p2 = doc.new_page()
            p2.insert_text((72, 72), "Page two paragraph only.")
            doc.save(path)
            doc.close()
            parsed = parse_pdf(path)
        self.assertEqual({b.page for b in parsed.blocks}, {1, 2})
        self.assertEqual(parsed.full_text, "\n\n".join(b.text for b in parsed.blocks))
        chunks = chunk_blocks(parsed.blocks, size=30, overlap=5)
        self.assertTrue(all(len(c.content) <= 30 for c in chunks))
        source, _ = normalized_source(parsed.blocks)
        self.assertTrue(all(c.content == source[c.char_start:c.char_end] for c in chunks))
        self.assertTrue(any(c.page_start == 1 and c.page_end == 2 for c in chunks),
                        "cross-page chunk keeps a real 1-based page range")


# ---------------------------------------------------------------------------
# P1-1 / P1-2 / P1-4 deployment fixes
# ---------------------------------------------------------------------------
class TestP1_Deployment(unittest.TestCase):
    def test_argon2_declared_and_importable(self):
        req = (ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8")
        line = next(l for l in req.splitlines() if l.startswith("argon2-cffi"))
        self.assertIn(">=23.1.0", line)
        self.assertIn("<26", line)
        import importlib.util
        if importlib.util.find_spec("argon2") is not None:
            from argon2 import PasswordHasher
            self.assertTrue(callable(PasswordHasher))
        self.assertIn("from argon2 import PasswordHasher",
                      (ROOT / "backend" / "app" / "cli.py").read_text(encoding="utf-8"))

    def test_alembic_ini_resolves_next_to_cli_and_uses_here(self):
        ini = alembic_ini_path()
        self.assertTrue(ini.is_file(), str(ini))
        self.assertEqual(ini, ROOT / "backend" / "alembic.ini")
        self.assertIn("script_location = %(here)s/alembic", ini.read_text(encoding="utf-8"))
        from alembic.config import Config
        cfg = Config(str(ini))
        self.assertEqual(Path(cfg.get_main_option("script_location")), ROOT / "backend" / "alembic")

    def test_cmd_upgrade_passes_existing_config_to_alembic(self):
        with patch("alembic.command.upgrade") as upgrade, redirect_stdout(io.StringIO()):
            cmd_upgrade(None)
        cfg = upgrade.call_args[0][0]
        self.assertEqual(Path(cfg.config_file_name), ROOT / "backend" / "alembic.ini")
        self.assertEqual(Path(cfg.get_main_option("script_location")), ROOT / "backend" / "alembic")
        self.assertEqual(upgrade.call_args[0][1], "head")

    def test_alembic_offline_sql_compiles_with_real_alembic(self):
        import importlib.util
        if importlib.util.find_spec("alembic") is None:
            self.skipTest("alembic not installed")
        env = dict(os.environ)
        env.update({"PYTHONPATH": str(ROOT / "backend"), "EMBEDDING_DIM": "1536",
                    "DATABASE_URL": "postgresql+psycopg://u:p@127.0.0.1:5432/db"})
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(ROOT / "backend" / "alembic.ini"),
             "upgrade", "head", "--sql"],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
        sql = proc.stdout
        self.assertEqual(sql.count("CREATE TABLE "), 11, "10 tables + alembic_version")
        self.assertIn("VECTOR(1536)", sql)
        self.assertIn("CREATE UNIQUE INDEX uq_dv_one_current", sql)
        self.assertIn("CREATE TRIGGER trg_chunks_parent_consistency", sql)
        self.assertIn("DEFERRABLE INITIALLY DEFERRED", sql)

    def test_compose_migration_order_and_runbook(self):
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("  migrate:\n", compose)
        self.assertIn("condition: service_completed_successfully", compose)
        self.assertIn('command: ["python", "-m", "app.cli", "upgrade"]', compose)
        worker_block = compose.split("  worker:\n", 1)[1].split("  # Gate 1 placeholder", 1)[0]
        self.assertIn("migrate:", worker_block)
        self.assertIn("service_completed_successfully", worker_block)
        runbook = (ROOT / "RUNBOOK_GATE1.md").read_text(encoding="utf-8")
        for needle in ("docker compose up -d --build", "docker compose logs migrate",
                       "python -m app.cli probe", "python -m app.cli evidence --version",
                       "MODEL_IDENTITY_UNVERIFIED", "FastAPI", "假向量"):
            self.assertIn(needle, runbook)


if __name__ == "__main__":
    unittest.main(verbosity=2)
