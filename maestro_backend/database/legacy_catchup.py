"""Bring a pre-Alembic MAESTRO database up to the Alembic baseline (revision 0001).

Why this exists
---------------
Before Alembic, a database was created by the postgres container running
``init-db/01-schema.sql`` (+ 00/04) and later patched by ``Base.metadata.create_all``
(which never alters existing tables) and a few ad-hoc SQL files. Depending on
when an install was created it can be missing columns, indexes, tables, ON DELETE
rules and triggers that the application now expects.

``catch_up(connection)`` makes such a database structurally identical to what
``alembic/versions/0001_baseline.py`` creates on an empty database. It is:

* idempotent: every statement is IF NOT EXISTS / guarded, so running it on an
  up-to-date or already-caught-up database changes nothing;
* non-destructive: it never drops a table or column and never deletes rows. The
  only drops are of a foreign-key constraint that is immediately re-created with
  the right ON DELETE rule;
* strict for tables/columns (a failure aborts the upgrade) and best-effort for
  constraints/unique indexes that could fail on pre-existing bad data (those
  log a warning and are skipped rather than blocking startup).

This module is FROZEN at baseline 0001: do not edit it for later schema changes,
add a new Alembic revision instead.
"""
import logging
import os

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Frozen description of the 0001 schema.
# (column, SQL spec).  Specs deliberately mirror alembic/versions/0001_baseline.py.
# ---------------------------------------------------------------------------
UUID_PK = "UUID PRIMARY KEY DEFAULT uuid_generate_v4()"
TS = "TIMESTAMP WITH TIME ZONE"

