"""Maintainer-only import registration: idempotent version creation + config snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.ingest.storage import sha256_file, store_source, version_storage_path
from app.sql import text


class ImportError_(RuntimeError):
    pass


@dataclass(frozen=True)
class ImportResult:
    version_id: int
    document_id: int
    version_no: int
    created: bool
    storage_path: str
    content_sha256: str
    space_id: str

    def public_dict(self) -> dict:
        return {"version_id": self.version_id, "document_id": self.document_id,
                "version_no": self.version_no, "created": self.created,
                "storage_path": self.storage_path, "content_sha256": self.content_sha256,
                "space_id": self.space_id}


def register_import(conn, settings: Settings, *, course_code: str,
                    file_path: str | Path) -> ImportResult:
    path = Path(file_path)
    suffix = path.suffix.lower()
    if suffix not in (".pdf", ".txt"):
        raise ImportError_("first version supports text PDF and TXT only")
    if not path.is_file():
        raise ImportError_(f"file not found: {path}")

    course = conn.execute(text("SELECT id FROM courses WHERE code=:code"), {"code": course_code}).mappings().first()
    if course is None:
        raise ImportError_(f"course not found (create it with create-course first): {course_code}")
    course_id = course["id"]
    name = path.stem
    digest = sha256_file(path)

    document = conn.execute(
        text("SELECT id FROM documents WHERE course_id=:c AND name=:n"),
        {"c": course_id, "n": name},
    ).mappings().first()
    if document is None:
        document_id = conn.execute(
            text("INSERT INTO documents (course_id, name) VALUES (:c, :n) RETURNING id"),
            {"c": course_id, "n": name},
        ).scalar_one()
    else:
        document_id = document["id"]

    # Gate 1 review P2: chunk_size/chunk_overlap belong to the idempotency key.
    # Changing the split length without bumping CHUNKER_VERSION must create a new
    # version rather than silently hit the old one.
    existing = conn.execute(text(
        "SELECT id, version_no, storage_path FROM document_versions "
        "WHERE document_id=:d AND content_sha256=:sha AND chunker_version=:cv "
        "AND chunk_size=:size AND chunk_overlap=:overlap AND embedding_space_id=:sid"
    ), {"d": document_id, "sha": digest, "cv": settings.chunker_version,
        "size": settings.chunk_size, "overlap": settings.chunk_overlap,
        "sid": settings.space_id}).mappings().first()
    if existing is not None:
        return ImportResult(existing["id"], document_id, existing["version_no"], False,
                            existing["storage_path"], digest, settings.space_id)

    version_no = conn.execute(text(
        "SELECT COALESCE(MAX(version_no), 0) + 1 FROM document_versions WHERE document_id=:d"
    ), {"d": document_id}).scalar_one()
    storage_path = version_storage_path(settings, course_id=course_id, document_id=document_id,
                                       version_no=version_no, content_sha256=digest, suffix=suffix)
    store_source(path, storage_path)

    version_id = conn.execute(text("""
        INSERT INTO document_versions (
          document_id, version_no, content_sha256, source_filename, storage_path, mime_type,
          status, is_current, chunker_version, chunk_size, chunk_overlap,
          embedding_provider, embedding_model, embedding_model_version, embedding_dim,
          embedding_base_url_id, embedding_space_id)
        VALUES (
          :d, :v, :sha, :fn, :path, :mime,
          'pending', false, :cv, :size, :overlap,
          :provider, :model, :model_version, :dim,
          :base_url_id, :sid)
        RETURNING id
    """), {
        "d": document_id, "v": version_no, "sha": digest, "fn": path.name,
        "path": storage_path, "mime": "application/pdf" if suffix == ".pdf" else "text/plain",
        "cv": settings.chunker_version, "size": settings.chunk_size, "overlap": settings.chunk_overlap,
        "provider": settings.embedding_provider, "model": settings.embedding_model,
        "model_version": settings.embedding_model_version, "dim": settings.embedding_dim,
        "base_url_id": settings.embedding_base_url_id, "sid": settings.space_id,
    }).scalar_one()
    return ImportResult(version_id, document_id, version_no, True, storage_path, digest, settings.space_id)
