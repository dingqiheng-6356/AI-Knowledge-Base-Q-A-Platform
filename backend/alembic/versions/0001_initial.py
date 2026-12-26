"""Gate 1 initial schema: 10 tables, constraints, triggers, pgvector column.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-23

The vector dimension is parameterized by EMBEDDING_DIM (must be explicitly set).
No credentials are read or stored by this migration.
"""

import os
from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

CHAT_STATUSES = "('pending','completed','failed','insufficient_evidence','needs_clarification')"
VERSION_STATUSES = "('pending','processing','ready','failed','replaced')"


def _dim() -> int:
    raw = os.environ.get("EMBEDDING_DIM")
    if not raw or not raw.isdigit() or int(raw) <= 0:
        raise RuntimeError("EMBEDDING_DIM must be a positive integer to build the vector column")
    return int(raw)


try:
    from pgvector.sqlalchemy import Vector as _Vector
except ImportError:  # allows static inspection of the migration without the package installed
    from sqlalchemy.types import UserDefinedType

    class _Vector(UserDefinedType):
        cache_ok = True

        def __init__(self, dim):
            self.dim = dim

        def get_col_spec(self, **kw):
            return f"vector({self.dim})"


def upgrade() -> None:
    dim = _dim()
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "students",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("username", name="uq_students_username"),
    )

    op.create_table(
        "courses",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_open", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("code", name="uq_courses_code"),
    )

    op.create_table(
        "documents",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("course_id", sa.BigInteger(), sa.ForeignKey("courses.id"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("course_id", "name", name="uq_documents_course_name"),
    )

    op.create_table(
        "document_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("document_id", sa.BigInteger(), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("source_filename", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.Column("lease_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("chunker_version", sa.Text(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False),
        sa.Column("embedding_provider", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("embedding_model_version", sa.Text(), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("embedding_base_url_id", sa.Text(), nullable=False),
        sa.Column("embedding_space_id", sa.Text(), nullable=False),
        sa.Column("processing_report", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("storage_available", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "version_no", name="uq_dv_document_version"),
        sa.UniqueConstraint("storage_path", name="uq_dv_storage_path"),
        sa.UniqueConstraint("document_id", "content_sha256", "chunker_version", "embedding_space_id",
                            name="uq_dv_import_idempotency"),
        sa.UniqueConstraint("id", "embedding_space_id", name="uq_dv_id_space"),
        sa.CheckConstraint(f"status IN {VERSION_STATUSES}", name="ck_dv_status"),
        sa.CheckConstraint("NOT is_current OR status='ready'", name="ck_dv_current_ready"),
        sa.CheckConstraint("(status='replaced' AND NOT is_current) OR status<>'replaced'",
                           name="ck_dv_replaced_not_current"),
        sa.CheckConstraint("embedding_dim > 0", name="ck_dv_dim_positive"),
    )
    op.create_index("ix_dv_document_status", "document_versions", ["document_id", "status"])
    op.create_index("ix_dv_status_lease", "document_versions", ["status", "lease_until"])
    op.execute("CREATE UNIQUE INDEX uq_dv_one_current ON document_versions (document_id) WHERE is_current")

    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("document_version_id", sa.BigInteger(), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("course_id", sa.BigInteger(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=True),
        sa.Column("embedding", _Vector(dim), nullable=True),
        sa.Column("embedding_model_version", sa.Text(), nullable=True),
        sa.Column("embedding_space_id", sa.Text(), nullable=False),
        sa.Column("chunker_version", sa.Text(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("chunk_overlap", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], name="fk_chunks_version"),
        sa.ForeignKeyConstraint(["document_version_id", "embedding_space_id"],
                                ["document_versions.id", "document_versions.embedding_space_id"],
                                name="fk_chunks_version_space"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_chunks_document"),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], name="fk_chunks_course"),
        sa.UniqueConstraint("document_version_id", "chunk_index", name="uq_chunks_version_index"),
        sa.CheckConstraint("((page_start IS NULL AND page_end IS NULL) OR "
                           "(page_start IS NOT NULL AND page_end IS NOT NULL AND page_end >= page_start))",
                           name="ck_chunks_page_range"),
        sa.CheckConstraint("embedding IS NULL OR (embedding_space_id IS NOT NULL "
                           "AND embedding_model_version IS NOT NULL)", name="ck_chunks_embedding_space"),
    )
    op.execute("CREATE INDEX ix_chunks_with_embedding ON chunks (document_version_id) "
               "WHERE embedding IS NOT NULL")
    op.create_index("ix_chunks_course_version", "chunks", ["course_id", "document_version_id"])

    op.create_table(
        "conversations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("student_id", sa.BigInteger(), sa.ForeignKey("students.id"), nullable=False),
        sa.Column("course_id", sa.BigInteger(), sa.ForeignKey("courses.id"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=sa.text("'新对话'")),
        sa.Column("title_source", sa.Text(), nullable=False, server_default=sa.text("'placeholder'")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("title_source IN ('placeholder','first_question')", name="ck_conv_title_source"),
    )
    op.create_index("ix_conv_student_updated", "conversations", ["student_id", sa.text("updated_at DESC")])

    # Cyclic FK: create chat_turns WITHOUT the two message FKs, then messages,
    # then add the deferrable FKs. Insertion order in one transaction:
    #   chat_turns (NULL message ids) -> user message -> assistant message
    #   -> UPDATE chat_turns SET user_message_id/assistant_message_id -> COMMIT.
    op.create_table(
        "chat_turns",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("conversation_id", sa.BigInteger(), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("client_request_id", sa.Text(), nullable=False),
        sa.Column("user_message_id", sa.BigInteger(), nullable=True),
        sa.Column("assistant_message_id", sa.BigInteger(), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("owner", sa.Text(), nullable=True),
        sa.Column("lease_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.UniqueConstraint("conversation_id", "client_request_id", name="uq_turns_request_id"),
        sa.UniqueConstraint("user_message_id", name="uq_turns_user_message"),
        sa.UniqueConstraint("assistant_message_id", name="uq_turns_assistant_message"),
        sa.CheckConstraint(f"status IN {CHAT_STATUSES}", name="ck_turns_status"),
    )
    op.create_index("ix_turns_status_lease", "chat_turns", ["status", "lease_until"])

    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("conversation_id", sa.BigInteger(), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("turn_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("reply_to_message_id", sa.BigInteger(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("generation_provider", sa.Text(), nullable=True),
        sa.Column("generation_model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("retrieval_snapshot", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("latency_ms", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["turn_id"], ["chat_turns.id"], name="fk_messages_turn",
                                deferrable=True, initially="DEFERRED"),
        sa.ForeignKeyConstraint(["reply_to_message_id"], ["messages.id"], name="fk_messages_reply",
                                deferrable=True, initially="DEFERRED"),
        sa.CheckConstraint("role IN ('user','assistant')", name="ck_messages_role"),
        sa.CheckConstraint(f"status IN {CHAT_STATUSES}", name="ck_messages_status"),
        sa.CheckConstraint("((role='assistant' AND reply_to_message_id IS NOT NULL) "
                           "OR (role='user' AND reply_to_message_id IS NULL))", name="ck_messages_reply_shape"),
        # user messages stay 'completed'; only the assistant status follows chat_turns.status.
        sa.CheckConstraint("role<>'user' OR status='completed'", name="ck_messages_user_completed"),
    )
    op.create_index("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"])
    op.execute("CREATE UNIQUE INDEX uq_messages_one_user ON messages (turn_id) WHERE role='user'")
    op.execute("CREATE UNIQUE INDEX uq_messages_one_assistant ON messages (turn_id) WHERE role='assistant'")

    op.create_foreign_key("fk_turns_user_message", "chat_turns", "messages",
                          ["user_message_id"], ["id"], deferrable=True, initially="DEFERRED")
    op.create_foreign_key("fk_turns_assistant_message", "chat_turns", "messages",
                          ["assistant_message_id"], ["id"], deferrable=True, initially="DEFERRED")

    op.create_table(
        "message_sources",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("message_id", sa.BigInteger(), sa.ForeignKey("messages.id"), nullable=False),
        sa.Column("citation_index", sa.Integer(), nullable=False),
        sa.Column("chunk_id", sa.BigInteger(), sa.ForeignKey("chunks.id"), nullable=False),
        sa.Column("document_version_id", sa.BigInteger(), sa.ForeignKey("document_versions.id"), nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("source_filename", sa.Text(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("message_id", "citation_index", name="uq_sources_message_citation"),
    )
    op.create_index("ix_sources_message", "message_sources", ["message_id"])

    op.create_table(
        "feedback",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("message_id", sa.BigInteger(), sa.ForeignKey("messages.id"), nullable=False),
        sa.Column("student_id", sa.BigInteger(), sa.ForeignKey("students.id"), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("message_id", "student_id", name="uq_feedback_message_student"),
        sa.CheckConstraint("type IN ('helpful','unresolved','citation_inaccurate')", name="ck_feedback_type"),
    )

    # ---- Triggers ---------------------------------------------------------
    # P1-2: redundant chunk columns are overwritten from the parent chain and
    # document_version_id cannot be changed; retrieval itself joins the parents.
    op.execute("""
    CREATE OR REPLACE FUNCTION fn_chunks_parent_consistency() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
    DECLARE v_document_id bigint; v_course_id bigint;
    BEGIN
      IF TG_OP = 'UPDATE' AND NEW.document_version_id IS DISTINCT FROM OLD.document_version_id THEN
        RAISE EXCEPTION 'chunks.document_version_id is immutable';
      END IF;
      SELECT dv.document_id, d.course_id INTO v_document_id, v_course_id
        FROM document_versions dv JOIN documents d ON d.id = dv.document_id
       WHERE dv.id = NEW.document_version_id;
      IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown document_version_id %', NEW.document_version_id;
      END IF;
      NEW.document_id := v_document_id;
      NEW.course_id := v_course_id;
      RETURN NEW;
    END $fn$;
    """)
    op.execute("""
    CREATE TRIGGER trg_chunks_parent_consistency
    BEFORE INSERT OR UPDATE ON chunks
    FOR EACH ROW EXECUTE FUNCTION fn_chunks_parent_consistency();
    """)

    op.execute("""
    CREATE OR REPLACE FUNCTION fn_conversations_immutable() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
    BEGIN
      IF NEW.student_id IS DISTINCT FROM OLD.student_id OR NEW.course_id IS DISTINCT FROM OLD.course_id THEN
        RAISE EXCEPTION 'conversations.student_id/course_id are immutable';
      END IF;
      RETURN NEW;
    END $fn$;
    """)
    op.execute("""
    CREATE TRIGGER trg_conversations_immutable
    BEFORE UPDATE ON conversations
    FOR EACH ROW EXECUTE FUNCTION fn_conversations_immutable();
    """)

    op.execute("""
    CREATE OR REPLACE FUNCTION fn_messages_reply_same_turn() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
    BEGIN
      IF NEW.role = 'assistant' THEN
        IF NOT EXISTS (SELECT 1 FROM messages m
                        WHERE m.id = NEW.reply_to_message_id
                          AND m.turn_id = NEW.turn_id AND m.role = 'user') THEN
          RAISE EXCEPTION 'reply_to_message_id must point to the user message of the same turn';
        END IF;
      END IF;
      RETURN NEW;
    END $fn$;
    """)
    op.execute("""
    CREATE TRIGGER trg_messages_reply_same_turn
    BEFORE INSERT OR UPDATE ON messages
    FOR EACH ROW EXECUTE FUNCTION fn_messages_reply_same_turn();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_messages_reply_same_turn ON messages")
    op.execute("DROP TRIGGER IF EXISTS trg_conversations_immutable ON conversations")
    op.execute("DROP TRIGGER IF EXISTS trg_chunks_parent_consistency ON chunks")
    op.execute("DROP FUNCTION IF EXISTS fn_messages_reply_same_turn()")
    op.execute("DROP FUNCTION IF EXISTS fn_conversations_immutable()")
    op.execute("DROP FUNCTION IF EXISTS fn_chunks_parent_consistency()")
    for table in ("feedback", "message_sources", "messages", "chat_turns", "conversations",
                  "chunks", "document_versions", "documents", "courses", "students"):
        op.drop_table(table)
