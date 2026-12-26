"""Import worker: claim -> version snapshot -> parse -> chunk -> REAL embedding
-> pgvector writes under ownership -> interval heartbeat -> atomic switch.

Gate 1 review fixes:
  P0-2  every index-config value comes from the claimed version row snapshot,
        never from the current environment; a mismatch fails before any model call.
  P1-3  ownership conditions live inside the same write transaction; max_attempts
        is enforced; a LeaseGuard renews by wall-clock interval and around long ops.
  P1-5  exceptions are classified by type; unknown ones are INTERNAL_ERROR, not
        a fabricated STORAGE_MISSING.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.config import ConfigError, Settings
from app.constants import (ERROR_CONFIG_ERROR, ERROR_DB_ERROR, ERROR_DIM_MISMATCH,
                           ERROR_EMBEDDING_ERROR, ERROR_EMBEDDING_SPACE_MISMATCH,
                           ERROR_EMPTY_TEXT, ERROR_INTERNAL_ERROR, ERROR_LEASE_LOST,
                           ERROR_MAX_ATTEMPTS, ERROR_MODEL_IDENTITY_MISMATCH,
                           ERROR_MODEL_IDENTITY_UNVERIFIED, ERROR_PARSE_ERROR,
                           ERROR_SNAPSHOT_MISMATCH, ERROR_STORAGE_MISSING,
                           ERROR_SWITCH_ERROR, EMPTY_TEXT_MESSAGE)
from app.ingest.storage import StorageConflict
from app.providers.base import EmbeddingProvider, ProviderError
from app.rag.chunker import chunk_blocks
from app.rag.parser import EmptyTextError, ParserUnavailable, parse_document
from app.sql import text

if TYPE_CHECKING:  # annotations only; no hard import needed for control-flow tests
    from sqlalchemy.engine import Connection, Engine


class LeaseLost(RuntimeError):
    """Heartbeat/confirmation says this worker no longer owns the version."""


class SwitchError(RuntimeError):
    pass


class SnapshotMismatch(RuntimeError):
    """Current provider/config does not match the claimed version's snapshot."""

    def __init__(self, message: str, differences: list[str] | None = None):
        super().__init__(message)
        self.differences = differences or []


@dataclass
class TaskReport:
    version_id: int
    status: str
    code: str = "OK"
    message: str = ""
    details: dict = field(default_factory=dict)

    def public_dict(self) -> dict:
        return {"version_id": self.version_id, "status": self.status,
                "code": self.code, "message": self.message, "details": self.details}


@dataclass(frozen=True)
class VersionSnapshot:
    """Immutable index configuration captured at import registration time."""
    version_id: int
    document_id: int
    storage_path: str
    version_no: int
    chunker_version: str
    chunk_size: int
    chunk_overlap: int
    embedding_provider: str
    embedding_model: str
    embedding_model_version: str
    embedding_dim: int
    embedding_base_url_id: str
    embedding_space_id: str

    @classmethod
    def from_row(cls, row) -> "VersionSnapshot":
        return cls(
            version_id=row["id"], document_id=row["document_id"],
            storage_path=row["storage_path"], version_no=row["version_no"],
            chunker_version=row["chunker_version"], chunk_size=row["chunk_size"],
            chunk_overlap=row["chunk_overlap"],
            embedding_provider=row["embedding_provider"],
            embedding_model=row["embedding_model"],
            embedding_model_version=row["embedding_model_version"],
            embedding_dim=row["embedding_dim"],
            embedding_base_url_id=row["embedding_base_url_id"],
            embedding_space_id=row["embedding_space_id"],
        )

    def mismatches(self, settings: Settings) -> list[str]:
        """Every difference that would make the snapshot unreproducible."""
        pairs = (
            ("chunker_version", self.chunker_version, settings.chunker_version),
            ("chunk_size", self.chunk_size, settings.chunk_size),
            ("chunk_overlap", self.chunk_overlap, settings.chunk_overlap),
            ("embedding_provider", self.embedding_provider, settings.embedding_provider),
            ("embedding_model", self.embedding_model, settings.embedding_model),
            ("embedding_model_version", self.embedding_model_version, settings.embedding_model_version),
            ("embedding_dim", self.embedding_dim, settings.embedding_dim),
            ("embedding_base_url_id", self.embedding_base_url_id, settings.embedding_base_url_id),
            ("embedding_space_id", self.embedding_space_id, settings.space_id),
        )
        return [f"{name}: snapshot={old!r} != current={new!r}" for name, old, new in pairs if old != new]

    def public_dict(self) -> dict:
        return {"version_id": self.version_id, "document_id": self.document_id,
                "version_no": self.version_no, "storage_path": self.storage_path,
                "chunker_version": self.chunker_version, "chunk_size": self.chunk_size,
                "chunk_overlap": self.chunk_overlap,
                "embedding_provider": self.embedding_provider,
                "embedding_model": self.embedding_model,
                "embedding_model_version": self.embedding_model_version,
                "embedding_dim": self.embedding_dim,
                "embedding_base_url_id": self.embedding_base_url_id,
                "embedding_space_id": self.embedding_space_id}