TABLES = {
    "users": [
        ("id", "SERIAL PRIMARY KEY"),
        ("username", "VARCHAR NOT NULL"),
        ("email", "VARCHAR NOT NULL"),
        ("hashed_password", "VARCHAR NOT NULL"),
        ("full_name", "VARCHAR"),
        ("location", "VARCHAR"),
        ("job_title", "VARCHAR"),
        ("theme", "VARCHAR"),
        ("color_scheme", "VARCHAR"),
        ("created_at", f"{TS} NOT NULL"),
        ("updated_at", f"{TS} NOT NULL"),
        ("settings", "JSONB"),
        ("is_admin", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("is_active", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("role", "VARCHAR NOT NULL DEFAULT 'user'"),
        ("user_type", "VARCHAR NOT NULL DEFAULT 'individual'"),
    ],
    "document_groups": [
        ("id", UUID_PK),
        ("user_id", "INTEGER NOT NULL"),
        ("name", "VARCHAR NOT NULL"),
        ("description", "TEXT"),
        ("source_mission_id", "UUID"),
        ("auto_generated", "BOOLEAN DEFAULT FALSE"),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "chats": [
        ("id", UUID_PK),
        ("user_id", "INTEGER NOT NULL"),
        ("document_group_id", "UUID"),
        ("title", "VARCHAR NOT NULL"),
        ("chat_type", "VARCHAR NOT NULL DEFAULT 'research'"),
        ("settings", "JSONB"),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "missions": [
        ("id", UUID_PK),
        ("chat_id", "UUID NOT NULL"),
        ("user_request", "TEXT NOT NULL"),
        ("status", "VARCHAR NOT NULL DEFAULT 'pending'"),
        ("mission_context", "JSONB"),
        ("error_info", "TEXT"),
        ("generated_document_group_id", "UUID"),
        ("current_report_version", "INTEGER DEFAULT 1"),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "messages": [
        ("id", UUID_PK),
        ("chat_id", "UUID NOT NULL"),
        ("content", "TEXT NOT NULL"),
        ("role", "VARCHAR NOT NULL"),
        ("sources", "JSONB"),
        ("created_at", TS),
    ],
    "mission_execution_logs": [
        ("id", UUID_PK),
        ("mission_id", "UUID NOT NULL"),
        ("timestamp", f"{TS} NOT NULL"),
        ("agent_name", "VARCHAR NOT NULL"),
        ("action", "TEXT NOT NULL"),
        ("input_summary", "TEXT"),
        ("output_summary", "TEXT"),
        ("status", "VARCHAR NOT NULL DEFAULT 'success'"),
        ("error_message", "TEXT"),
        ("full_input", "JSONB"),
        ("full_output", "JSONB"),
        ("model_details", "JSONB"),
        ("tool_calls", "JSONB"),
        ("file_interactions", "JSONB"),
        ("cost", "NUMERIC(10, 6)"),
        ("prompt_tokens", "INTEGER"),
        ("completion_tokens", "INTEGER"),
        ("native_tokens", "INTEGER"),
        ("created_at", f"{TS} NOT NULL"),
    ],
    "research_reports": [
        ("id", UUID_PK),
        ("mission_id", "UUID NOT NULL"),
        ("version", "INTEGER NOT NULL DEFAULT 1"),
        ("title", "VARCHAR"),
        ("content", "TEXT NOT NULL"),
        ("is_current", "BOOLEAN DEFAULT TRUE"),
        ("revision_notes", "TEXT"),
        ("created_at", f"{TS} DEFAULT now()"),
        ("updated_at", f"{TS} DEFAULT now()"),
    ],
    "documents": [
        ("id", UUID_PK),
        ("user_id", "INTEGER NOT NULL"),
        ("filename", "VARCHAR NOT NULL"),
        ("original_filename", "VARCHAR"),
        ("metadata_", "JSONB"),
        ("created_at", TS),
        ("updated_at", TS),
        ("processing_status", "VARCHAR NOT NULL DEFAULT 'pending'"),
        ("upload_progress", "INTEGER DEFAULT 0"),
        ("processing_error", "TEXT"),
        ("file_size", "BIGINT"),
        ("file_path", "VARCHAR(255)"),
        ("raw_file_path", "TEXT"),
        ("markdown_path", "TEXT"),
        ("chunk_count", "INTEGER DEFAULT 0"),
        ("dense_collection_name", "VARCHAR(100) DEFAULT 'documents_dense'"),
        ("sparse_collection_name", "VARCHAR(100) DEFAULT 'documents_sparse'"),
    ],
    "document_group_association": [
        ("document_id", "UUID NOT NULL"),
        ("document_group_id", "UUID NOT NULL"),
    ],
    "document_processing_jobs": [
        ("id", UUID_PK),
        ("document_id", "UUID NOT NULL"),
        ("user_id", "INTEGER NOT NULL"),
        ("job_type", "VARCHAR NOT NULL DEFAULT 'process_document'"),
        ("status", "VARCHAR NOT NULL DEFAULT 'pending'"),
        ("progress", "INTEGER DEFAULT 0"),
        ("error_message", "TEXT"),
        ("started_at", TS),
        ("completed_at", TS),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "document_chunks": [
        ("id", UUID_PK),
        ("doc_id", "UUID NOT NULL"),
        ("chunk_id", "VARCHAR(255) NOT NULL"),
        ("chunk_index", "INTEGER NOT NULL"),
        ("chunk_text", "TEXT NOT NULL DEFAULT ''"),
        ("dense_embedding", "vector(1024)"),
        ("sparse_embedding", "JSONB NOT NULL DEFAULT '{}'"),
        ("chunk_metadata", "JSONB NOT NULL DEFAULT '{}'"),
        ("created_at", f"{TS} DEFAULT now()"),
    ],
    "writing_sessions": [
        ("id", UUID_PK),
        ("chat_id", "UUID NOT NULL"),
        ("document_group_id", "UUID"),
        ("use_web_search", "BOOLEAN DEFAULT TRUE"),
        ("current_draft_id", "UUID"),
        ("settings", "JSONB"),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "drafts": [
        ("id", UUID_PK),
        ("writing_session_id", "UUID NOT NULL"),
        ("title", "VARCHAR NOT NULL"),
        ("content", "TEXT NOT NULL"),
        ("version", "INTEGER DEFAULT 1"),
        ("is_current", "BOOLEAN DEFAULT TRUE"),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "draft_references": [
        ("id", UUID_PK),
        ("draft_id", "UUID NOT NULL"),
        ("document_id", "UUID"),
        ("web_url", "VARCHAR"),
        ("citation_text", "TEXT NOT NULL"),
        ("context", "TEXT"),
        ("reference_type", "VARCHAR NOT NULL"),
        ("created_at", TS),
    ],
    "writing_session_stats": [
        ("id", "SERIAL PRIMARY KEY"),
        ("session_id", "UUID NOT NULL"),
        ("total_cost", "NUMERIC(10, 6) DEFAULT 0.0"),
        ("total_prompt_tokens", "INTEGER DEFAULT 0"),
        ("total_completion_tokens", "INTEGER DEFAULT 0"),
        ("total_native_tokens", "INTEGER DEFAULT 0"),
        ("total_web_searches", "INTEGER DEFAULT 0"),
        ("total_document_searches", "INTEGER DEFAULT 0"),
        ("created_at", TS),
        ("updated_at", TS),
    ],
    "system_settings": [
        ("id", "SERIAL PRIMARY KEY"),
        ("key", "VARCHAR NOT NULL"),
        ("value", "JSONB"),
        ("created_at", f"{TS} DEFAULT now()"),
        ("updated_at", TS),
    ],
}

# Creation order for tables that may be missing entirely (parents first).
TABLE_ORDER = list(TABLES)

# (table, column, referenced table, ON DELETE rule)
FOREIGN_KEYS = [
    ("document_groups", "user_id", "users", "CASCADE"),
    ("document_groups", "source_mission_id", "missions", "SET NULL"),
    ("chats", "user_id", "users", "CASCADE"),
    ("chats", "document_group_id", "document_groups", "SET NULL"),
    ("missions", "chat_id", "chats", "CASCADE"),
    ("missions", "generated_document_group_id", "document_groups", "SET NULL"),
    ("messages", "chat_id", "chats", "CASCADE"),
    ("mission_execution_logs", "mission_id", "missions", "CASCADE"),
    ("research_reports", "mission_id", "missions", "CASCADE"),
    ("documents", "user_id", "users", "CASCADE"),
    ("document_group_association", "document_id", "documents", "CASCADE"),
    ("document_group_association", "document_group_id", "document_groups", "CASCADE"),
    ("document_processing_jobs", "document_id", "documents", "CASCADE"),
    ("document_processing_jobs", "user_id", "users", "CASCADE"),
    ("document_chunks", "doc_id", "documents", "CASCADE"),
    ("writing_sessions", "chat_id", "chats", "CASCADE"),
    ("writing_sessions", "document_group_id", "document_groups", "SET NULL"),
    ("drafts", "writing_session_id", "writing_sessions", "CASCADE"),
    ("draft_references", "draft_id", "drafts", "CASCADE"),
    ("draft_references", "document_id", "documents", "SET NULL"),
    ("writing_session_stats", "session_id", "writing_sessions", "CASCADE"),
]
_DELETE_CODES = {"CASCADE": "c", "SET NULL": "n"}

# (index name, table, columns, unique, using)
INDEXES = [
    ("ix_users_email", "users", "email", True, None),
    ("ix_users_id", "users", "id", False, None),
    ("ix_users_username", "users", "username", True, None),
    ("ix_document_groups_id", "document_groups", "id", False, None),
    ("ix_document_groups_source_mission_id", "document_groups", "source_mission_id", False, None),
    ("ix_document_groups_user_id", "document_groups", "user_id", False, None),
    ("ix_chats_chat_type", "chats", "chat_type", False, None),
    ("ix_chats_document_group_id", "chats", "document_group_id", False, None),
    ("ix_chats_id", "chats", "id", False, None),
    ("ix_chats_user_id", "chats", "user_id", False, None),
    ("idx_chats_settings", "chats", "settings", False, "gin"),
    ("ix_missions_chat_id", "missions", "chat_id", False, None),
    ("ix_missions_generated_document_group_id", "missions", "generated_document_group_id", False, None),
    ("ix_missions_id", "missions", "id", False, None),
    ("ix_missions_status", "missions", "status", False, None),
    ("ix_messages_chat_id", "messages", "chat_id", False, None),
    ("ix_messages_id", "messages", "id", False, None),
    ("ix_mission_execution_logs_agent_name", "mission_execution_logs", "agent_name", False, None),
    ("ix_mission_execution_logs_id", "mission_execution_logs", "id", False, None),
    ("ix_mission_execution_logs_mission_id", "mission_execution_logs", "mission_id", False, None),
    ("ix_mission_execution_logs_status", "mission_execution_logs", "status", False, None),
    ("ix_research_reports_id", "research_reports", "id", False, None),
    ("ix_research_reports_is_current", "research_reports", "is_current", False, None),
    ("ix_research_reports_mission_id", "research_reports", "mission_id", False, None),
    ("idx_mission_current", "research_reports", "mission_id, is_current", False, None),
    ("ix_documents_id", "documents", "id", False, None),
    ("ix_documents_processing_status", "documents", "processing_status", False, None),
    ("ix_documents_user_id", "documents", "user_id", False, None),
    ("ix_document_processing_jobs_document_id", "document_processing_jobs", "document_id", False, None),
    ("ix_document_processing_jobs_id", "document_processing_jobs", "id", False, None),
    ("ix_document_processing_jobs_status", "document_processing_jobs", "status", False, None),
    ("ix_document_processing_jobs_user_id", "document_processing_jobs", "user_id", False, None),
    ("ix_document_chunks_chunk_id", "document_chunks", "chunk_id", True, None),
    ("ix_document_chunks_doc_id", "document_chunks", "doc_id", False, None),
    ("idx_sparse_embedding_gin", "document_chunks", "sparse_embedding", False, "gin"),
    ("idx_chunk_metadata_gin", "document_chunks", "chunk_metadata", False, "gin"),
    ("ix_writing_sessions_chat_id", "writing_sessions", "chat_id", False, None),
    ("ix_writing_sessions_document_group_id", "writing_sessions", "document_group_id", False, None),
    ("ix_writing_sessions_id", "writing_sessions", "id", False, None),
    ("ix_drafts_id", "drafts", "id", False, None),
    ("ix_drafts_writing_session_id", "drafts", "writing_session_id", False, None),
    ("ix_draft_references_document_id", "draft_references", "document_id", False, None),
    ("ix_draft_references_draft_id", "draft_references", "draft_id", False, None),
    ("ix_draft_references_id", "draft_references", "id", False, None),
    ("ix_writing_session_stats_id", "writing_session_stats", "id", False, None),
    ("ix_writing_session_stats_session_id", "writing_session_stats", "session_id", True, None),
    ("ix_system_settings_id", "system_settings", "id", False, None),
    ("ix_system_settings_key", "system_settings", "key", True, None),
]

# (table, unique constraint name, columns) -- guarded: skipped if an equivalent
# unique constraint/index already exists or the data has duplicates.
UNIQUES = [
    ("research_reports", "uq_mission_version", ("mission_id", "version")),
    ("document_chunks", "unique_doc_chunk", ("doc_id", "chunk_index")),
]

TRIGGER_TABLES = [
    "users", "documents", "document_groups", "chats", "missions",
    "document_processing_jobs", "writing_sessions", "drafts",
    "writing_session_stats", "system_settings", "research_reports",
]

# Columns the old SQL created as VARCHAR(n) but models.py maps as unbounded
# String. Widening is metadata-only in PostgreSQL and removes latent
# "value too long" errors (e.g. draft_references.web_url was VARCHAR(255)).
WIDEN_TO_VARCHAR = [
    ("users", c) for c in
    ("username", "email", "hashed_password", "full_name", "location", "job_title",
     "theme", "color_scheme", "role", "user_type")
] + [
    ("document_groups", "name"),
    ("documents", "filename"), ("documents", "original_filename"), ("documents", "processing_status"),
    ("chats", "title"), ("chats", "chat_type"),
    ("messages", "role"),
    ("missions", "status"),
    ("mission_execution_logs", "agent_name"), ("mission_execution_logs", "status"),
    ("document_processing_jobs", "job_type"), ("document_processing_jobs", "status"),
    ("drafts", "title"),
    ("draft_references", "web_url"), ("draft_references", "reference_type"),
    ("system_settings", "key"),
    ("research_reports", "title"),
]


# ---------------------------------------------------------------------------
def _exec(conn, sql, **params):
    from sqlalchemy import text
    return conn.execute(text(sql), params)


def _table_exists(conn, table):
    return _exec(conn, "SELECT to_regclass(:t) IS NOT NULL", t=f"public.{table}").scalar()


def _existing_columns(conn, table):
    rows = _exec(
        conn,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = :t",
        t=table,
    )
    return {r[0] for r in rows}


def _best_effort(conn, label, sql):
    """Run one statement inside a savepoint; log and continue on failure."""
    sp = conn.begin_nested()
    try:
        _exec(conn, sql)
        sp.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        sp.rollback()
        logger.warning("catch-up: skipped %s (%s)", label, str(exc).splitlines()[0])
        return False


def _ensure_tables_and_columns(conn):
    for table in TABLE_ORDER:
        cols = TABLES[table]
        if not _table_exists(conn, table):
            body = ", ".join(f"{name} {spec}" for name, spec in cols)
            if table == "document_group_association":
                body += ", PRIMARY KEY (document_id, document_group_id)"
            _exec(conn, f"CREATE TABLE {table} ({body})")
            logger.info("catch-up: created missing table %s", table)
            continue
        have = _existing_columns(conn, table)
        for name, spec in cols:
            if name in have:
                continue
            # A NOT NULL column with no default cannot be added to a table with
            # rows; add it nullable (it can only be a base column of an ancient table).
            if "NOT NULL" in spec and "DEFAULT" not in spec:
                spec = spec.replace(" NOT NULL", "")
            _exec(conn, f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {spec}")
            logger.info("catch-up: added column %s.%s", table, name)


def _widen_varchars(conn):
    for table, column in WIDEN_TO_VARCHAR:
        n = _exec(
            conn,
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:t AND column_name=:c",
            t=table, c=column,
        ).scalar()
        if n is not None:
            _exec(conn, f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR")
            logger.info("catch-up: widened %s.%s from VARCHAR(%s)", table, column, n)


def _fix_dense_embedding(conn):
    """create_all() made this a TEXT column on installs where it ran before 04-pgvector."""
    row = _exec(
        conn,
        "SELECT udt_name FROM information_schema.columns WHERE table_schema='public' "
        "AND table_name='document_chunks' AND column_name='dense_embedding'",
    ).scalar()
    if row in ("text", "varchar"):
        # Best effort: rows that are not valid 1024-d vectors cannot be converted;
        # leave the column as it is rather than blocking startup.
        if _best_effort(conn, "document_chunks.dense_embedding -> vector(1024)",
                        "ALTER TABLE document_chunks ALTER COLUMN dense_embedding "
                        "TYPE vector(1024) USING dense_embedding::vector(1024)"):
            logger.info("catch-up: converted document_chunks.dense_embedding to vector(1024)")


def _ensure_foreign_keys(conn):
    for table, column, ref, rule in FOREIGN_KEYS:
        rows = _exec(
            conn,
            """
            SELECT c.conname, c.confdeltype FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
            WHERE c.contype = 'f' AND c.conrelid = to_regclass(:t) AND a.attname = :col
              AND array_length(c.conkey, 1) = 1
            """,
            t=f"public.{table}", col=column,
        ).fetchall()
        if any(r[1] == _DELETE_CODES[rule] for r in rows):
            continue
        sp = conn.begin_nested()
        try:
            for name, _ in rows:
                _exec(conn, f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
            _exec(
                conn,
                f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_fkey "
                f"FOREIGN KEY ({column}) REFERENCES {ref}(id) ON DELETE {rule}",
            )
            sp.commit()
            logger.info("catch-up: %s.%s -> %s ON DELETE %s", table, column, ref, rule)
        except Exception as exc:  # noqa: BLE001  (e.g. orphan rows)
            sp.rollback()
            logger.warning("catch-up: skipped FK %s.%s (%s)", table, column, str(exc).splitlines()[0])


def _ensure_uniques(conn):
    for table, name, cols in UNIQUES:
        have = _exec(
            conn,
            """
            SELECT 1 FROM pg_index i
            WHERE i.indrelid = to_regclass(:t) AND i.indisunique
              AND (SELECT array_agg(a.attname::text ORDER BY a.attname::text)
                   FROM pg_attribute a WHERE a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey))
                  = :cols
            """,
            t=f"public.{table}", cols=sorted(cols),
        ).first()
        if not have:
            _best_effort(conn, f"unique {name}",
                         f"ALTER TABLE {table} ADD CONSTRAINT {name} UNIQUE ({', '.join(cols)})")


def _ensure_indexes(conn):
    for name, table, cols, unique, using in INDEXES:
        u = "UNIQUE " if unique else ""
        us = f" USING {using}" if using else ""
        sql = f"CREATE {u}INDEX IF NOT EXISTS {name} ON {table}{us} ({cols})"
        if unique:
            _best_effort(conn, f"index {name}", sql)
        else:
            _exec(conn, sql)
    # HNSW index for dense embeddings (pgvector >= 0.5). Optional: search still
    # works (sequentially) without it, so never block startup on it.
    _best_effort(
        conn, "idx_dense_embedding_hnsw",
        "CREATE INDEX IF NOT EXISTS idx_dense_embedding_hnsw ON document_chunks "
        "USING hnsw (dense_embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)",
    )


def _ensure_triggers(conn):
    _exec(conn, """
        CREATE OR REPLACE FUNCTION update_updated_at_column()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = CURRENT_TIMESTAMP;
            RETURN NEW;
        END;
        $$ language 'plpgsql'
    """)
    for table in TRIGGER_TABLES:
        trg = f"update_{table}_updated_at"
        exists = _exec(
            conn,
            "SELECT 1 FROM pg_trigger WHERE tgname = :n AND tgrelid = to_regclass(:t) AND NOT tgisinternal",
            n=trg, t=f"public.{table}",
        ).first()
        if not exists:
            _exec(conn, f"CREATE TRIGGER {trg} BEFORE UPDATE ON {table} "
                        "FOR EACH ROW EXECUTE FUNCTION update_updated_at_column()")


def _drop_cosmetic_comments(conn):
    """04-pgvector.sql added comments the models do not carry; clear them so
    autogenerate sees no difference. Comments carry no data."""
    _exec(conn, "COMMENT ON TABLE document_chunks IS NULL")
    _exec(conn, "COMMENT ON COLUMN document_chunks.dense_embedding IS NULL")
    _exec(conn, "COMMENT ON COLUMN document_chunks.sparse_embedding IS NULL")


def _seed_system_settings(conn):
    _exec(conn, """
        INSERT INTO system_settings (key, value) VALUES
            ('app_version', '"1.0.0"'::jsonb),
            ('maintenance_mode', 'false'::jsonb),
            ('max_upload_size_mb', '100'::jsonb),
            ('allowed_file_types', '["pdf", "docx", "doc", "md", "markdown"]'::jsonb)
        ON CONFLICT (key) DO NOTHING
    """)


def _clean_depends_on_steps(conn):
    """Legacy data migration 05 (idempotent; no-op when nothing needs cleaning)."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "alembic", "legacy_sql", "05-clean-depends-on-steps.sql")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        sql = fh.read()
    sp = conn.begin_nested()
    try:
        cur = conn.connection.cursor()  # raw DBAPI cursor: the SQL contains '%' and '$$'
        cur.execute(sql)
        sp.commit()
    except Exception as exc:  # noqa: BLE001
        sp.rollback()
        logger.warning("catch-up: depends_on_steps cleanup skipped (%s)", str(exc).splitlines()[0])


def catch_up(conn):
    """Idempotently bring a pre-Alembic database to the 0001 baseline shape.

    ``conn`` is a SQLAlchemy Connection with an open transaction owned by the caller.
    """
    _exec(conn, 'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
    _exec(conn, "CREATE EXTENSION IF NOT EXISTS vector")
    _ensure_tables_and_columns(conn)
    _fix_dense_embedding(conn)
    _widen_varchars(conn)
    _ensure_foreign_keys(conn)
    _ensure_uniques(conn)
    _ensure_indexes(conn)
    _ensure_triggers(conn)
    _drop_cosmetic_comments(conn)
    _seed_system_settings(conn)
    _clean_depends_on_steps(conn)
