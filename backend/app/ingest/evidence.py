"""Collect one real-import RAG evidence record. Never includes credentials."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection


def collect_evidence(conn: Connection, version_id: int | None = None) -> dict:
    """If version_id is None, take the first ready/current version (arbitrary, documented)."""
    if version_id is None:
        version_id = conn.execute(text(
            "SELECT id FROM document_versions WHERE is_current AND status='ready' "
            "ORDER BY id LIMIT 1"
        )).scalar()
        conn.commit()
        if version_id is None:
            return {"ok": False, "code": "NO_READY_VERSION",
                    "message": "no ready/current version; a real import has not been verified"}
    row = conn.execute(text("""
        SELECT c.id AS chunk_id, c.chunk_index, c.page_start, c.page_end,
               c.chunker_version, c.chunk_size, c.chunk_overlap, c.content_sha256,
               c.content, vector_dims(c.embedding) AS measured_dim, c.embedding_space_id,
               dv.id AS version_id, dv.version_no, dv.status, dv.is_current,
               dv.embedding_dim, dv.embedding_provider, dv.embedding_model,
               dv.embedding_model_version, dv.embedding_space_id AS version_space_id,
               dv.processing_report, dv.source_filename, dv.storage_path
          FROM chunks c
          JOIN document_versions dv ON dv.id = c.document_version_id
         WHERE dv.id = :v AND c.embedding IS NOT NULL
         ORDER BY c.chunk_index
         LIMIT 1
    """), {"v": version_id}).mappings().first()
    conn.commit()
    if row is None:
        return {"ok": False, "code": "NO_VECTORIZED_CHUNK",
                "message": "no chunk with a real vector for this version"}
    return {
        "ok": True,
        "code": "OK",
        "chunk": {
            "chunk_id": row["chunk_id"], "chunk_index": row["chunk_index"],
            "page_start": row["page_start"], "page_end": row["page_end"],
            "content_sha256": row["content_sha256"],
            "content_preview": row["content"][:120],
            "measured_dim": row["measured_dim"],
            "embedding_space_id": row["embedding_space_id"],
        },
        "chunking": {"chunker_version": row["chunker_version"],
                     "chunk_size": row["chunk_size"], "chunk_overlap": row["chunk_overlap"]},
        "version": {"version_id": row["version_id"], "version_no": row["version_no"],
                    "status": row["status"], "is_current": row["is_current"],
                    "embedding_dim": row["embedding_dim"],
                    "embedding_space_id": row["version_space_id"],
                    "provider": row["embedding_provider"], "model": row["embedding_model"],
                    "model_version": row["embedding_model_version"],
                    "source_filename": row["source_filename"],
                    "storage_path": row["storage_path"]},
        "processing_report": row["processing_report"],
    }