def validate_snapshot(settings: Settings, version) -> VersionSnapshot:
    """Pure gate: fail BEFORE parsing or calling the model (Gate 1 review P0-2)."""
    snapshot = version if isinstance(version, VersionSnapshot) else VersionSnapshot.from_row(version)
    differences = snapshot.mismatches(settings)
    if differences:
        raise SnapshotMismatch("version config snapshot mismatch: " + "; ".join(differences),
                               differences)
    return snapshot


def _clean(conn: Connection) -> None:
    if conn.in_transaction():
        conn.rollback()


def claim_task(conn: Connection, settings: Settings, worker_id: str) -> dict | None:
    """FOR UPDATE SKIP LOCKED + lease; only pending or stale-processing tasks are claimable.

    `attempt_count >= max_attempts` stale tasks are explicitly failed here (T13).
    Explicit `retry` is the only path that turns failed -> pending.
    """
    _clean(conn)
    with conn.begin():
        conn.execute(text("""
            UPDATE document_versions
               SET status='failed', error_code=:c, error_message=:m,
                   finished_at=now(), lease_until=NULL
             WHERE status='processing' AND (lease_until IS NULL OR lease_until < now())
               AND attempt_count >= :max
        """), {"c": ERROR_MAX_ATTEMPTS, "m": "attempt_count reached MAX_ATTEMPTS; explicit retry required",
               "max": settings.max_attempts})
        row = conn.execute(text("""
            SELECT id, document_id, storage_path, version_no, status, attempt_count,
                   chunker_version, chunk_size, chunk_overlap,
                   embedding_provider, embedding_model, embedding_model_version,
                   embedding_dim, embedding_base_url_id, embedding_space_id
              FROM document_versions
             WHERE (status='pending'
                OR (status='processing' AND (lease_until IS NULL OR lease_until < now())))
               AND attempt_count < :max
             ORDER BY created_at
             FOR UPDATE SKIP LOCKED
             LIMIT 1
        """), {"max": settings.max_attempts}).mappings().first()
        if row is None:
            return None
        conn.execute(text("""
            UPDATE document_versions
               SET status='processing', worker_id=:w,
                   lease_until=now() + make_interval(secs => :ttl),
                   heartbeat_at=now(), started_at=COALESCE(started_at, now()),
                   attempt_count=attempt_count+1, total_attempts=total_attempts+1,
                   error_code=NULL, error_message=NULL, finished_at=NULL
             WHERE id=:v
        """), {"w": worker_id, "ttl": settings.lease_ttl_seconds, "v": row["id"]})
        claimed = dict(row)
    # Session-level advisory lock lives on this connection until unlock.
    conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": claimed["id"]})
    conn.commit()
    return claimed


def heartbeat(conn: Connection, settings: Settings, version_id: int, worker_id: str) -> None:
    """Renew the lease ONLY if this worker still owns the processing version."""
    _clean(conn)
    with conn.begin():
        result = conn.execute(text("""
            UPDATE document_versions
               SET lease_until=now() + make_interval(secs => :ttl), heartbeat_at=now()
             WHERE id=:v AND worker_id=:w AND status='processing' AND lease_until>now()
        """), {"ttl": settings.lease_ttl_seconds, "v": version_id, "w": worker_id})
        if result.rowcount != 1:
            raise LeaseLost(f"version {version_id}: lease lost")
    # UPDATE above is the lease/ownership confirmation; advisory lock is session scoped.


