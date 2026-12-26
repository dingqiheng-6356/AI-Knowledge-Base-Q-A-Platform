"""Gate 5 prerequisite: real-PostgreSQL check of the redundant column contract.

Run explicitly: PYTHONPATH=backend python tests/gate5_chunk_course_consistency.py

Assertions (all on the real DATABASE_URL, no mocks):
  1. The production DB currently has ZERO rows where
     documents.course_id != chunks.course_id (the Gate-4 defect is repaired).
  2. A transactional simulation of `move-document`: create two throwaway
     courses + one document + one version + one chunk (trigger initialises
     chunks.course_id from the parent chain), then UPDATE documents.course_id
     and call the exact `sync_chunk_course_ids` used by cmd_move_document;
     the chunk follows, and no mismatch exists anywhere in that transaction.
     Everything is rolled back, so no test rows survive.
  3. Retrieval SQL still filters on the parent chain (documents.course_id),
     never on chunks.course_id.
  4. Historical citation snapshots remain readable (message_sources join).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.cli import chunk_course_mismatches, sync_chunk_course_ids  # noqa: E402
from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402
from app.rag.retriever import RETRIEVAL_SQL, retrieve  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)
report: dict = {"checks": [], "real_database": True}


def check(name: str, ok: bool, detail) -> None:
    report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ": " + json.dumps(detail, ensure_ascii=False))
    if not ok:
        raise AssertionError(name)


def main() -> None:
    with engine.connect() as conn:
        report["alembic_version"] = conn.execute(
            text("SELECT version_num FROM alembic_version")).scalar()
        total = conn.execute(text("SELECT COUNT(*) FROM chunks")).scalar()
        report["total_chunks"] = total

        # 1. Production data: no document/chunk course divergence.
        mismatches = chunk_course_mismatches(conn)
        check("production_zero_mismatches", not mismatches, mismatches)
        check("production_chunks_present", total > 0, {"total_chunks": total})

        by_course = [dict(r) for r in conn.execute(text("""
            SELECT co.code, COUNT(*) AS chunks
              FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
              JOIN documents d ON d.id=dv.document_id
              JOIN courses co ON co.id=d.course_id
             GROUP BY 1 ORDER BY 1
        """)).mappings().all()]
        report["chunks_by_document_course"] = by_course
        check("test_course_chunks_point_to_test_course",
              any(r["code"] == "DS2026_TEST" and r["chunks"] == 29 for r in by_course), by_course)

        # 3. Retrieval SQL contract (static, but tied to the real frozen source).
        check("retrieval_uses_parent_chain",
              "d.course_id = :course_id" in RETRIEVAL_SQL
              and "c.course_id = :course_id" not in RETRIEVAL_SQL,
              {"sql_has": "WHERE d.course_id = :course_id",
               "sql_forbids": "c.course_id = :course_id"})

        # 4. Historical citation snapshots still resolvable via the parent chain.
        hist = [dict(r) for r in conn.execute(text("""
            SELECT COUNT(*) AS n,
                   COUNT(d.id) AS with_document,
                   COUNT(*) FILTER (WHERE c.course_id IS DISTINCT FROM d.course_id) AS inconsistent
              FROM message_sources ms
              JOIN chunks c ON c.id = ms.chunk_id
              JOIN document_versions dv ON dv.id = c.document_version_id
              JOIN documents d ON d.id = dv.document_id
        """)).mappings().all()]
        report["historical_citations"] = hist
        check("historical_citations_readable", hist and hist[0]["n"] > 0
              and hist[0]["n"] == hist[0]["with_document"]
              and hist[0]["inconsistent"] == 0, hist)

    # 2. Transactional simulation of the real move-document sequence.
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            src = conn.execute(text("""
                INSERT INTO courses (code, name, is_open) VALUES
                ('GATE5_TMP_SRC', 'gate5 temporary source', false) RETURNING id
            """)).scalar_one()
            dst = conn.execute(text("""
                INSERT INTO courses (code, name, is_open) VALUES
                ('GATE5_TMP_DST', 'gate5 temporary destination', false) RETURNING id
            """)).scalar_one()
            doc = conn.execute(text("""
                INSERT INTO documents (course_id, name) VALUES (:c, 'gate5_tmp_doc') RETURNING id
            """), {"c": src}).scalar_one()
            ver = conn.execute(text("""
                INSERT INTO document_versions (
                  document_id, version_no, content_sha256, source_filename, storage_path,
                  mime_type, status, chunker_version, chunk_size, chunk_overlap,
                  embedding_provider, embedding_model, embedding_model_version,
                  embedding_dim, embedding_base_url_id, embedding_space_id)
                SELECT :d, 1, 'gate5_tmp_sha', 'gate5_tmp.txt', 'gate5/tmp/v1/gate5_tmp.txt',
                       'text/plain', 'pending', :cv, :size, :overlap,
                       :provider, :model, :model_version, :dim, :base_url_id, :sid
                RETURNING id
            """), {"d": doc, "cv": settings.chunker_version, "size": settings.chunk_size,
                   "overlap": settings.chunk_overlap, "provider": settings.embedding_provider,
                   "model": settings.embedding_model, "model_version": settings.embedding_model_version,
                   "dim": settings.embedding_dim,
                   "base_url_id": settings.embedding_base_url_id, "sid": settings.space_id}).scalar_one()
            chunk_id = conn.execute(text("""
                INSERT INTO chunks (
                  document_version_id, document_id, course_id, chunk_index, content,
                  content_sha256, embedding_space_id, chunker_version, chunk_size, chunk_overlap)
                SELECT :v, dv.document_id, d.course_id, 0, 'gate5 temporary chunk text',
                       'gate5_tmp_chunk_sha', :sid, :cv, :size, :overlap
                  FROM document_versions dv JOIN documents d ON d.id=dv.document_id
                 WHERE dv.id=:v RETURNING id
            """), {"v": ver, "sid": settings.space_id, "cv": settings.chunker_version,
                   "size": settings.chunk_size, "overlap": settings.chunk_overlap}).scalar_one()
            initial = conn.execute(text("SELECT course_id FROM chunks WHERE id=:i"),
                                   {"i": chunk_id}).scalar_one()
            check("trigger_initialises_chunk_from_parent", initial == src,
                  {"chunk_course_id": initial, "document_course_id": src})

            # Exactly what cmd_move_document does: same transaction, same helper.
            conn.execute(text("UPDATE documents SET course_id=:c WHERE id=:d"),
                         {"c": dst, "d": doc})
            before_fix = chunk_course_mismatches(conn)
            check("parent_update_alone_creates_mismatch",
                  any(r["document_id"] == doc for r in before_fix),
                  [r for r in before_fix if r["document_id"] == doc])
            updated = sync_chunk_course_ids(conn, doc)
            after_fix = chunk_course_mismatches(conn)
            new_course = conn.execute(text("SELECT course_id FROM chunks WHERE id=:i"),
                                      {"i": chunk_id}).scalar_one()
            check("sync_updates_exactly_the_moved_chunks", updated == 1,
                  {"updated_chunks": updated})
            check("chunk_course_follows_parent", new_course == dst,
                  {"chunk_course_id": new_course, "document_course_id": dst})
            check("no_mismatch_anywhere_after_move", not after_fix, after_fix)
            report["transactional_move_simulation"] = {
                "source_course_id": src, "destination_course_id": dst,
                "document_id": doc, "version_id": ver, "chunk_id": chunk_id,
                "updated_chunks": updated, "rolled_back": True,
            }
        finally:
            tx.rollback()

    with engine.connect() as conn:
        check("rollback_left_no_temp_rows", conn.execute(text(
            "SELECT COUNT(*) FROM courses WHERE code LIKE 'GATE5_TMP_%'")).scalar() == 0
            and chunk_course_mismatches(conn) == [], {"temp_courses": 0,
                                                      "mismatches": chunk_course_mismatches(conn)})

    # 5. Real embedding + real pgvector retrieval: DS2026 must never return
    #    chunks owned by the isolated test course.
    from app.providers.registry import build_provider
    provider = build_provider(settings)
    embedding = provider.embed(["course_qa_citation_notes 引用链路测试说明 第 137 页 TXT 片段"])
    probe = embedding.vectors[0]
    with engine.connect() as conn:
        ds_id = conn.execute(text("SELECT id FROM courses WHERE code='DS2026'")).scalar_one()
        test_ids = set(conn.execute(text("""
            SELECT dv.id FROM document_versions dv JOIN documents d ON d.id=dv.document_id
             WHERE d.course_id=(SELECT id FROM courses WHERE code='DS2026_TEST')
        """)).scalars())
        hits = retrieve(conn, settings, probe, ds_id)
        leaked = [h.public_dict() for h in hits if h.document_version_id in test_ids]
        report["course_isolation_probe"] = {
            "query": "course_qa_citation_notes 引用链路测试说明 第 137 页 TXT 片段",
            "course_id": ds_id, "top_k": settings.top_k,
            "candidates": [h.public_dict() for h in hits],
            "test_course_version_ids": sorted(test_ids),
        }
        check("ds2026_retrieval_has_no_test_course_chunks", not leaked, leaked)

    report["result"] = "ALL_PASS"
    print(json.dumps({"result": report["result"],
                      "checks": len(report["checks"]),
                      "all_ok": all(c["ok"] for c in report["checks"])}, ensure_ascii=False))
    (ROOT / "logs" / "gate5_chunk_consistency_evidence.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
