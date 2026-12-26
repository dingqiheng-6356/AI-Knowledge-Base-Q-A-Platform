"""Gate 5: freeze the exact RAG configuration and corpus versions before evaluation.

Writes logs/gate5_frozen_config.json (no secrets).  Re-run any time to check
the baseline has not drifted: compare the `source_sha256` and `corpus` blocks.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)

SOURCE_FILES = [
    "backend/app/rag/prompt.py",
    "backend/app/rag/retriever.py",
    "backend/app/rag/chunker.py",
    "backend/app/rag/chat.py",
    "backend/app/rag/citations.py",
    "backend/app/config.py",
    "backend/app/constants.py",
    "backend/app/providers/openai_compatible.py",
]

snapshot = {
    "frozen_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    "purpose": "第 5 关第一轮基线评估的冻结配置；评估期间不得修改检索/prompt/chunk 配置",
    "config": settings.public_dict(),
    "runtime": {
        "generation_max_tokens": settings.generation_max_tokens,
        "generation_temperature": settings.generation_temperature,
        "generation_max_retries": settings.generation_max_retries,
        "generation_timeout_seconds": settings.generation_timeout_seconds,
        "recent_messages": settings.recent_messages,
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
    },
    "source_sha256": {
        p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()[:32] for p in SOURCE_FILES
    },
}

with engine.connect() as conn:
    snapshot["alembic_version"] = conn.execute(
        text("SELECT version_num FROM alembic_version")).scalar()
    snapshot["corpus"] = [dict(r) for r in conn.execute(text("""
        SELECT co.code AS course_code, d.name AS document_name, dv.id AS version_id,
               dv.version_no, dv.status, dv.is_current, dv.source_filename,
               dv.content_sha256, dv.embedding_space_id, dv.embedding_dim,
               (SELECT COUNT(*) FROM chunks c WHERE c.document_version_id=dv.id) AS chunks,
               (SELECT COUNT(*) FROM chunks c WHERE c.document_version_id=dv.id
                  AND c.embedding IS NOT NULL) AS vectorized
          FROM document_versions dv
          JOIN documents d ON d.id=dv.document_id
          JOIN courses co ON co.id=d.course_id
         WHERE dv.is_current AND dv.status='ready'
         ORDER BY dv.id
    """)).mappings().all()]
    snapshot["vector_dims_in_use"] = [dict(r) for r in conn.execute(text("""
        SELECT vector_dims(embedding) AS dim, COUNT(*) AS n
          FROM chunks WHERE embedding IS NOT NULL GROUP BY 1 ORDER BY 1
    """)).mappings().all()]
    snapshot["chunk_course_mismatches"] = conn.execute(text("""
        SELECT COUNT(*) FROM chunks c
          JOIN document_versions dv ON dv.id=c.document_version_id
          JOIN documents d ON d.id=dv.document_id
         WHERE c.course_id IS DISTINCT FROM d.course_id
    """)).scalar_one()

out = ROOT / "logs" / "gate5_frozen_config.json"
out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"out": str(out), "prompt_version": settings.prompt_version,
                  "top_k": settings.top_k, "embedding_model": settings.embedding_model,
                  "embedding_dim": settings.embedding_dim,
                  "space_id": settings.space_id,
                  "generation_model": settings.generation_model,
                  "ready_current_versions": len(snapshot["corpus"]),
                  "vector_dims_in_use": snapshot["vector_dims_in_use"],
                  "chunk_course_mismatches": snapshot["chunk_course_mismatches"]},
                 ensure_ascii=False, indent=2))