class LeaseGuard:
    """Time-based renewal plus forced checks before/after long operations (P1-3.3).

    `clock` is injectable so interval behaviour can be unit-tested without sleeping.
    """

    def __init__(self, conn: Connection, settings: Settings, version_id: int,
                 worker_id: str, *, clock=time.monotonic):
        self.conn = conn
        self.settings = settings
        self.version_id = version_id
        self.worker_id = worker_id
        self.clock = clock
        self.interval = settings.lease_renew_interval_seconds
        self.last_renewal = clock()
        self.renewals = 0

    def check(self, *, force: bool = False) -> bool:
        now = self.clock()
        if force or now - self.last_renewal >= self.interval:
            heartbeat(self.conn, self.settings, self.version_id, self.worker_id)
            self.last_renewal = now
            self.renewals += 1
            return True
        return False


def _confirm_ownership(conn: Connection, version_id: int, worker_id: str) -> None:
    """Ownership UPDATE inside the SAME transaction as the chunk writes."""
    result = conn.execute(text("""
        UPDATE document_versions SET heartbeat_at=now()
         WHERE id=:v AND worker_id=:w AND status='processing' AND lease_until>now()
    """), {"v": version_id, "w": worker_id})
    if result.rowcount != 1:
        raise LeaseLost(f"version {version_id}: ownership lost inside write transaction")


def _write_chunk(conn: Connection, snapshot: VersionSnapshot, worker_id: str,
                 chunk, vector: list[float]) -> None:
    literal = "[" + ",".join(repr(float(x)) for x in vector) + "]"
    result = conn.execute(text("""
        INSERT INTO chunks (
          document_version_id, document_id, course_id, chunk_index, content, content_sha256,
          char_start, char_end, page_start, page_end, token_count, embedding,
          embedding_model_version, embedding_space_id, chunker_version, chunk_size, chunk_overlap)
        SELECT :v, dv.document_id, d.course_id, :idx, :content, :sha,
               :cs, :ce, :ps, :pe, :tokens, CAST(:embedding AS vector),
               :model_version, :sid, :cv, :size, :overlap
          FROM document_versions dv JOIN documents d ON d.id = dv.document_id
         WHERE dv.id = :v AND dv.worker_id = :w
           AND dv.status='processing' AND dv.lease_until>now()
        ON CONFLICT (document_version_id, chunk_index) DO UPDATE SET
          content=EXCLUDED.content, content_sha256=EXCLUDED.content_sha256,
          char_start=EXCLUDED.char_start, char_end=EXCLUDED.char_end,
          page_start=EXCLUDED.page_start, page_end=EXCLUDED.page_end,
          token_count=EXCLUDED.token_count, embedding=EXCLUDED.embedding,
          embedding_model_version=EXCLUDED.embedding_model_version,
          embedding_space_id=EXCLUDED.embedding_space_id
    """), {
        "v": snapshot.version_id, "w": worker_id, "idx": chunk.chunk_index,
        "content": chunk.content, "sha": chunk.content_sha256,
        "cs": chunk.char_start, "ce": chunk.char_end,
        "ps": chunk.page_start, "pe": chunk.page_end, "tokens": chunk.token_count,
        "embedding": literal, "model_version": snapshot.embedding_model_version,
        "sid": snapshot.embedding_space_id, "cv": snapshot.chunker_version,
        "size": snapshot.chunk_size, "overlap": snapshot.chunk_overlap,
    })
    if result.rowcount != 1:
        raise LeaseLost(f"version {snapshot.version_id}: ownership lost during chunk write")


def _verify_chunks(conn: Connection, snapshot: VersionSnapshot, version_id: int, expected: int) -> dict:
    row = conn.execute(text("""
        SELECT COUNT(*) AS total, COUNT(embedding) AS with_vector,
               MIN(vector_dims(embedding)) AS min_dim, MAX(vector_dims(embedding)) AS max_dim,
               COUNT(*) FILTER (WHERE embedding_space_id <> :sid) AS wrong_space
          FROM chunks WHERE document_version_id=:v
    """), {"sid": snapshot.embedding_space_id, "v": version_id}).mappings().one()
    conn.commit()
    if row["total"] != expected or row["with_vector"] != expected:
        raise SwitchError("not all chunks have vectors")
    if row["min_dim"] != snapshot.embedding_dim or row["max_dim"] != snapshot.embedding_dim:
        raise SwitchError("vector dimension mismatch in stored chunks")
    if row["wrong_space"] != 0:
        raise SwitchError("chunk space_id differs from version snapshot")
    return {"chunks": row["total"], "measured_dim": row["max_dim"],
            "space_id": snapshot.embedding_space_id}


