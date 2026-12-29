"""RAG chat service (Gate 2).

question -> real text-embedding-v4 query vector -> exact pgvector cosine Top K
(scoped to one course, current/ready versions, matching embedding_space_id)
-> numbered real chunks -> real Chat Completions model -> backend citation
validation -> message_sources snapshots + assistant/turn status in one
transaction. No student page, no evaluation, no fake results.

Gate 2 review fixes:
  P0-A  query embedding identity must be independently verified before retrieval
  P0-B  real turn-lease heartbeat renewal during rewrite/embedding/generation/retries
  P0-C  failure writes must prove ownership first and roll back as one transaction
  plus: replay/initial sources share one order; errors are classified by stage.

Gate 2 second-review fixes:
  P1-1  retrieval_question / rewrite_mode / Top K / raw model output / reason
        are persisted in messages.retrieval_snapshot; the prompt explicitly
        allows a labelled example when the chunks contain a definition/rule.
  P1-2  conversations.updated_at advances on every new turn and finalization.
  other guard failures keep their own code (DB_UNAVAILABLE is not a space mismatch).
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.config import ConfigError, Settings
from app.constants import (ERROR_CONFIG_ERROR, ERROR_EMBEDDING_SPACE_MISMATCH,
                           ERROR_INTERNAL_ERROR, ERROR_LEASE_LOST,
                           ERROR_MODEL_IDENTITY_UNVERIFIED)
from app.providers.base import ProviderError
from app.providers.generation import (ERROR_GENERATION_IDENTITY_UNVERIFIED,
                                     ERROR_GENERATION_MODEL_MISMATCH)
from app.providers.registry import (build_generation_provider, build_provider,
                                   check_current_versions)
from app.rag.anchor import anchor_for_chunk
from app.rag.citations import resolve_citations
from app.rag.prompt import (INSUFFICIENT_MARKER, build_messages,
                            build_rewrite_messages)
from app.rag.refusal import ABSENCE_ONLY_REASON, is_absence_only_answer
from app.rag.retriever import retrieve, snapshot_dict
from app.rag.streaming import DeltaSanitizer

FIXED_INSUFFICIENT = "当前课程资料不足以回答这个问题"
FIXED_CLARIFICATION = "请补充说明你指的具体内容"
TERMINAL = ("completed", "insufficient_evidence", "needs_clarification")
TITLE_MAX_CHARS = 40


class AskError(RuntimeError):
    pass


class LeaseLost(AskError):
    """The turn is no longer owned by this worker; no writes are allowed."""


# Structured error codes for the HTTP layer (§6.4). These are hints only:
# chat.py itself never depends on FastAPI or an HTTP status code.
ERROR_EMBEDDING_FAILED = "EMBEDDING_FAILED"
ERROR_GENERATION_FAILED = "GENERATION_FAILED"
ERROR_PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
ERROR_QUERY_IDENTITY_UNVERIFIED = ERROR_MODEL_IDENTITY_UNVERIFIED
ERROR_DIM_MISMATCH = "DIM_MISMATCH"

_CONFIG_CODES = frozenset({
    ERROR_CONFIG_ERROR, ERROR_EMBEDDING_SPACE_MISMATCH, ERROR_DIM_MISMATCH,
    "EMBEDDING_MODEL_MISMATCH",
})
_PROVIDER_CODES = frozenset({
    ERROR_EMBEDDING_FAILED, ERROR_GENERATION_FAILED, ERROR_PROVIDER_TIMEOUT,
    ERROR_GENERATION_MODEL_MISMATCH, ERROR_GENERATION_IDENTITY_UNVERIFIED,
    ERROR_QUERY_IDENTITY_UNVERIFIED,
})


def classify_error(exc: BaseException, stage: str) -> tuple[str, str]:
    """Return (code, kind); kind in {config, provider, lease, internal}.

    Gate 2 "other issues": the old code labelled every ProviderError as
    GENERATION_FAILED, and every ConfigError/ValueError as INTERNAL_ERROR.
    The stage and the provider's explicit markers now decide the code, so the
    HTTP layer can map 503 (configuration) vs 502 (supplier) vs 500/400/409.
    """
    if isinstance(exc, LeaseLost):
        return ERROR_LEASE_LOST, "lease"
    if isinstance(exc, ConfigError):
        return ERROR_CONFIG_ERROR, "config"
    message = str(exc)
    if isinstance(exc, ProviderError):
        for marker, code, kind in (
            (ERROR_GENERATION_MODEL_MISMATCH, ERROR_GENERATION_MODEL_MISMATCH, "provider"),
            (ERROR_GENERATION_IDENTITY_UNVERIFIED, ERROR_GENERATION_IDENTITY_UNVERIFIED, "provider"),
            ("EMBEDDING_MODEL_MISMATCH", "EMBEDDING_MODEL_MISMATCH", "config"),
            (ERROR_MODEL_IDENTITY_UNVERIFIED, ERROR_QUERY_IDENTITY_UNVERIFIED, "config"),
            (ERROR_EMBEDDING_SPACE_MISMATCH, ERROR_EMBEDDING_SPACE_MISMATCH, "config"),
            ("DIM_MISMATCH", ERROR_DIM_MISMATCH, "config"),
        ):
            if marker in message:
                return code, kind
        if "timeout" in message.lower() or "timed out" in message.lower():
            return ERROR_PROVIDER_TIMEOUT, "provider"
        if stage in ("embedding", "retrieval"):
            return ERROR_EMBEDDING_FAILED, "provider"
        return ERROR_GENERATION_FAILED, "provider"
    if isinstance(exc, ValueError):
        # e.g. retrieve() refusing a wrong query-vector dimension.
        return ERROR_DIM_MISMATCH if "dimension" in message.lower() else "INVALID_ARGUMENT", \
            ("config" if "dimension" in message.lower() else "internal")
    if isinstance(exc, TimeoutError):
        return ERROR_PROVIDER_TIMEOUT, "provider"
    return ERROR_INTERNAL_ERROR, "internal"


@dataclass(frozen=True)
class TurnIdentity:
    turn_id: int
    user_message_id: int
    assistant_message_id: int
    conversation_id: int
    course_id: int
    owner: str
    replay: dict | None = None


class TurnLease:
    """P0-B: heartbeat-renew a /chat turn while real model calls are running.

    ARCHITECTURE.md §2.5 freezes "heartbeat renew every
    TURN_LEASE_RENEW_INTERVAL_SECONDS during generation". A single lease write
    at turn creation is NOT enough: (GENERATION_MAX_RETRIES + 1) *
    GENERATION_TIMEOUT_SECONDS + backoff can exceed TURN_LEASE_TTL_SECONDS.

    A daemon thread renews every interval; check() is called immediately before
    and after each long operation so a synchronous failure is detected before
    any write. Every renewal UPDATE carries owner + status='pending' +
    lease_until>now(), so a late worker cannot resurrect a lost lease.
    """

    RENEW_SQL = """
        UPDATE chat_turns
           SET lease_until=now() + make_interval(secs => :ttl), updated_at=now()
         WHERE id=:t AND owner=:o AND status='pending' AND lease_until>now()
    """

    def __init__(self, engine: Engine, settings: Settings, identity: TurnIdentity,
                 *, latency: dict | None = None):
        self._engine = engine
        self._ttl = settings.turn_lease_ttl_seconds
        self._interval = settings.turn_lease_renew_interval_seconds
        self._latency = latency
        self._params = {"t": identity.turn_id, "o": identity.owner, "ttl": self._ttl}
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._lock = threading.Lock()
        self.renewals = 0
        self._thread = threading.Thread(target=self._loop,
                                        name=f"turn-lease-{identity.turn_id}", daemon=True)

    def _renew_once(self) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(text(self.RENEW_SQL), self._params)
            ok = result.rowcount == 1
        with self._lock:
            if ok:
                self.renewals += 1
                if self._latency is not None:
                    self._latency["lease_renewals"] = self.renewals
        return ok

    def check(self) -> None:
        """Confirm ownership and renew synchronously; raise LeaseLost on failure."""
        if self._lost.is_set():
            raise LeaseLost(f"turn {self._params['t']}: heartbeat already lost ownership")
        if not self._renew_once():
            self._lost.set()
            raise LeaseLost(f"turn {self._params['t']}: ownership/lease lost before write")

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            if not self._renew_once():
                self._lost.set()
                return

    def __enter__(self) -> "TurnLease":
        self.check()
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)


def _source_dict(r) -> dict:
    return {
        "id": r["citation_index"],
        "source_id": r["id"],
        "chunk_id": r["chunk_id"],
        "document_id": r["document_id"],
        "version": r["version_no"],
        "page_start": r["page_start"],
        "page_end": r["page_end"],
        "source_filename": r["source_filename"],
    }


def _sources(conn, message_id: int, answer: str | None = None) -> list[dict]:
    """Sources in first-citation-appearance order (same for first call & replay).

    message_sources has no ordinal column: the saved answer text itself is the
    authoritative record of citation order (resolve_citations keeps first
    occurrences only). Unknown indices are appended in citation_index order.
    """
    rows = conn.execute(text("""
        SELECT id, citation_index, chunk_id, document_version_id, document_id,
               version_no, source_filename, page_start, page_end, snippet
          FROM message_sources WHERE message_id=:m ORDER BY citation_index
    """), {"m": message_id}).mappings().all()
    if answer:
        allowed = {r["citation_index"] for r in rows}
        order = resolve_citations(answer, allowed).valid_indices
        pos = {n: i for i, n in enumerate(order)}
        rows = sorted(rows, key=lambda r: (pos.get(r["citation_index"], len(pos)),
                                          r["citation_index"]))
    return [_source_dict(r) for r in rows]


def _replay(conn, turn) -> dict:
    assistant_id = turn["assistant_message_id"]
    row = conn.execute(text("SELECT content, status FROM messages WHERE id=:m"),
                       {"m": assistant_id}).mappings().one()
    return {"ok": True, "status": row["status"], "answer": row["content"],
            "sources": _sources(conn, assistant_id, row["content"]),
            "message_id": assistant_id, "conversation_id": turn["conversation_id"],
            "turn_id": turn["id"], "replayed": True,
            "diagnostics": {"note": "terminal turn replayed; no model calls"}}


def _bootstrap(engine: Engine, settings: Settings, *, username: str,
               course_code: str | None, question: str, client_request_id: str,
               conversation_id: int | None, student_id: int | None = None,
               course_id: int | None = None) -> TurnIdentity | dict:
    """Create/replay the turn. Accounts are NEVER created implicitly (§6.1).

    The maintainer CLI passes a username (already provisioned by
    `create-student`); the HTTP API passes the student_id from the verified
    JWT, so no request body can choose a student identity.
    """
    owner = "chat-" + uuid.uuid4().hex[:10]
    with engine.begin() as conn:
        if student_id is None:
            student = conn.execute(text("SELECT id, is_active FROM students WHERE username=:u"),
                                   {"u": username}).mappings().first()
            if student is None:
                raise AskError(f"student account not found: {username}; provision with create-student")
            student_id = student["id"]
            if not student["is_active"]:
                raise AskError("student account is inactive")
        else:
            active = conn.execute(text("SELECT is_active FROM students WHERE id=:s"),
                                  {"s": student_id}).scalar()
            if active is None:
                raise AskError("student account not found")
            if not active:
                raise AskError("student account is inactive")

        if course_id is None:
            course = conn.execute(text("SELECT id, is_open FROM courses WHERE code=:c"),
                                  {"c": course_code}).mappings().first()
            if course is None or not course["is_open"]:
                raise AskError(f"course not found or not open: {course_code}")
            course_id = course["id"]
        else:
            opened = conn.execute(text("SELECT is_open FROM courses WHERE id=:c"),
                                  {"c": course_id}).scalar()
            if opened is None or not opened:
                raise AskError(f"course not found or not open: {course_id}")

        if conversation_id is None:
            conversation_id = conn.execute(text(
                "INSERT INTO conversations (student_id, course_id) VALUES (:s, :c) RETURNING id"
            ), {"s": student_id, "c": course_id}).scalar_one()
        else:
            conv = conn.execute(text(
                "SELECT id FROM conversations WHERE id=:i AND student_id=:s AND course_id=:c"
            ), {"i": conversation_id, "s": student_id, "c": course_id}).scalar()
            if conv is None:
                raise AskError("conversation not found for this student/course")
        # §7.17: first /chat writes the truncated question title.
        conn.execute(text("""
            UPDATE conversations SET title=:t, title_source='first_question', updated_at=now()
             WHERE id=:i AND title_source='placeholder'
        """), {"t": question[:TITLE_MAX_CHARS], "i": conversation_id})

        turn = conn.execute(text("""
            INSERT INTO chat_turns (conversation_id, client_request_id, question, status,
                                   owner, lease_until)
            VALUES (:c, :r, :q, 'pending', :o, now() + make_interval(secs => :ttl))
            ON CONFLICT (conversation_id, client_request_id) DO NOTHING
            RETURNING id
        """), {"c": conversation_id, "r": client_request_id, "q": question,
               "o": owner, "ttl": settings.turn_lease_ttl_seconds}).scalar()
        if turn is None:
            existing = conn.execute(text(
                "SELECT * FROM chat_turns WHERE conversation_id=:c AND client_request_id=:r FOR UPDATE"
            ), {"c": conversation_id, "r": client_request_id}).mappings().one()
            if existing["status"] in TERMINAL:
                return _replay(conn, existing)
            still_leased = conn.execute(text(
                "SELECT 1 FROM chat_turns WHERE id=:t AND status='pending' AND lease_until>now()"
            ), {"t": existing["id"]}).scalar()
            if existing["status"] == "pending" and still_leased:
                return {"ok": False, "status": "pending", "code": "turn_in_progress",
                        "turn_id": existing["id"], "message_id": existing["assistant_message_id"],
                        "retryable": True}
            # failed / stale pending: take over the same turn and assistant row.
            turn = existing["id"]
            conn.execute(text("""
                UPDATE chat_turns SET status='pending', owner=:o, error_code=NULL,
                       lease_until=now() + make_interval(secs => :ttl),
                       attempt_count=attempt_count+1, updated_at=now()
                 WHERE id=:t
            """), {"o": owner, "ttl": settings.turn_lease_ttl_seconds, "t": turn})
            conn.execute(text("""
                UPDATE messages SET status='pending', content='', error_code=NULL
                 WHERE id=:m AND role='assistant'
            """), {"m": existing["assistant_message_id"]})
            conn.execute(text("DELETE FROM message_sources WHERE message_id=:m"),
                         {"m": existing["assistant_message_id"]})
            return TurnIdentity(turn, existing["user_message_id"],
                                existing["assistant_message_id"], conversation_id,
                                course_id, owner)

        # §2.6 insertion order inside one transaction (deferrable FKs).
        user_id = conn.execute(text("""
            INSERT INTO messages (conversation_id, turn_id, role, content, status)
            VALUES (:c, :t, 'user', :q, 'completed') RETURNING id
        """), {"c": conversation_id, "t": turn, "q": question}).scalar_one()
        assistant_id = conn.execute(text("""
            INSERT INTO messages (conversation_id, turn_id, role, reply_to_message_id,
                                  content, status, generation_provider, generation_model,
                                  prompt_version)
            VALUES (:c, :t, 'assistant', :u, '', 'pending', :p, :m, :pv) RETURNING id
        """), {"c": conversation_id, "t": turn, "u": user_id,
               "p": settings.generation_provider, "m": settings.generation_model,
               "pv": settings.prompt_version}).scalar_one()
        conn.execute(text("""
            UPDATE chat_turns SET user_message_id=:u, assistant_message_id=:a WHERE id=:t
        """), {"u": user_id, "a": assistant_id, "t": turn})
        # P1-2: writing a new turn is conversation activity. Replay/409 paths
        # return above and never reach this UPDATE.
        conn.execute(text("""
            UPDATE conversations SET updated_at=now() WHERE id=:i AND student_id=:s
        """), {"i": conversation_id, "s": student_id})
    return TurnIdentity(turn, user_id, assistant_id, conversation_id, course_id, owner)


def _rewrite(engine: Engine, settings: Settings, provider, conversation_id: int,
             turn_id: int, question: str) -> tuple[str, str]:
    """§5.1: same conversation, recent completed messages, excluding THIS turn.

    A first turn has no history: the original question is embedded as-is, with
    no extra model call. Follow-up turns get a real model rewrite.
    """
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT role, content FROM messages
             WHERE conversation_id=:c AND turn_id<>:t
               AND status IN ('completed','insufficient_evidence','needs_clarification')
             ORDER BY id DESC LIMIT :n
        """), {"c": conversation_id, "t": turn_id, "n": settings.recent_messages}).mappings().all()
    history = list(reversed([{"role": r["role"], "content": r["content"]} for r in rows]))
    if not history:
        return question, "no_history_noop"
    result = provider.generate(build_rewrite_messages(history, question),
                               settings.prompt_version + "-rewrite")
    if result.text.strip().upper() == "AMBIGUOUS":
        return "", "ambiguous"
    return result.text.strip(), "model_rewrite"


