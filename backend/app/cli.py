"""Maintainer CLI (offline only). No student pages, no /chat, no upload endpoint.

Third-party imports are lazy on purpose: on a machine without installed
dependencies the CLI reports a structured blocker instead of a bare traceback.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.config import ConfigError, Settings
from app.dotenv import load_dotenv
from app.providers.base import ProviderError

EXIT_BLOCKED = 2
# Filled by main(); key names / path only, never values.
DOTENV_INFO: dict = {}


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _settings() -> Settings:
    s = Settings.from_env()
    s.validate()
    return s


def alembic_ini_path() -> Path:
    """Resolve backend/alembic.ini relative to this file, not the CWD.

    cli.py lives at <backend>/app/cli.py, so parents[1] is <backend> both
    locally (backend/alembic.ini) and in the image (/app/alembic.ini).
    """
    return Path(__file__).resolve().parents[1] / "alembic.ini"


def _engine(settings: Settings):
    from app.db import build_engine
    return build_engine(settings)


def _require_probe(settings: Settings):
    """Real-model probe is mandatory before any import/worker action."""
    from app.providers.registry import build_provider, run_startup_probe
    report = run_startup_probe(settings, _engine(settings))
    if not report.ok:
        _emit({"ok": False, "blocker": report.code, "message": report.message,
               "space_id": report.space_id, "measured_dim": report.measured_dim})
        raise SystemExit(EXIT_BLOCKED)
    return build_provider(settings)


def cmd_probe(args) -> None:
    from app.providers.registry import run_startup_probe
    s = _settings()
    report = run_startup_probe(s, _engine(s))
    payload = report.public_dict()
    # Prove the probe ran off the real .env rather than ad-hoc shell overrides.
    payload["dotenv"] = {
        "path": DOTENV_INFO.get("path"),
        "loaded": DOTENV_INFO.get("loaded", False),
        "keys": sorted(DOTENV_INFO.get("keys", [])),
        "already_set": sorted(DOTENV_INFO.get("already_set", [])),
        "skipped_lines": len(DOTENV_INFO.get("skipped_lines", [])),
    }
    _emit(payload)
    if not report.ok:
        raise SystemExit(EXIT_BLOCKED)


def cmd_chat_probe(args) -> None:
    """Gate 2: real Chat Completions connectivity test (no fake model)."""
    from app.providers.registry import build_generation_provider
    s = _settings()
    s.validate_generation_contract()
    result = build_generation_provider(s).probe()
    _emit({"ok": True, "code": "OK", "provider": result.provider,
           "configured_model": result.model, "observed_model": result.response_model,
           "model_identity_verified": result.identity_verified,
           "base_url_id": result.base_url_id, "latency_ms": round(result.latency_ms, 2),
           "probe_answer": result.text, "usage": result.usage,
           "config": s.public_dict()})


def cmd_upgrade(args) -> None:
    from alembic import command
    from alembic.config import Config
    ini = alembic_ini_path()
    if not ini.is_file():
        _emit({"ok": False, "blocker": "ALEMBIC_INI_MISSING", "path": str(ini)})
        raise SystemExit(EXIT_BLOCKED)
    cfg = Config(str(ini))
    # %(here)s in alembic.ini makes script_location independent of the CWD.
    cfg.set_main_option("script_location", str(ini.parent / "alembic"))
    command.upgrade(cfg, "head")
    _emit({"ok": True, "command": "alembic upgrade head", "ini": str(ini),
           "script_location": cfg.get_main_option("script_location")})


def cmd_create_course(args) -> None:
    from sqlalchemy import text
    s = _settings()
    with _engine(s).begin() as conn:
        conn.execute(text("""
            INSERT INTO courses (code, name, description, is_open)
            VALUES (:code, :name, :desc, :open)
            ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name, is_open=EXCLUDED.is_open
        """), {"code": args.code, "name": args.name, "desc": args.description or "",
               "open": args.open})
    _emit({"ok": True, "course_code": args.code, "is_open": args.open})


def cmd_create_student(args) -> None:
    try:
        from argon2 import PasswordHasher
    except ImportError:
        _emit({"ok": False, "blocker": "ARGON2_MISSING",
               "message": "argon2-cffi is required for Argon2id; no fallback hash used"})
        raise SystemExit(EXIT_BLOCKED)
    from sqlalchemy import text
    s = _settings()
    digest = PasswordHasher().hash(args.password)
    with _engine(s).begin() as conn:
        conn.execute(text("""
            INSERT INTO students (username, password_hash, display_name)
            VALUES (:u, :h, :n)
            ON CONFLICT (username) DO UPDATE SET password_hash=EXCLUDED.password_hash
        """), {"u": args.username, "h": digest, "n": args.display_name or args.username})
    _emit({"ok": True, "username": args.username})


def cmd_import(args) -> None:
    from app.ingest.importer import register_import
    s = _settings()
    _require_probe(s)
    with _engine(s).begin() as conn:
        result = register_import(conn, s, course_code=args.course, file_path=args.file)
    _emit({"ok": True, "import": result.public_dict(), "config": s.public_dict()})


CHUNK_COURSE_MISMATCH_SQL = """
    SELECT d.id AS document_id, d.name AS document_name,
           d.course_id AS document_course_id, c.course_id AS chunk_course_id,
           COUNT(*) AS chunks
      FROM chunks c
      JOIN document_versions dv ON dv.id = c.document_version_id
      JOIN documents d          ON d.id = dv.document_id
     WHERE c.course_id IS DISTINCT FROM d.course_id
     GROUP BY 1, 2, 3, 4
     ORDER BY 1