def switch_version(conn: Connection, snapshot: VersionSnapshot,
                   worker_id: str, report: dict) -> None:
    """Single transaction; final ownership confirmation before publishing."""
    _clean(conn)
    with conn.begin():
        owned = conn.execute(text("""
            SELECT id FROM document_versions
             WHERE id=:v AND worker_id=:w AND status='processing' AND lease_until>now()
             FOR UPDATE
        """), {"v": snapshot.version_id, "w": worker_id}).first()
        if owned is None:
            raise LeaseLost("ownership lost before atomic switch")
        conn.execute(text("""
            UPDATE document_versions SET status='replaced', is_current=false
             WHERE document_id=:d AND is_current AND status='ready'
        """), {"d": snapshot.document_id})
        result = conn.execute(text("""
            UPDATE document_versions
               SET status='ready', is_current=true, finished_at=now(),
                   processing_report=CAST(:report AS jsonb)
             WHERE id=:v AND worker_id=:w AND status='processing' AND lease_until>now()
        """), {"v": snapshot.version_id, "w": worker_id,
               "report": json.dumps(report, ensure_ascii=False)})
        if result.rowcount != 1:
            raise SwitchError("atomic switch affected 0 rows; rolled back")


def mark_failed(conn: Connection, version_id: int, worker_id: str, code: str, message: str) -> bool:
    """Old current version is untouched; a late worker cannot overwrite a new owner."""
    _clean(conn)
    with conn.begin():
        result = conn.execute(text("""
            UPDATE document_versions
               SET status='failed', error_code=:c, error_message=:m, finished_at=now(),
                   lease_until=NULL
             WHERE id=:v AND worker_id=:w AND status='processing'
        """), {"c": code, "m": message[:2000], "v": version_id, "w": worker_id})
        return result.rowcount == 1


def release_lock(conn: Connection, version_id: int) -> None:
    _clean(conn)
    conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": version_id})
    conn.commit()


_DB_ERROR_TYPES = frozenset({
    "DBAPIError", "SQLAlchemyError", "IntegrityError", "ProgrammingError",
    "OperationalError", "InterfaceError", "DataError", "InternalError",
    "NotSupportedError", "StatementError", "ResourceClosedError",
})


def _is_db_error(exc: BaseException) -> bool:
    for cls in type(exc).__mro__:
        if cls.__name__ in _DB_ERROR_TYPES or cls.__module__.startswith(("sqlalchemy", "psycopg")):
            return True
    return False


def classify_error(exc: BaseException) -> tuple[str, str]:
    """Map an exception to an honest, specific error code (Gate 1 review P1-5)."""
    if isinstance(exc, LeaseLost):
        return ERROR_LEASE_LOST, str(exc)
    if isinstance(exc, EmptyTextError):
        return ERROR_EMPTY_TEXT, EMPTY_TEXT_MESSAGE
    if isinstance(exc, ParserUnavailable):
        return ERROR_PARSE_ERROR, str(exc)
    if isinstance(exc, SnapshotMismatch):
        return ERROR_SNAPSHOT_MISMATCH, str(exc)
    if isinstance(exc, ConfigError):
        return ERROR_CONFIG_ERROR, str(exc)
    if isinstance(exc, (StorageConflict, OSError)):
        return ERROR_STORAGE_MISSING, f"{type(exc).__name__}: {exc}"
    if isinstance(exc, SwitchError):
        return ERROR_SWITCH_ERROR, str(exc)
    if isinstance(exc, ProviderError):
        msg = str(exc)
        if ERROR_MODEL_IDENTITY_MISMATCH in msg:
            return ERROR_MODEL_IDENTITY_MISMATCH, msg
        if ERROR_MODEL_IDENTITY_UNVERIFIED in msg:
            return ERROR_MODEL_IDENTITY_UNVERIFIED, msg
        low = msg.lower()
        if "dim" in low:
            return ERROR_DIM_MISMATCH, msg
        if "space_id" in low:
            return ERROR_EMBEDDING_SPACE_MISMATCH, msg
        return ERROR_EMBEDDING_ERROR, msg
    if _is_db_error(exc):
        return ERROR_DB_ERROR, f"{type(exc).__name__}: {exc}"
    return ERROR_INTERNAL_ERROR, f"{type(exc).__name__}: {exc}"


