"""Minimal stdlib-only ``.env`` loader for the maintainer CLI and Alembic.

No third-party dependency is added: the project must stay runnable on a machine
where only ``backend/requirements.txt`` is installed. Values are never returned
or logged by this module, only key names, so a probe/migration log cannot leak
``EMBEDDING_API_KEY``.

Precedence: an existing ``os.environ`` value always wins (``override=False``).
That keeps ``python -m alembic ... --sql`` with an explicit ``EMBEDDING_DIM``
override and unit tests with ``mock.patch.dict`` working unchanged.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def find_dotenv(start: Path | None = None) -> Path | None:
    """Nearest ``.env`` walking upwards from ``app/`` (repo root locally, /app in image)."""
    base = (start or Path(__file__).resolve().parent).resolve()
    if base.is_file():
        base = base.parent
    for directory in (base, *base.parents):
        candidate = directory / ".env"
        if candidate.is_file():
            return candidate
    return None


def parse_dotenv(path: Path) -> tuple[dict[str, str], list[str]]:
    """Return (key -> value, skipped lines without a valid KEY=VALUE pair).

    Non-``KEY=VALUE`` text (e.g. a stray Chinese comment line without ``#``) is
    skipped rather than raising, so one descriptive line cannot break startup;
    the skipped lines are reported for diagnosis.
    """
    values: dict[str, str] = {}
    skipped: list[str] = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not _KEY.match(key):
            skipped.append(raw)
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values, skipped


def load_dotenv(path: Path | str | None = None, *, override: bool = False) -> dict:
    """Load ``.env`` into ``os.environ`` and return non-secret loading metadata."""
    target = Path(path) if path is not None else find_dotenv()
    if target is None or not target.is_file():
        return {"loaded": False, "path": None, "keys": [], "already_set": [], "skipped_lines": []}
    values, skipped = parse_dotenv(target)
    loaded, already_set = [], []
    for key, value in values.items():
        if not override and key in os.environ:
            already_set.append(key)
            continue
        os.environ[key] = value
        loaded.append(key)
    return {"loaded": True, "path": str(target), "keys": loaded,
            "already_set": already_set, "skipped_lines": skipped}
