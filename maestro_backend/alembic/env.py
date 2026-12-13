"""Alembic environment for MAESTRO.

* The database URL comes from the DATABASE_URL environment variable, with the
  same default the application uses (see database/database.py).
* target_metadata is the SQLAlchemy ``Base.metadata`` from database/models.py.
* Importing the models pulls in database/database.py, which builds (but does not
  connect) an engine; no other heavy modules are imported.
"""
import logging
import os
import sys
import warnings
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.types import UserDefinedType

# Make ``import database`` work when alembic is invoked from any directory.
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)
logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)
# chats <-> document_groups <-> missions form an FK cycle; Alembic autogenerate
# warns about it when sorting tables. It is expected and handled in 0001.
warnings.filterwarnings("ignore", message="Cannot correctly sort tables")

DEFAULT_DATABASE_URL = "postgresql://maestro_user:maestro_password@postgres:5432/maestro_db"


def get_database_url() -> str:
    """Same resolution as database/database.py, normalised to a sync driver."""
    url = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    # Alembic runs synchronously. Pin the psycopg2 driver explicitly: SQLAlchemy
    # 2.1+ defaults a bare ``postgresql://`` URL to psycopg3, which is not what
    # requirements.txt installs.
    for prefix in ("postgresql+asyncpg://", "postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


from database import models  # noqa: E402,F401  (registers every table on Base)
from database.database import Base  # noqa: E402

target_metadata = Base.metadata


# --- pgvector support -------------------------------------------------------
# The ORM maps document_chunks.dense_embedding as Text, but the real column is
# vector(1024). We register a ``vector`` type so reflection/autogenerate can
# render it without requiring the optional ``pgvector`` Python package.
class Vector(UserDefinedType):
    cache_ok = True

    def __init__(self, dim=None):
        self.dim = dim

    def get_col_spec(self, **kw):
        return f"vector({self.dim})" if self.dim else "vector"


def _register_vector(connection):
    try:
        from pgvector.sqlalchemy import Vector as PgVector  # type: ignore
        connection.dialect.ischema_names["vector"] = PgVector
    except ImportError:
        connection.dialect.ischema_names["vector"] = Vector


# Columns whose real DB type intentionally differs from the ORM type.
TYPE_OVERRIDES = {("document_chunks", "dense_embedding")}


def compare_type(context_, inspected_column, metadata_column, inspected_type, metadata_type):
    table = metadata_column.table.name
    if (table, metadata_column.name) in TYPE_OVERRIDES:
        return False  # vector(1024) in DB vs Text in the ORM: known and intended
    return None  # fall back to Alembic's default comparison


def include_object(obj, name, type_, reflected, compare_to):
    """Ignore database objects that models.py does not manage.

    * Extra indexes / unique constraints that exist only in the database
      (legacy ``idx_*`` indexes, HNSW and GIN indexes on document_chunks,
      ``*_key`` unique constraints created by the old SQL schema) are left alone
      instead of being proposed for DROP.
    * The alembic_version table is never touched.
    """
    if type_ == "table" and name == "alembic_version":
        return False
    if type_ in ("index", "unique_constraint") and reflected and compare_to is None:
        return False
    return True


# (table, column) pairs that are NOT NULL in the database but nullable in models.py.
NOT_NULL_IN_DB_ONLY = {
    ("users", "username"),
    ("users", "email"),
    ("users", "hashed_password"),
}


def filter_known_differences(context_, revision, directives):
    """Drop add_fk/remove_fk pairs that differ only by ON DELETE.

    models.py declares ForeignKey(...) without ondelete=, but the real schema
    (legacy init-db/01, 06, 07, 08) has ON DELETE CASCADE / SET NULL rules that
    the application and existing installs rely on. When the model does not
    declare an ondelete at all we treat the database rule as authoritative
    instead of proposing to strip it. (If a model *does* declare ondelete, it is
    compared normally.)
    """
    from alembic.operations import ops

    def sig(c):
        return tuple((e.parent.name, e.target_fullname) for e in c.elements)

    script = directives[0]
    for table_ops in script.upgrade_ops.ops:
        if not isinstance(table_ops, ops.ModifyTableOps):
            continue
        # Known discrepancy: the schema (legacy SQL) has NOT NULL on these
        # columns, models.py leaves them nullable. Keep the stricter DB rule.
        table_ops.ops[:] = [
            o for o in table_ops.ops
            if not (
                isinstance(o, ops.AlterColumnOp)
                and (table_ops.table_name, o.column_name) in NOT_NULL_IN_DB_ONLY
                and o.modify_nullable is True
            )
        ]
        added, removed = {}, {}
        for op_ in table_ops.ops:
            if isinstance(op_, ops.CreateForeignKeyOp):
                c = op_.to_constraint()
                added[(table_ops.table_name, sig(c))] = (op_, c)
            elif isinstance(op_, ops.DropConstraintOp) and op_.constraint_type == "foreignkey":
                c = op_.to_constraint()
                removed[(table_ops.table_name, sig(c))] = (op_, c)
        for key, (add_op, add_c) in list(added.items()):
            if key in removed and add_c.ondelete is None and add_c.onupdate is None:
                table_ops.ops.remove(add_op)
                table_ops.ops.remove(removed[key][0])
    script.upgrade_ops.ops[:] = [
        o for o in script.upgrade_ops.ops
        if not (isinstance(o, ops.ModifyTableOps) and not o.ops)
    ]


def run_migrations_offline() -> None:
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=compare_type,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # No statement_timeout here (the app engine sets 30s): index builds on large
    # tables must be allowed to finish.
    connectable = create_engine(get_database_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        _register_vector(connection)
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=compare_type,
            include_object=include_object,
            process_revision_directives=filter_known_differences,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