def process_version(conn: Connection, settings: Settings, provider: EmbeddingProvider,
                    version: dict, worker_id: str) -> TaskReport:
    vid = version["id"]
    report: dict = {"version_id": vid, "batches": []}
    try:
        # 1. Snapshot gate: must happen BEFORE parsing and BEFORE any model call.
        snapshot = validate_snapshot(settings, version)
        report["snapshot"] = snapshot.public_dict()
        guard = LeaseGuard(conn, settings, vid, worker_id)

        # 2. Parse + chunk using the snapshot values only.
        guard.check(force=True)
        document = parse_document(snapshot.storage_path)
        guard.check(force=True)
        chunks = chunk_blocks(document.blocks, size=snapshot.chunk_size,
                              overlap=snapshot.chunk_overlap,
                              chunker_version=snapshot.chunker_version)
        guard.check()
        if not chunks:
            raise EmptyTextError(EMPTY_TEXT_MESSAGE)
        report["chunk_count"] = len(chunks)
        report["source_filename"] = document.source_filename

        # 3. Real embedding batches. Batching is operational, not part of the
        #    index snapshot (it does not change chunk identity or vector space).
        for start in range(0, len(chunks), settings.embedding_batch_size):
            batch = chunks[start:start + settings.embedding_batch_size]
            guard.check(force=True)
            result = provider.embed([c.content for c in batch])
            guard.check(force=True)  # long provider call: confirm we still own it
            if not result.identity_verified and not settings.allow_unverified_identity:
                raise ProviderError(f"{ERROR_MODEL_IDENTITY_UNVERIFIED}: response has no verifiable model identity")
            if result.measured_dim != snapshot.embedding_dim:
                raise ProviderError(f"measured dim {result.measured_dim} != {snapshot.embedding_dim}")
            if result.space_id != snapshot.embedding_space_id:
                raise ProviderError("provider space_id differs from version snapshot space_id")
            _clean(conn)
            with conn.begin():
                _confirm_ownership(conn, vid, worker_id)
                for chunk, vector in zip(batch, result.vectors):
                    _write_chunk(conn, snapshot, worker_id, chunk, vector)
            report["batches"].append({
                "size": len(batch), "measured_dim": result.measured_dim,
                "space_id": result.space_id, "observed_model": result.response_model,
                "model_identity_verified": result.identity_verified,
                "latency_ms": round(result.latency_ms, 2),
            })
            guard.check()

        # 4. Verify the snapshot space and switch atomically.
        report["verification"] = _verify_chunks(conn, snapshot, vid, len(chunks))
        guard.check(force=True)
        switch_version(conn, snapshot, worker_id, report)
        return TaskReport(vid, "ready", "OK", "version switched to current", report)
    except LeaseLost as exc:
        # Ownership lost: leave the version for the new owner; never falsify failed.
        report["error"] = {"code": ERROR_LEASE_LOST, "type": type(exc).__name__}
        return TaskReport(vid, "processing", ERROR_LEASE_LOST, str(exc), report)
    except Exception as exc:
        code, message = classify_error(exc)
        mark_failed(conn, vid, worker_id, code, message)
        report["error"] = {"code": code, "type": type(exc).__name__}
        return TaskReport(vid, "failed", code, message, report)
    finally:
        try:
            release_lock(conn, vid)
        except Exception:
            pass


def run_once(settings: Settings, engine: Engine, provider: EmbeddingProvider,
             worker_id: str | None = None) -> dict | None:
    worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    with engine.connect() as conn:
        version = claim_task(conn, settings, worker_id)
        if version is None:
            return None
        return process_version(conn, settings, provider, version, worker_id).public_dict()


def run_loop(settings: Settings, engine: Engine, provider: EmbeddingProvider,
             *, iterations: int | None = None) -> int:
    worker_id = f"worker-{uuid.uuid4().hex[:8]}"
    count = 0
    while iterations is None or count < iterations:
        result = run_once(settings, engine, provider, worker_id)
        if result is None:
            if iterations is not None:
                break
            time.sleep(2)
        else:
            count += 1
    return count
