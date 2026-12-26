"""Gate 6 batch A: evidence-anchor columns on message_sources.

A citation points at a whole chunk; the anchor records which small span of that
chunk actually supports the sentence carrying [n], and which physical PDF page
that span lives on. Columns are NULLable so every pre-existing row (written by
the frozen v3 baseline and earlier gates) remains valid and falls back to the
full snippet + page-range hint. /sources recomputes an anchor on the fly for
such old rows and may persist it; no citation, snippet or vector is rewritten.

Revision ID: 0003_message_sources_anchor
Revises: 0002_import_idempotency_key
Create Date: 2026-12-26
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_message_sources_anchor"
down_revision = "0002_import_idempotency_key"
branch_labels = None
depends_on = None

COLUMNS = (
    ("anchor_text", sa.Text()),
    ("anchor_page", sa.Integer()),
    ("anchor_char_start", sa.Integer()),
    ("anchor_char_end", sa.Integer()),
    ("anchor_status", sa.Text()),
)


def upgrade() -> None:
    for name, type_ in COLUMNS:
        op.add_column("message_sources", sa.Column(name, type_, nullable=True))
    op.create_check_constraint(
        "ck_sources_anchor_status", "message_sources",
        "anchor_status IS NULL OR anchor_status IN ('matched','fallback')",
    )
    # A matched anchor always has its local span and page. A fallback has none.
    op.create_check_constraint(
        "ck_sources_anchor_shape", "message_sources",
        "anchor_status IS NULL OR anchor_status='fallback' OR "
        "(anchor_text IS NOT NULL AND anchor_page IS NOT NULL AND "
        " anchor_char_start IS NOT NULL AND anchor_char_end IS NOT NULL AND "
        " anchor_char_end > anchor_char_start)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_sources_anchor_shape", "message_sources", type_="check")
    op.drop_constraint("ck_sources_anchor_status", "message_sources", type_="check")
    for name, _ in reversed(COLUMNS):
        op.drop_column("message_sources", name)
