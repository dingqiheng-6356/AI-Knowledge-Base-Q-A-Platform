"""Real-PostgreSQL verification of the 0002 idempotency constraint.

Not a unit test: this script connects to the real DATABASE_URL and is run
explicitly (`PYTHONPATH=backend python tests/verify_0002_real_db.py`). All
probe rows are inserted inside ONE transaction that is rolled back, so the
production data (versions/chunks/vectors) is never modified.

Three assertions:
  1. pg_constraint declares exactly the six importer columns.
  2. Same 4 old-key columns + different chunk_size/overlap is now ALLOWED
     (the old constraint would have rejected it).
  3. Same six columns twice is REJECTED with uq_dv_import_idempotency.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)
EXPECTED = ["document_id", "content_sha256", "chunker_version",
            "chunk_size", "chunk_overlap", "embedding_space_id"]


def constraint_columns(conn) -> list[str]:
    return list(conn.execute(text("""
        SELECT a.attname
          FROM pg_constraint c
          JOIN unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord) ON TRUE
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
         WHERE c.conname = 'uq_dv_import_idempotency'
           AND c.conrelid = 'document_versions'::regclass
         ORDER BY k.ord
    """)).scalars())


def main() -> None:
    with engine.connect() as conn:
        print("alembic_version:", conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all())
        print("constraint def:", conn.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname='uq_dv_import_idempotency'")).scalar())
        cols = constraint_columns(conn)
        print("constraint columns:", cols)
        assert cols == EXPECTED, f"constraint columns diverge from importer query: {cols}"
        base = conn.execute(text("""
            SELECT document_id, content_sha256, chunker_version, chunk_size,
                   chunk_overlap, embedding_space_id, embedding_provider,
                   embedding_model, embedding_model_version, embedding_dim,
                   embedding_base_url_id
              FROM document_versions ORDER BY id LIMIT 1
        """)).mappings().one()
        print("base version six-tuple:", [base[k] for k in EXPECTED])
        max_no = conn.execute(text("SELECT MAX(version_no) FROM document_versions "
                                   "WHERE document_id=:d"), {"d": base["document_id"]}).scalar()
        before = conn.execute(text("SELECT COUNT(*) FROM document_versions")).scalar()
        chunks_before = conn.execute(text("SELECT COUNT(*) FROM chunks")).scalar()

        def params(version_no: int, size: int, overlap: int, tag: str) -> dict:
            return {
                "d": base["document_id"], "v": version_no, "sha": base["content_sha256"],
                "cv": base["chunker_version"], "size": size, "overlap": overlap,
                "sid": base["embedding_space_id"], "provider": base["embedding_provider"],
                "model": base["embedding_model"], "model_version": base["embedding_model_version"],
                "dim": base["embedding_dim"], "base_url_id": base["embedding_base_url_id"],
                "fn": f"verify-{tag}.pdf", "path": f"/tmp/verify-0002/{tag}/{base['content_sha256']}.pdf",
                "mime": "application/pdf",
            }

        insert = text("""
            INSERT INTO document_versions (
              document_id, version_no, content_sha256, source_filename, storage_path, mime_type,
              chunker_version, chunk_size, chunk_overlap, embedding_provider, embedding_model,
              embedding_model_version, embedding_dim, embedding_base_url_id, embedding_space_id)
            VALUES (:d, :v, :sha, :fn, :path, :mime, :cv, :size, :overlap,
                    :provider, :model, :model_version, :dim, :base_url_id, :sid)
        """)

        conn.rollback()  # close the autobegun read transaction before the write transaction
        trans = conn.begin()  # everything below is rolled back
        try:
            # (2) same old 4-key, different split config -> must be allowed now
            conn.execute(insert, params(max_no + 1, 400, 60, "different-split"))
            print("CASE A same 4 old-key columns, chunk_size=400/overlap=60: INSERT ACCEPTED (expected)")
            # (3a) exact same six-tuple as the row just inserted -> must be rejected
            try:
                with conn.begin_nested():
                    conn.execute(insert, params(max_no + 2, 400, 60, "duplicate-six"))
                raise AssertionError("CASE B duplicate six-tuple was accepted (constraint broken)")
            except IntegrityError as exc:
                assert "uq_dv_import_idempotency" in str(exc.orig), str(exc.orig)
                print("CASE B duplicate six-tuple: REJECTED by uq_dv_import_idempotency (expected)")
            # (3b) exact same six-tuple as an existing real version -> must be rejected
            try:
                with conn.begin_nested():
                    conn.execute(insert, params(max_no + 3, base["chunk_size"],
                                                base["chunk_overlap"], "duplicate-real"))
                raise AssertionError("CASE C duplicate of real version was accepted (constraint broken)")
            except IntegrityError as exc:
                assert "uq_dv_import_idempotency" in str(exc.orig), str(exc.orig)
                print("CASE C duplicate of existing real version: REJECTED (expected)")
        finally:
            trans.rollback()

        after = conn.execute(text("SELECT COUNT(*) FROM document_versions")).scalar()
        chunks_after = conn.execute(text("SELECT COUNT(*) FROM chunks")).scalar()
        print("rows after rollback:", after, "(before:", before, ")")
        print("chunks after rollback:", chunks_after, "(before:", chunks_before, ")")
        assert (after, chunks_after) == (before, chunks_before), "verification leaked rows"
        assert constraint_columns(conn) == EXPECTED
        print("RESULT: PASS - DB constraint matches importer.py; probe rows rolled back")


if __name__ == "__main__":
    main()
