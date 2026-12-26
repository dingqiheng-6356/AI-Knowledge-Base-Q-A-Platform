"""Database engine helpers. A missing/unreachable DB is a reported blocker."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from app.config import Settings


class DatabaseUnavailable(RuntimeError):
    pass


def build_engine(settings: Settings) -> Engine:
    if not settings.database_url:
        raise DatabaseUnavailable("DATABASE_URL is not configured")
    return create_engine(settings.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