"""


def chunk_course_mismatches(conn) -> list[dict]:
    """Real DB check for the frozen '冗余列必须与父链一致' contract."""
    from sqlalchemy import text
    return [dict(r) for r in conn.execute(text(CHUNK_COURSE_MISMATCH_SQL)).mappings().all()]


def sync_chunk_course_ids(conn, document_id: int | None = None) -> int:
    """Re-derive the redundant chunks.course_id from the parent chain.

    The BEFORE INSERT OR UPDATE trigger on chunks fires only on chunk writes;
    changing documents.course_id never fires it.  Call this in the SAME
    transaction as the ownership change (or as a one-off repair), so the
    redundant column can never lag behind documents.course_id.  Retrieval
    itself keeps using the parent chain (see app.rag.retriever.RETRIEVAL_SQL).
    """
    from sqlalchemy import text
    result = conn.execute(text("""
        UPDATE chunks c SET course_id = d.course_id
          FROM document_versions dv JOIN documents d ON d.id = dv.document_id
         WHERE dv.id = c.document_version_id
           AND (CAST(:document_id AS bigint) IS NULL OR d.id = CAST(:document_id AS bigint))
           AND c.course_id IS DISTINCT FROM d.course_id
    """), {"document_id": document_id})
    return result.rowcount


def cmd_sync_chunk_course(args) -> None:
    """Gate 5 prerequisite: repair the redundant column on the real DB."""
    s = _settings()
    with _engine(s).begin() as conn:
        before = chunk_course_mismatches(conn)
        updated = sync_chunk_course_ids(conn)
        after = chunk_course_mismatches(conn)
        if after:
            _emit({"ok": False, "blocker": "CHUNK_COURSE_INCONSISTENT", "after": after})
            raise SystemExit(EXIT_BLOCKED)
    _emit({"ok": True, "updated_chunks": updated,
           "before": before, "after": after,
           "note": "only the redundant chunks.course_id was written; retrieval still uses the parent chain"})


def cmd_move_document(args) -> None:
    """Gate 4: move a WHOLE document (all versions) into another course.

    Test-only material must not stay ready/current in the demo course, but its
    bytes, versions, chunks and historical citation snapshots must survive so
    the TXT/PDF citation chain stays testable in the isolated course.
    """
    from sqlalchemy import text
    s = _settings()
    with _engine(s).begin() as conn:
        src = conn.execute(text("SELECT id, code FROM courses WHERE code=:c"),
                           {"c": args.from_course}).mappings().first()
        dst = conn.execute(text("SELECT id, code FROM courses WHERE code=:c"),
                           {"c": args.to_course}).mappings().first()
        if src is None or dst is None:
            _emit({"ok": False, "blocker": "COURSE_NOT_FOUND",
                   "message": "create both courses with create-course first"})
            raise SystemExit(EXIT_BLOCKED)
        if src["id"] == dst["id"]:
            _emit({"ok": False, "blocker": "SAME_COURSE",
                   "message": "from-course and to-course must differ"})
            raise SystemExit(EXIT_BLOCKED)
        docs = []
        for name in args.name:
            row = conn.execute(text(
                "SELECT id, name FROM documents WHERE course_id=:c AND name=:n"
            ), {"c": src["id"], "n": name}).mappings().first()
            if row is None:
                _emit({"ok": False, "blocker": "DOCUMENT_NOT_FOUND",
                       "course_code": src["code"], "name": name})
                raise SystemExit(EXIT_BLOCKED)
            versions = [dict(v) for v in conn.execute(text("""
                SELECT id, version_no, status, is_current, source_filename
                  FROM document_versions WHERE document_id=:d ORDER BY id
            """), {"d": row["id"]}).mappings().all()]
            docs.append({"document_id": row["id"], "name": row["name"], "versions": versions})
        synced = 0
        for doc in docs:
            conn.execute(text("UPDATE documents SET course_id=:c WHERE id=:d"),
                         {"c": dst["id"], "d": doc["document_id"]})
            # Same transaction: redundant chunks.course_id follows the parent chain.
            n = sync_chunk_course_ids(conn, doc["document_id"])
            synced += n
            doc["chunks_course_id_synced"] = n
        mismatches = chunk_course_mismatches(conn)
        if mismatches:
            _emit({"ok": False, "blocker": "CHUNK_COURSE_INCONSISTENT",
                   "mismatches": mismatches})
            raise SystemExit(EXIT_BLOCKED)  # rolls back the transaction
    _emit({"ok": True, "from_course": src["code"], "to_course": dst["code"],
           "moved": docs, "deleted_versions": 0, "deleted_chunks": 0,
           "synced_chunks": synced, "chunk_course_mismatches": mismatches,
           "note": "document ownership moved; chunks.course_id re-derived from the parent chain "
                   "in the same transaction; bytes/citation snapshots untouched; "
                   "retrieval still filters on documents.course_id"})


def cmd_status(args) -> None:
    from sqlalchemy import text
    s = _settings()
    with _engine(s).connect() as conn:
        rows = conn.execute(text("""
            SELECT dv.id, d.name, dv.version_no, dv.status, dv.is_current, dv.error_code,
                   dv.error_message, dv.attempt_count, dv.total_attempts, dv.heartbeat_at,
                   dv.embedding_space_id, dv.embedding_dim, dv.storage_path,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_version_id=dv.id) AS chunks,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_version_id=dv.id
                     AND c.embedding IS NOT NULL) AS vectorized
              FROM document_versions dv
              JOIN documents d ON d.id=dv.document_id
              JOIN courses c2 ON c2.id=d.course_id
             WHERE (CAST(:course AS text) IS NULL OR c2.code=:course)
             ORDER BY dv.id
        """), {"course": args.course})
        out = [dict(r) for r in rows.mappings().all()]
        for row in out:
            for key, value in list(row.items()):
                if hasattr(value, "isoformat"):
                    row[key] = value.isoformat()
    _emit({"ok": True, "versions": out})


def cmd_retry(args) -> None:
    from sqlalchemy import text
    s = _settings()
    with _engine(s).begin() as conn:
        result = conn.execute(text("""
            UPDATE document_versions
               SET status='pending', attempt_count=0, error_code=NULL, error_message=NULL,
                   worker_id=NULL, lease_until=NULL, heartbeat_at=NULL, finished_at=NULL
             WHERE id=:v AND status='failed' AND NOT is_current
        """), {"v": args.version})
        if result.rowcount != 1:
            _emit({"ok": False, "blocker": "RETRY_NOT_ALLOWED",
                   "message": "version must be failed and not current"})
            raise SystemExit(EXIT_BLOCKED)
        conn.execute(text("DELETE FROM chunks WHERE document_version_id=:v"), {"v": args.version})
    _emit({"ok": True, "version_id": args.version, "status": "pending",
           "attempt_count_reset": True, "chunks_cleared": True})


def cmd_evidence(args) -> None:
    from app.ingest.evidence import collect_evidence
    s = _settings()
    with _engine(s).connect() as conn:
        _emit(collect_evidence(conn, args.version))


def cmd_worker(args) -> None:
    from app.ingest.worker import run_loop, run_once
    s = _settings()
    provider = _require_probe(s)
    engine = _engine(s)
    if args.loop:
        count = run_loop(s, engine, provider)
        _emit({"ok": True, "processed": count, "mode": "loop"})
    else:
        result = run_once(s, engine, provider)
        _emit({"ok": True, "task": result, "mode": "once"})


def cmd_ask(args) -> None:
    """Gate 2 maintainer-only minimal RAG loop; no student page, no HTTP API."""
    from app.rag.chat import ask
    s = _settings()
    s.validate_generation_contract()
    result = ask(_engine(s), s, course_code=args.course, username=args.username,
                 question=args.question, client_request_id=args.client_request_id,
                 conversation_id=args.conversation_id, generation_model=args.model)
    _emit(result)
    if not result.get("ok"):
        raise SystemExit(EXIT_BLOCKED)


def cmd_chat_evidence(args) -> None:
    """Read back a saved answer + its citation snapshots (real DB, no regeneration)."""
    from sqlalchemy import text
    s = _settings()
    with _engine(s).connect() as conn:
        row = conn.execute(text("""
            SELECT m.id, m.content, m.status, m.generation_provider, m.generation_model,
                   m.prompt_version, m.retrieval_snapshot, m.latency_ms,
                   t.id AS turn_id, t.question, t.status AS turn_status
              FROM messages m JOIN chat_turns t ON t.assistant_message_id=m.id
             WHERE m.id=:m AND m.role='assistant'
        """), {"m": args.message}).mappings().first()
        if row is None:
            _emit({"ok": False, "code": "MESSAGE_NOT_FOUND"})
            raise SystemExit(EXIT_BLOCKED)
        payload = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(row).items()}
        payload["sources"] = conn.execute(text("""
            SELECT id, citation_index, chunk_id, document_version_id, version_no,
                   source_filename, page_start, page_end, snippet
              FROM message_sources WHERE message_id=:m ORDER BY citation_index
        """), {"m": args.message}).mappings().all()
        payload["sources"] = [dict(r) for r in payload["sources"]]
        _emit({"ok": True, "message": payload})


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("probe").set_defaults(func=cmd_probe)
    sub.add_parser("chat-probe").set_defaults(func=cmd_chat_probe)
    sub.add_parser("upgrade").set_defaults(func=cmd_upgrade)

    c = sub.add_parser("create-course")
    c.add_argument("--code", required=True); c.add_argument("--name", required=True)
    c.add_argument("--description", default=""); c.add_argument("--open", action="store_true")
    c.set_defaults(func=cmd_create_course)

    c = sub.add_parser("create-student")
    c.add_argument("--username", required=True); c.add_argument("--password", required=True)
    c.add_argument("--display-name", default="")
    c.set_defaults(func=cmd_create_student)

    c = sub.add_parser("import")
    c.add_argument("--course", required=True); c.add_argument("--file", required=True)
    c.set_defaults(func=cmd_import)

    m = sub.add_parser("move-document")
    m.add_argument("--from-course", required=True)
    m.add_argument("--to-course", required=True)
    m.add_argument("--name", action="append", required=True,
                   help="document name (path stem); repeatable")
    m.set_defaults(func=cmd_move_document)

    c = sub.add_parser("sync-chunk-course"); c.set_defaults(func=cmd_sync_chunk_course)
    c = sub.add_parser("status"); c.add_argument("--course", default=None); c.set_defaults(func=cmd_status)
    c = sub.add_parser("retry"); c.add_argument("--version", type=int, required=True); c.set_defaults(func=cmd_retry)
    c = sub.add_parser("evidence"); c.add_argument("--version", type=int, default=None)
    c.set_defaults(func=cmd_evidence)
    c = sub.add_parser("worker"); c.add_argument("--loop", action="store_true"); c.set_defaults(func=cmd_worker)

    a = sub.add_parser("ask")
    a.add_argument("--course", required=True)
    a.add_argument("--username", default="gate2_demo")
    a.add_argument("--question", required=True)
    a.add_argument("--client-request-id", default=None)
    a.add_argument("--conversation-id", type=int, default=None)
    a.add_argument("--model", default=None, help="override GENERATION_MODEL for this call")
    a.set_defaults(func=cmd_ask)

    e = sub.add_parser("chat-evidence")
    e.add_argument("--message", type=int, required=True)
    e.set_defaults(func=cmd_chat_evidence)
    return p


def main() -> None:
    global DOTENV_INFO
    DOTENV_INFO = load_dotenv()
    args = build_parser().parse_args()
    try:
        args.func(args)
    except (ConfigError, ProviderError) as exc:
        _emit({"ok": False, "blocker": type(exc).__name__, "message": str(exc)})
        raise SystemExit(EXIT_BLOCKED)
    except Exception as exc:
        _emit({"ok": False, "blocker": type(exc).__name__, "message": str(exc)[:500]})
        raise SystemExit(EXIT_BLOCKED)


if __name__ == "__main__":
    main()
