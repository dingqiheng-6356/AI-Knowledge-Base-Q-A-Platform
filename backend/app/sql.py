"""SQL text() adapter: a real SQLAlchemy expression whenever SQLAlchemy is present.

The fallback carries the statement text ONLY. It never connects, never returns
rows and never produces data; it exists so pure control-flow unit tests can run
on a machine without third-party packages. Every command that actually needs a
database goes through app.db.build_engine(), which fails loudly if SQLAlchemy is
missing (see logs/gate1_cli_probe.log). This is NOT a fake database.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class _StatementCarrier:
    text: str


def text(statement: str):
    try:
        from sqlalchemy import text as sa_text
    except ImportError:
        return _StatementCarrier(statement)
    return sa_text(statement)


def statement_of(clause) -> str:
    """Read the SQL text from either a real TextClause or the offline carrier."""
    return getattr(clause, "text", str(clause))
