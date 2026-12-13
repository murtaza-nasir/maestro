"""Baseline: the complete MAESTRO schema as of v0.1.10-alpha.

Creates, on an empty database, everything the application needs:

* extensions: uuid-ossp, vector (pgvector)
* every table, index and constraint declared in database/models.py
* things that only ever existed in the legacy SQL files and that the app
  relies on or benefits from: ON DELETE rules (init-db 01/06/07/08), server
  defaults, the ``update_updated_at_column`` trigger function and its triggers,
  document_chunks.dense_embedding as vector(1024), the HNSW / GIN indexes and
  the (doc_id, chunk_index) unique constraint (init-db 03/04), default
  system_settings rows.

Existing installs (tables present, no alembic_version) are brought up to this
exact shape by alembic/legacy_catchup.py and then stamped with this revision
(see database/init_postgres.py).

Revision ID: 0001
Revises:
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())
UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)

# Tables with an updated_at column that the legacy SQL kept fresh via trigger.
TRIGGER_TABLES = [
    "users",
    "documents",
    "document_groups",
    "chats",
    "missions",
    "document_processing_jobs",
    "writing_sessions",
    "drafts",
    "writing_session_stats",
    "system_settings",
    "research_reports",
]


def _id():
    return sa.Column("id", UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()"))


def _fk(column, target, ondelete=None, name=None):
    return sa.ForeignKeyConstraint([column], [target], ondelete=ondelete, name=name)


def _index(table, *columns, unique=False):
    op.create_index(op.f("ix_%s_%s" % (table, "_".join(columns))), table, list(columns), unique=unique)


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ---- users -----------------------------------------------------------
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("hashed_password", sa.String(), nullable=False),
        sa.Column("full_name", sa.String(), nullable=True),
        sa.Column("location", sa.String(), nullable=True),
        sa.Column("job_title", sa.String(), nullable=True),
        sa.Column("theme", sa.String(), nullable=True),
        sa.Column("color_scheme", sa.String(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("settings", JSONB, nullable=True),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("role", sa.String(), nullable=False, server_default="user"),
        sa.Column("user_type", sa.String(), nullable=False, server_default="individual"),
    )
    _index("users", "email", unique=True)
    _index("users", "id")
    _index("users", "username", unique=True)

    # ---- document_groups / chats / missions (circular FKs) ---------------
    # document_groups -> missions -> chats -> document_groups: create the
    # tables first, then add the two FKs that close the cycle.
    op.create_table(
        "document_groups",
        _id(),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_mission_id", UUID, nullable=True),
        sa.Column("auto_generated", sa.Boolean(), server_default=sa.false(), nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("user_id", "users.id", "CASCADE"),
    )
    _index("document_groups", "id")
    _index("document_groups", "source_mission_id")
    _index("document_groups", "user_id")

    op.create_table(
        "chats",
        _id(),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("document_group_id", UUID, nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("chat_type", sa.String(), nullable=False, server_default="research"),
        sa.Column("settings", JSONB, nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("user_id", "users.id", "CASCADE"),
        _fk("document_group_id", "document_groups.id", "SET NULL"),
    )
    _index("chats", "chat_type")
    _index("chats", "document_group_id")
    _index("chats", "id")
    _index("chats", "user_id")
    op.create_index("idx_chats_settings", "chats", ["settings"], postgresql_using="gin")

    op.create_table(
        "missions",
        _id(),
        sa.Column("chat_id", UUID, nullable=False),
        sa.Column("user_request", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("mission_context", JSONB, nullable=True),
        sa.Column("error_info", sa.Text(), nullable=True),
        sa.Column("generated_document_group_id", UUID, nullable=True),
        sa.Column("current_report_version", sa.Integer(), server_default="1", nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("chat_id", "chats.id", "CASCADE"),
        _fk("generated_document_group_id", "document_groups.id", "SET NULL"),
    )
    _index("missions", "chat_id")
    _index("missions", "generated_document_group_id")
    _index("missions", "id")
    _index("missions", "status")

    op.create_foreign_key(
        "document_groups_source_mission_id_fkey",
        "document_groups", "missions", ["source_mission_id"], ["id"], ondelete="SET NULL",
    )

    # ---- messages / execution logs / reports -----------------------------
    op.create_table(
        "messages",
        _id(),
        sa.Column("chat_id", UUID, nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("sources", JSONB, nullable=True),
        sa.Column("created_at", TS, nullable=True),
        _fk("chat_id", "chats.id", "CASCADE"),
    )
    _index("messages", "chat_id")
    _index("messages", "id")

    op.create_table(
        "mission_execution_logs",
        _id(),
        sa.Column("mission_id", UUID, nullable=False),
        sa.Column("timestamp", TS, nullable=False),
        sa.Column("agent_name", sa.String(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("input_summary", sa.Text(), nullable=True),
        sa.Column("output_summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="success"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("full_input", JSONB, nullable=True),
        sa.Column("full_output", JSONB, nullable=True),
        sa.Column("model_details", JSONB, nullable=True),
        sa.Column("tool_calls", JSONB, nullable=True),
        sa.Column("file_interactions", JSONB, nullable=True),
        sa.Column("cost", sa.Numeric(precision=10, scale=6), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("native_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        _fk("mission_id", "missions.id", "CASCADE"),
    )
    _index("mission_execution_logs", "agent_name")
    _index("mission_execution_logs", "id")
    _index("mission_execution_logs", "mission_id")
    _index("mission_execution_logs", "status")

    op.create_table(
        "research_reports",
        _id(),
        sa.Column("mission_id", UUID, nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.true(), nullable=True),
        sa.Column("revision_notes", sa.Text(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=True),
        sa.Column("updated_at", TS, server_default=sa.text("now()"), nullable=True),
        _fk("mission_id", "missions.id", "CASCADE", name="research_reports_mission_id_fkey"),
        sa.UniqueConstraint("mission_id", "version", name="uq_mission_version"),
    )
    _index("research_reports", "id")
    _index("research_reports", "is_current")
    _index("research_reports", "mission_id")
    op.create_index("idx_mission_current", "research_reports", ["mission_id", "is_current"])

    # ---- documents and children -----------------------------------------
    op.create_table(
        "documents",
        _id(),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(), nullable=False),
        sa.Column("original_filename", sa.String(), nullable=True),
        sa.Column("metadata_", JSONB, nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        sa.Column("processing_status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("upload_progress", sa.Integer(), server_default="0", nullable=True),
        sa.Column("processing_error", sa.Text(), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=True),
        sa.Column("file_path", sa.String(length=255), nullable=True),
        sa.Column("raw_file_path", sa.Text(), nullable=True),
        sa.Column("markdown_path", sa.Text(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), server_default="0", nullable=True),
        sa.Column("dense_collection_name", sa.String(length=100), server_default="documents_dense", nullable=True),
        sa.Column("sparse_collection_name", sa.String(length=100), server_default="documents_sparse", nullable=True),
        _fk("user_id", "users.id", "CASCADE"),
    )
    _index("documents", "id")
    _index("documents", "processing_status")
    _index("documents", "user_id")

    op.create_table(
        "document_group_association",
        sa.Column("document_id", UUID, nullable=False),
        sa.Column("document_group_id", UUID, nullable=False),
        sa.PrimaryKeyConstraint("document_id", "document_group_id"),
        _fk("document_id", "documents.id", "CASCADE"),
        _fk("document_group_id", "document_groups.id", "CASCADE"),
    )

    op.create_table(
        "document_processing_jobs",
        _id(),
        sa.Column("document_id", UUID, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_type", sa.String(), nullable=False, server_default="process_document"),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("completed_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("document_id", "documents.id", "CASCADE"),
        _fk("user_id", "users.id", "CASCADE"),
    )
    _index("document_processing_jobs", "document_id")
    _index("document_processing_jobs", "id")
    _index("document_processing_jobs", "status")
    _index("document_processing_jobs", "user_id")

    # document_chunks: dense_embedding is a pgvector column, which op.create_table
    # cannot express without the optional ``pgvector`` Python package, so use SQL.
    op.execute(
        """
        CREATE TABLE document_chunks (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            doc_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            chunk_id VARCHAR(255) NOT NULL,
            chunk_index INTEGER NOT NULL,
            chunk_text TEXT NOT NULL,
            dense_embedding vector(1024),
            sparse_embedding JSONB NOT NULL DEFAULT '{}',
            chunk_metadata JSONB NOT NULL DEFAULT '{}',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
            CONSTRAINT unique_doc_chunk UNIQUE (doc_id, chunk_index)
        )
        """
    )
    op.create_index("ix_document_chunks_chunk_id", "document_chunks", ["chunk_id"], unique=True)
    op.create_index("ix_document_chunks_doc_id", "document_chunks", ["doc_id"])
    op.create_index("idx_sparse_embedding_gin", "document_chunks", ["sparse_embedding"], postgresql_using="gin")
    op.create_index("idx_chunk_metadata_gin", "document_chunks", ["chunk_metadata"], postgresql_using="gin")
    op.execute(
        "CREATE INDEX idx_dense_embedding_hnsw ON document_chunks "
        "USING hnsw (dense_embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )

    # ---- writing ---------------------------------------------------------
    op.create_table(
        "writing_sessions",
        _id(),
        sa.Column("chat_id", UUID, nullable=False),
        sa.Column("document_group_id", UUID, nullable=True),
        sa.Column("use_web_search", sa.Boolean(), server_default=sa.true(), nullable=True),
        sa.Column("current_draft_id", UUID, nullable=True),
        sa.Column("settings", JSONB, nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("chat_id", "chats.id", "CASCADE"),
        _fk("document_group_id", "document_groups.id", "SET NULL"),
    )
    _index("writing_sessions", "chat_id")
    _index("writing_sessions", "document_group_id")
    _index("writing_sessions", "id")

    op.create_table(
        "drafts",
        _id(),
        sa.Column("writing_session_id", UUID, nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=True),
        sa.Column("is_current", sa.Boolean(), server_default=sa.true(), nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("writing_session_id", "writing_sessions.id", "CASCADE"),
    )
    _index("drafts", "id")
    _index("drafts", "writing_session_id")

    op.create_table(
        "draft_references",
        _id(),
        sa.Column("draft_id", UUID, nullable=False),
        sa.Column("document_id", UUID, nullable=True),
        sa.Column("web_url", sa.String(), nullable=True),
        sa.Column("citation_text", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=True),
        sa.Column("reference_type", sa.String(), nullable=False),
        sa.Column("created_at", TS, nullable=True),
        _fk("draft_id", "drafts.id", "CASCADE"),
        _fk("document_id", "documents.id", "SET NULL"),
    )
    _index("draft_references", "document_id")
    _index("draft_references", "draft_id")
    _index("draft_references", "id")

    op.create_table(
        "writing_session_stats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", UUID, nullable=False),
        sa.Column("total_cost", sa.Numeric(precision=10, scale=6), server_default="0.0", nullable=True),
        sa.Column("total_prompt_tokens", sa.Integer(), server_default="0", nullable=True),
        sa.Column("total_completion_tokens", sa.Integer(), server_default="0", nullable=True),
        sa.Column("total_native_tokens", sa.Integer(), server_default="0", nullable=True),
        sa.Column("total_web_searches", sa.Integer(), server_default="0", nullable=True),
        sa.Column("total_document_searches", sa.Integer(), server_default="0", nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("updated_at", TS, nullable=True),
        _fk("session_id", "writing_sessions.id", "CASCADE"),
    )
    _index("writing_session_stats", "id")
    _index("writing_session_stats", "session_id", unique=True)

    # ---- system_settings --------------------------------------------------
    op.create_table(
        "system_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", JSONB, nullable=True),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=True),
        sa.Column("updated_at", TS, nullable=True),
    )
    _index("system_settings", "id")
    _index("system_settings", "key", unique=True)
    op.execute(
        """
        INSERT INTO system_settings (key, value) VALUES
            ('app_version', '"1.0.0"'::jsonb),
            ('maintenance_mode', 'false'::jsonb),
            ('max_upload_size_mb', '100'::jsonb),
            ('allowed_file_types', '["pdf", "docx", "doc", "md", "markdown"]'::jsonb)
        ON CONFLICT (key) DO NOTHING
        """
    )

    # ---- updated_at triggers ---------------------------------------------
    op.execute(
        """
        CREATE OR REPLACE FUNCTION update_updated_at_column()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = CURRENT_TIMESTAMP;
            RETURN NEW;
        END;
        $$ language 'plpgsql'
        """
    )
    for table in TRIGGER_TABLES:
        op.execute(
            f"CREATE TRIGGER update_{table}_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION update_updated_at_column()"
        )


def downgrade() -> None:
    # The baseline is the start of history: downgrading it removes the whole
    # application schema (and all data). Extensions are left installed.
    for table in TRIGGER_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS update_{table}_updated_at ON {table}")
    op.execute("DROP FUNCTION IF EXISTS update_updated_at_column()")
    for table in [
        "draft_references",
        "drafts",
        "writing_session_stats",
        "writing_sessions",
        "document_chunks",
        "document_processing_jobs",
        "document_group_association",
        "documents",
        "research_reports",
        "mission_execution_logs",
        "messages",
    ]:
        op.drop_table(table)
    op.drop_constraint("document_groups_source_mission_id_fkey", "document_groups", type_="foreignkey")
    for table in ["missions", "chats", "document_groups", "system_settings", "users"]:
        op.drop_table(table)
