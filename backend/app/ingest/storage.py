"""Version-isolated source file storage: never overwrite an old version's bytes."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from app.config import Settings


class StorageConflict(RuntimeError):
    pass


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def version_storage_path(settings: Settings, *, course_id: int, document_id: int,
                         version_no: int, content_sha256: str, suffix: str) -> str:
    """<DOC_STORAGE_DIR>/<course>/<document>/v<N>/<sha12>.<ext>"""
    ext = suffix.lower().lstrip(".")
    return str(Path(settings.doc_storage_dir) / str(course_id) / str(document_id)
               / f"v{version_no}" / f"{content_sha256[:12]}.{ext}")


def store_source(src: Path | str, dest: str) -> str:
    """Atomic 'create if absent' copy. Existing file is never overwritten."""
    src = Path(src)
    dest_path = Path(dest)
    if not src.is_file():
        raise StorageConflict(f"source file missing: {src}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        if sha256_file(dest_path) == sha256_file(src):
            return dest  # idempotent hit; do not touch bytes
        raise StorageConflict(f"storage path exists with different content: {dest}")
    tmp = dest_path.with_name(dest_path.name + f".tmp-{os.getpid()}")
    shutil.copyfile(src, tmp)
    try:
        os.link(tmp, dest_path)  # atomic, fails if another worker created it first
    except FileExistsError:
        if sha256_file(dest_path) == sha256_file(src):
            return dest
        raise StorageConflict(f"storage path claimed by different content: {dest}")
    finally:
        tmp.unlink(missing_ok=True)
    try:
        os.chmod(dest_path, 0o444)  # best-effort read-only on POSIX
    except OSError:
        pass
    return dest