def _touch_conversation(conn, identity: TurnIdentity) -> None:
    """P1-2: update the conversation timestamp only for the owning turn."""
    conn.execute(text("""
        UPDATE conversations c SET updated_at=now()
         WHERE c.id=:i AND EXISTS (
           SELECT 1 FROM chat_turns t
            WHERE t.id=:t AND t.conversation_id=c.id AND t.owner=:o)
    """), {"i": identity.conversation_id, "t": identity.turn_id, "o": identity.owner})


def _fail(engine: Engine, identity: TurnIdentity, code: str, message: str,
          *, kind: str = "provider", settings: Settings | None = None,
          trace: dict | None = None, chunks: list | None = None,
          latency: dict | None = None) -> dict:
    """P0-C: prove ownership FIRST, then write assistant+turn in one transaction.

    If owner/status/lease_until no longer match, raise LeaseLost inside the
    `engine.begin()` block: the transaction rolls back, so a late worker can
    never blank the new owner's assistant message.

    P1-1: on a real failure the partial trace (rewrite text, Top K if any) is
    persisted too, so a failed HTTP turn is diagnosable from the DB.
    """
    snap = None
    if settings is not None:
        snap = json.dumps(snapshot_dict(
            chunks or [], settings,
            trace={**(trace or {}), "reason": "exception:" + code,
                   "recorded_at": datetime.now(timezone.utc).isoformat()},
            latency=latency), ensure_ascii=False)
    with engine.begin() as conn:
        owned = conn.execute(text("""
            UPDATE chat_turns SET updated_at=now()
             WHERE id=:t AND owner=:o AND status='pending' AND lease_until>now()
        """), {"t": identity.turn_id, "o": identity.owner})
        if owned.rowcount != 1:
            raise LeaseLost(f"turn {identity.turn_id}: ownership lost before failure write")
        snap_clause = ", retrieval_snapshot=CAST(:snap AS jsonb)" if snap is not None else ""
        conn.execute(text("""
            UPDATE messages SET status='failed', error_code=:c, content=''
        """ + snap_clause + " WHERE id=:m AND role='assistant'"),
            {"c": code, "m": identity.assistant_message_id, "snap": snap or "{}"})
        final = conn.execute(text("""
            UPDATE chat_turns SET status='failed', error_code=:c, finished_at=now(), updated_at=now()
             WHERE id=:t AND owner=:o AND status='pending' AND lease_until>now()
        """), {"c": code, "t": identity.turn_id, "o": identity.owner})
        if final.rowcount != 1:
            raise LeaseLost(f"turn {identity.turn_id}: ownership lost during failure write")
        _touch_conversation(conn, identity)
    return {"ok": False, "status": "failed", "code": code, "error_kind": kind,
            "message": message, "message_id": identity.assistant_message_id,
            "turn_id": identity.turn_id, "conversation_id": identity.conversation_id,
            "retryable": kind == "provider"}


