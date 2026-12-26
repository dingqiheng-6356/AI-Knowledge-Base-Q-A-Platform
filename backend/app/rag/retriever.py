"""Exact pgvector cosine retrieval with the frozen §4.4 filters.

No keyword search, no hybrid retrieval, no reranker. Course isolation uses the
parent chain (chunks -> document_versions -> documents), never the redundant
columns; both the version snapshot and every chunk row must carry the same
embedding_space_id as the query vector.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import Settings


@dataclass(frozen=True)
class RetrievedChunk:
    citation_index: int
    chunk_id: int
    document_version_id: int
    document_id: int
    version_no: int
    source_filename: str
    page_start: int | None
    page_end: int | None
    content: str
    distance: float

    def public_dict(self, *, preview: int = 160) -> dict:
        return {
            "id": self.citation_index,
            "chunk_id": self.chunk_id,
            "document_version_id": self.document_version_id,
            "document_id": self.document_id,
            "version": self.version_no,
            "source_filename": self.source_filename,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "distance": round(self.distance, 8),
            "snippet_preview": self.content[:preview],
        }


def vector_literal(vector: list[float]) -> str:
    """pgvector text literal; bound into CAST(:q AS vector) (proven on the real DB)."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


RETRIEVAL_SQL = """
    SELECT c.id AS chunk_id, c.content, c.page_start, c.page_end,
           dv.id AS document_version_id, dv.version_no, dv.source_filename,
           d.id AS document_id,
           (c.embedding <=> CAST(:q AS vector)) AS distance
      FROM chunks c
      JOIN document_versions dv ON dv.id = c.document_version_id
      JOIN documents d          ON d.id = dv.document_id
     WHERE d.course_id = :course_id
       AND dv.is_current = true AND dv.status = 'ready'
       AND dv.embedding_space_id = :sid
       AND c.embedding_space_id  = :sid
       AND c.embedding IS NOT NULL
       AND vector_dims(c.embedding) = :dim
     ORDER BY c.embedding <=> CAST(:q AS vector)
     LIMIT :k
"""


def retrieve(conn: Connection, settings: Settings, query_vector: list[float],
             course_id: int) -> list[RetrievedChunk]:
    if len(query_vector) != settings.embedding_dim:
        raise ValueError("query vector dimension differs from EMBEDDING_DIM")
    rows = conn.execute(text(RETRIEVAL_SQL), {
        "q": vector_literal(query_vector),
        "course_id": course_id,
        "sid": settings.space_id,
        "dim": settings.embedding_dim,
        "k": settings.top_k,
    }).mappings().all()
    return [
        RetrievedChunk(
            citation_index=i + 1,
            chunk_id=row["chunk_id"], content=row["content"],
            page_start=row["page_start"], page_end=row["page_end"],
            document_version_id=row["document_version_id"],
            document_id=row["document_id"], version_no=row["version_no"],
            source_filename=row["source_filename"],
            distance=float(row["distance"]),
        )
        for i, row in enumerate(rows)
    ]


def snapshot_dict(chunks: list[RetrievedChunk], settings: Settings, *,
                  trace: dict | None = None, latency: dict | None = None) -> dict:
    """messages.retrieval_snapshot: Top K candidates + an auditable turn trace.

    Gate 2 second review (P1-1): the rewrite text, rewrite mode, the real Top K,
    the observed models, the decision reason and the raw model output are stored
    on the assistant message itself, so a bad HTTP answer can be diagnosed from
    the DB record instead of guessing about "model instability".
    """
    snap = {
        "top_k": settings.top_k,
        "embedding_space_id": settings.space_id,
        "embedding_model": settings.embedding_model,
        "course_scope": "is_current AND status='ready'",
        "candidates": [c.public_dict() for c in chunks],
        "prompt_version": settings.prompt_version,
        "generation_model": settings.generation_model,
    }
    if latency:
        snap["latency_ms"] = latency
    if trace:
        # Explicit allow-list: never persist credentials, cookies or JWTs.
        for key in ("original_question", "retrieval_question", "rewrite_mode",
                    "rewrite_provider", "query_model_observed", "generation_provider",
                    "generation_model", "generation_usage", "prompt_version",
                    "reason", "stage", "raw_model_answer", "citation_valid",
                    "citation_invalid_removed", "recorded_at"):
            if trace.get(key) is not None:
                snap[key] = trace[key]
    return snap
