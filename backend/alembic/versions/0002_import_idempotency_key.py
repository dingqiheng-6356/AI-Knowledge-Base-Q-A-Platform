"""Gate 1 follow-up: align the DB idempotency key with importer.register_import().

Revision ID: 0002_import_idempotency_key
Revises: 0001_initial
Create Date: 2026-12-24

0001 declared UNIQUE (document_id, content_sha256, chunker_version,
embedding_space_id), but register_import() looks up (and the Gate 1 review P2
fix requires) the six columns including chunk_size and chunk_overlap. With the
old constraint, importing the same file at a different split size was rejected
by the DB even though the application intentionally wanted a new version.

0001_initial.py is NOT modified: real databases already ran it. This migration
drops the old constraint and recreates it with the six-column key. The new key
is strictly more specific, so existing rows that satisfied the old constraint
cannot violate the new one. No data is rewritten, no vectors are touched.

No credentials are read or stored by this migration.
"""

from alembic import op

revision = "0002_import_idempotency_key"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_dv_import_idempotency"
TABLE = "document_versions"

# Must stay identical to the WHERE clause in app/ingest/importer.py and to the
# INSERT columns in that function. Kept as a module-level constant so tests can
# assert the DB contract and the application query never diverge again.
IDEMPOTENCY_COLUMNS = (
    "document_id",
    "content_sha256",
    "chunker_version",
    "chunk_size",
    "chunk_overlap",
    "embedding_space_id",
)
OLD_COLUMNS = ("document_id", "content_sha256", "chunker_version", "embedding_space_id")


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="unique")
    op.create_unique_constraint(CONSTRAINT, TABLE, list(IDEMPOTENCY_COLUMNS))


def downgrade() -> None:
    # Reverting narrows the key again; it fails loudly (as it should) if rows
    # exist that differ only by chunk_size/chunk_overlap.
    op.drop_constraint(CONSTRAINT, TABLE, type_="unique")
    op.create_unique_constraint(CONSTRAINT, TABLE, list(OLD_COLUMNS))