def _finalize(engine: Engine, settings: Settings, identity: TurnIdentity, *,
              status: str, answer: str, chunks: list, valid: tuple[int, ...],
              generation_model: str, generation_provider: str,
              latency: dict, raw_answer: str, invalid: tuple[int, ...],
              trace: dict | None = None) -> dict:
    sources = []
    with engine.begin() as conn:
        owned = conn.execute(text("""
            UPDATE chat_turns SET updated_at=now()
             WHERE id=:t AND owner=:o AND status='pending' AND lease_until>now()
        """), {"t": identity.turn_id, "o": identity.owner})
        if owned.rowcount != 1:
            raise LeaseLost(f"turn {identity.turn_id}: final write lost turn ownership")
        conn.execute(text("""
            UPDATE messages SET content=:a, status=:s, error_code=NULL,
                   generation_provider=:gp, generation_model=:gm, prompt_version=:pv,
                   retrieval_snapshot=CAST(:snap AS jsonb), latency_ms=CAST(:lat AS jsonb)
             WHERE id=:m AND role='assistant'
        """), {"a": answer, "s": status, "m": identity.assistant_message_id,
               "gp": generation_provider, "gm": generation_model,
               "pv": settings.prompt_version,
               "snap": json.dumps(snapshot_dict(chunks, settings, trace=trace,
                                                latency=latency), ensure_ascii=False),
               "lat": json.dumps(latency, ensure_ascii=False)})
        by_index = {c.citation_index: c for c in chunks}
        for n in valid:  # first-appearance order from resolve_citations
            c = by_index[n]
            # Gate 6 A1: evidence anchor = real original span supporting this [n].
            # Computed from the SAVED answer + chunk text; never a fabricated page.
            anchor = anchor_for_chunk(conn, answer, c)
            source_id = conn.execute(text("""
                INSERT INTO message_sources (
                  message_id, citation_index, chunk_id, document_version_id, document_id,
                  version_no, source_filename, page_start, page_end, snippet,
                  anchor_text, anchor_page, anchor_char_start, anchor_char_end, anchor_status)
                VALUES (:m, :n, :chunk, :dv, :d, :v, :fn, :ps, :pe, :snippet,
                        :at, :ap, :acs, :ace, :ast)
                RETURNING id
            """), {"m": identity.assistant_message_id, "n": n, "chunk": c.chunk_id,
                   "dv": c.document_version_id, "d": c.document_id, "v": c.version_no,
                   "fn": c.source_filename, "ps": c.page_start, "pe": c.page_end,
                   "snippet": c.content,
                   "at": anchor["anchor_text"], "ap": anchor["anchor_page"],
                   "acs": anchor["anchor_char_start"], "ace": anchor["anchor_char_end"],
                   "ast": anchor["anchor_status"]}).scalar_one()
            sources.append({"id": n, "source_id": source_id, "chunk_id": c.chunk_id,
                            "document_id": c.document_id, "version": c.version_no,
                            "page_start": c.page_start, "page_end": c.page_end,
                            "source_filename": c.source_filename})
        conn.execute(text("""
            UPDATE chat_turns SET status=:s, error_code=NULL, finished_at=now(), updated_at=now()
             WHERE id=:t AND owner=:o AND status='pending' AND lease_until>now()
        """), {"s": status, "t": identity.turn_id, "o": identity.owner})
        _touch_conversation(conn, identity)
    return {
        "ok": True, "status": status, "answer": answer, "sources": sources,
        "message_id": identity.assistant_message_id,
        "conversation_id": identity.conversation_id, "turn_id": identity.turn_id,
        "diagnostics": {
            "retrieval_top5": [c.public_dict() for c in chunks],
            "citation_mapping": {"valid": list(valid), "invalid_removed": list(invalid),
                                 "sources": sources},
            "raw_model_answer": raw_answer,
            "generation_provider": generation_provider,
            "generation_model": generation_model,
            "embedding_model": settings.embedding_model,
            "embedding_space_id": settings.space_id,
            "embedding_dim": settings.embedding_dim,
            "prompt_version": settings.prompt_version,
            "top_k": settings.top_k,
            "latency_ms": latency,
        },
    }


def _event(name: str, data: dict) -> dict:
    """One NDJSON stream event (event name + payload, no credentials)."""
    return {"event": name, "data": data}


def ask_stream(engine: Engine, settings: Settings, *, course_code: str | None = None,
               username: str = "gate2_demo", student_id: int | None = None,
               course_id: int | None = None,
               question: str, client_request_id: str | None = None,
               conversation_id: int | None = None, generation_model: str | None = None,
               stream: bool = False):
    """Yield real turn events; ``stream=True`` uses the provider's stream:true.

    Gate 6 A2: with stream=False the generation path is byte-for-byte the
    original non-streaming ``ask()`` logic, so POST /chat and all frozen test
    seams stay intact. With stream=True, delta.content is forwarded as it
    arrives (sanitized), while the FINAL answer, citation validation, DB
    status and message_sources still come from the same finish()/_finalize()
    path. A disconnected stream is marked failed (retryable), never completed.
    """
    question = (question or "").strip()
    if not question:
        yield _event("error", {"ok": False, "status": "error", "code": "INVALID_ARGUMENT",
                               "message": "question must not be empty", "retryable": False})
        return
    if len(question) > settings.max_question_chars:
        yield _event("error", {"ok": False, "status": "error", "code": "QUESTION_TOO_LONG",
                               "message": f"question exceeds {settings.max_question_chars} chars",
                               "retryable": False})
        return
    settings.validate_generation_contract()
    settings.validate_turn_lease_contract()
    if generation_model:
        from dataclasses import replace
        settings = replace(settings, generation_model=generation_model,
                           generation_model_version=generation_model)
    client_request_id = client_request_id or uuid.uuid4().hex
    guard = check_current_versions(settings, engine)
    if not guard.ok:
        # "other issues": a DB outage must not be reported as an embedding
        # space mismatch; the guard carries its own explicit code.
        yield _event("error", {"ok": False, "status": "failed",
                               "code": guard.code or ERROR_CONFIG_ERROR,
                               "message": guard.message, "retryable": False,
                               "error_kind": "config"})
        return
    try:
        identity = _bootstrap(engine, settings, username=username, course_code=course_code,
                              question=question, client_request_id=client_request_id,
                              conversation_id=conversation_id, student_id=student_id,
                              course_id=course_id)
    except AskError as exc:
        yield _event("error", {"ok": False, "status": "error", "code": "NOT_FOUND",
                               "message": str(exc), "retryable": False})
        return
    if isinstance(identity, dict):
        # replay / 409 keep the exact same structured result as before.
        yield _event("final" if identity.get("ok") else "error", identity)
        return

    yield _event("meta", {"turn_id": identity.turn_id,
                          "message_id": identity.assistant_message_id,
                          "conversation_id": identity.conversation_id,
                          "status": "processing"})
    started = time.perf_counter()
    latency: dict = {}
    # P1-1: one mutable trace, persisted into messages.retrieval_snapshot on
    # EVERY terminal branch (including failures), so HTTP answers are auditable.
    trace: dict = {
        "original_question": question,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "prompt_version": settings.prompt_version,
        "generation_model": settings.generation_model,
        "generation_provider": settings.generation_provider,
        "stage": "setup",
    }
    chunks: list = []
    raw_answer = ""
    invalid: tuple[int, ...] = ()
    stage = "setup"
    lease: TurnLease | None = None
    terminal_written = False

    def finish(*, status: str, answer: str, chunks: list, reason: str,
               generation_model: str, generation_provider: str,
               valid: tuple[int, ...] = (), raw_answer: str = "",
               invalid: tuple[int, ...] = ()) -> dict:
        latency_now = {**latency, "total_ms": round((time.perf_counter() - started) * 1000, 2)}
        trace.update({"reason": reason, "stage": status,
                      "raw_model_answer": raw_answer,
                      "generation_model": generation_model,
                      "generation_provider": generation_provider,
                      "citation_valid": list(valid),
                      "citation_invalid_removed": list(invalid),
                      "recorded_at": datetime.now(timezone.utc).isoformat()})
        out = _finalize(engine, settings, identity, status=status, answer=answer,
                        chunks=chunks, valid=valid, generation_model=generation_model,
                        generation_provider=generation_provider, latency=latency_now,
                        raw_answer=raw_answer, invalid=invalid, trace=trace)
        out["diagnostics"].update(trace)
        return out

    try:
        with TurnLease(engine, settings, identity, latency=latency) as active_lease:
            lease = active_lease
            embedding_provider = build_provider(settings)
            generation_provider = build_generation_provider(settings)

            stage = "rewrite"
            lease.check()
            retrieval_question, rewrite_mode = _rewrite(
                engine, settings, generation_provider, identity.conversation_id,
                identity.turn_id, question)
            lease.check()
            trace.update({"stage": "rewrite", "retrieval_question": retrieval_question,
                          "rewrite_mode": rewrite_mode,
                          "rewrite_provider": settings.generation_provider})
            if rewrite_mode == "ambiguous":
                terminal_written = True
                yield _event("final", finish(status="needs_clarification",
                                             answer=FIXED_CLARIFICATION,
                                             chunks=[], reason="ambiguous_rewrite",
                                             generation_model=settings.generation_model,
                                             generation_provider=settings.generation_provider,
                                             raw_answer="AMBIGUOUS"))
                return

            stage = "embedding"
            lease.check()
            embedded = embedding_provider.embed([retrieval_question])
            lease.check()
            # P0-A: an unverified response model is NOT a valid query vector,
            # even when the fallback space_id happens to equal the config.
            if not embedded.identity_verified and not settings.allow_unverified_identity:
                raise ProviderError(
                    f"{ERROR_MODEL_IDENTITY_UNVERIFIED}: query embedding response has no "
                    "independently verifiable model identity; retrieval refused"
                )
            if embedded.measured_dim != settings.embedding_dim or embedded.space_id != settings.space_id:
                raise ProviderError(
                    f"{ERROR_EMBEDDING_SPACE_MISMATCH}: query vector space differs from "
                    "configured embedding_space_id"
                )
            latency["embedding_ms"] = round(embedded.latency_ms, 2)
            trace.update({"stage": "embedding", "query_model_observed": embedded.response_model})

            stage = "retrieval"
            lease.check()
            t1 = time.perf_counter()
            with engine.connect() as conn:
                chunks = retrieve(conn, settings, embedded.vectors[0], identity.course_id)
            lease.check()
            latency["retrieval_ms"] = round((time.perf_counter() - t1) * 1000, 2)
            latency["query_vector_dim"] = embedded.measured_dim
            trace["stage"] = "retrieval"
            allowed = {c.citation_index for c in chunks}
            yield _event("stage", {"stage": "retrieved", "candidates": len(chunks),
                                   "allowed_indices": sorted(allowed)})

            if not chunks:
                terminal_written = True
                yield _event("final", finish(status="insufficient_evidence",
                                             answer=FIXED_INSUFFICIENT, chunks=chunks,
                                             reason="empty_candidates",
                                             generation_model=settings.generation_model,
                                             generation_provider=settings.generation_provider))
                return

            stage = "generation"
            lease.check()
            if stream:
                # Gate 6 A2: real provider stream:true; only delta.content is
                # forwarded, reasoning_content is ignored by the provider.
                streamed = generation_provider.generate_stream(
                    build_messages(retrieval_question, chunks, original_question=question),
                    settings.prompt_version)
                sanitizer = DeltaSanitizer(allowed)
                yield _event("stage", {"stage": "generating"})
                t_gen = time.perf_counter()
                forwarded = 0
                for piece in streamed:
                    safe = sanitizer.feed(piece)
                    if safe:
                        forwarded += 1
                        if "ttft_ms" not in latency:
                            latency["ttft_ms"] = round((time.perf_counter() - t_gen) * 1000, 2)
                        yield _event("delta", {"text": safe})
                tail = sanitizer.flush()
                if tail:
                    forwarded += 1
                    yield _event("delta", {"text": tail})
                generation = streamed.result
                latency["generation_ms"] = round(generation.latency_ms, 2)
                latency["stream_deltas"] = streamed.delta_count
                latency["stream_deltas_forwarded"] = forwarded
                latency["stream_invalid_indices_removed"] = len(sanitizer.invalid_indices)
                latency["stream_marker_suppressed"] = bool(sanitizer.is_marker)
                lease.check()  # heartbeat covered the whole stream (P0-B)
            else:
                generation = generation_provider.generate(
                    build_messages(retrieval_question, chunks, original_question=question),
                    settings.prompt_version)
                lease.check()  # covers the provider's internal retries + backoff
                latency["generation_ms"] = round(generation.latency_ms, 2)
            raw_answer = generation.text
            trace.update({"stage": "generation", "raw_model_answer": raw_answer,
                          "generation_model": generation.model,
                          "generation_provider": generation.provider,
                          "generation_usage": generation.usage})
            if INSUFFICIENT_MARKER in generation.text:
                terminal_written = True
                yield _event("final", finish(status="insufficient_evidence",
                                             answer=FIXED_INSUFFICIENT, chunks=chunks,
                                             reason="model_insufficient_evidence_marker",
                                             generation_model=generation.model,
                                             generation_provider=generation.provider,
                                             raw_answer=raw_answer))
                return

            # Defect H07: an answer whose WHOLE content is only a cited
            # "materials do not give the asked detail" statement is not an
            # answer; enforce the fixed refusal contract (insufficient_evidence
            # + FIXED_INSUFFICIENT + sources=[]). Substantive answers are not
            # touched: same-sentence contrast conclusions (even without a
            # comma), claims in continuation clauses, and conclusion-bearing
            # headings/list items all keep the answer completed (see refusal.py).
            if is_absence_only_answer(generation.text, (question, retrieval_question)):
                terminal_written = True
                yield _event("final", finish(status="insufficient_evidence",
                                             answer=FIXED_INSUFFICIENT, chunks=chunks,
                                             reason=ABSENCE_ONLY_REASON,
                                             generation_model=generation.model,
                                             generation_provider=generation.provider,
                                             raw_answer=raw_answer))
                return

            resolution = resolve_citations(generation.text, allowed)
            invalid = resolution.invalid_indices
            if not resolution.valid_indices:
                terminal_written = True
                yield _event("final", finish(status="insufficient_evidence",
                                             answer=FIXED_INSUFFICIENT, chunks=chunks,
                                             reason="no_valid_citation_after_cleanup",
                                             generation_model=generation.model,
                                             generation_provider=generation.provider,
                                             raw_answer=raw_answer, invalid=invalid))
                return

            stage = "finalize"
            lease.check()
            terminal_written = True
            yield _event("final", finish(status="completed", answer=resolution.clean_text,
                                         chunks=chunks, reason="answered_with_valid_citations",
                                         valid=resolution.valid_indices,
                                         generation_model=generation.model,
                                         generation_provider=generation.provider,
                                         raw_answer=raw_answer, invalid=invalid))
    except Exception as exc:
        code, kind = classify_error(exc, stage)
        try:
            result = _fail(engine, identity, code, str(exc)[:400], kind=kind,
                           settings=settings, trace={**trace, "stage": stage},
                           chunks=chunks, latency=latency)
        except LeaseLost:
            result = {"ok": False, "status": "failed", "code": ERROR_LEASE_LOST,
                      "error_kind": "lease", "message": "turn ownership lost; no writes applied",
                      "message_id": identity.assistant_message_id, "turn_id": identity.turn_id,
                      "conversation_id": identity.conversation_id, "retryable": True}
        terminal_written = True
        yield _event("error", result)
    finally:
        if lease is not None:
            latency["lease_renewals"] = lease.renewals
        if not terminal_written:
            # Client disconnected (GeneratorExit) or the generator was closed
            # mid-stream: keep the turn failed+retryable, NEVER half-completed.
            try:
                _fail(engine, identity, ERROR_GENERATION_FAILED,
                      "stream interrupted before finalization", kind="provider",
                      settings=settings, trace={**trace, "stage": stage,
                                                "reason": "stream_interrupted"},
                      chunks=chunks, latency=latency)
                print(f"STREAM_INTERRUPT_FAILED turn={identity.turn_id}", file=sys.stderr)
            except Exception as exc:
                # Another retry may already own the turn; never mask the real error.
                print(f"STREAM_INTERRUPT_NO_WRITE turn={identity.turn_id} "
                      f"cause={type(exc).__name__}: {str(exc)[:160]}", file=sys.stderr)


def ask(engine: Engine, settings: Settings, *, course_code: str | None = None,
        username: str = "gate2_demo", student_id: int | None = None,
        course_id: int | None = None,
        question: str, client_request_id: str | None = None,
        conversation_id: int | None = None, generation_model: str | None = None) -> dict:
    """Frozen non-streaming contract: collect the terminal event's real result."""
    result = None
    for event in ask_stream(engine, settings, course_code=course_code, username=username,
                            student_id=student_id, course_id=course_id, question=question,
                            client_request_id=client_request_id,
                            conversation_id=conversation_id,
                            generation_model=generation_model, stream=False):
        if event["event"] in ("final", "error"):
            result = event["data"]
    return result or {"ok": False, "status": "failed", "code": ERROR_INTERNAL_ERROR,
                      "message": "no terminal event produced", "retryable": False}
