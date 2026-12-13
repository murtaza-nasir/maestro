"""Run MAESTRO database migrations (Alembic) safely at startup.

    python -m database.migrate            # upgrade to head (what init_postgres does)
    python -m database.migrate --status   # print state, change nothing

Decision tree (executed while holding a Postgres advisory lock, so several
containers starting at once serialise instead of racing):

  alembic_version table with a row -> already managed      -> upgrade head
  no version, but MAESTRO tables   -> pre-Alembic install  -> catch-up SQL,
                                                              stamp baseline,
                                                              upgrade head
  empty database                   -> fresh install        -> upgrade head
"""
import logging
import os
import sys

from sqlalchemy import create_engine, inspect, pool, text

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALEMBIC_INI = os.path.join(BACKEND_DIR, "alembic.ini")

BASELINE_REVISION = "0001"
# Arbitrary constant identifying "MAESTRO schema migration" for pg_advisory_lock.
ADVISORY_LOCK_KEY = 7_262_024_001
# A table that every pre-Alembic MAESTRO install has.
LEGACY_MARKER_TABLE = "users"

logger = logging.getLogger(__name__)


def get_database_url() -> str:
    """Same variable/default as database/database.py, forced to the psycopg2 driver."""
    url = os.getenv("DATABASE_URL", "postgresql://maestro_user:maestro_password@postgres:5432/maestro_db")
    for prefix in ("postgresql+asyncpg://", "postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


def _alembic_config():
    from alembic.config import Config

    cfg = Config(ALEMBIC_INI)
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "alembic"))
    # Keep the caller's logging configuration (env.py would otherwise replace it).
    cfg.attributes["configure_logger"] = False
    return cfg


def detect_state(engine) -> str:
    """Return 'versioned', 'legacy' or 'empty'."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    if "alembic_version" in tables:
        with engine.connect() as conn:
            if conn.execute(text("SELECT count(*) FROM alembic_version")).scalar():
                return "versioned"
    if LEGACY_MARKER_TABLE in tables:
        return "legacy"
    return "empty"


def run_migrations() -> str:
    """Bring the database to Alembic head. Returns the state found on entry."""
    from alembic import command
    from database.legacy_catchup import catch_up

    cfg = _alembic_config()
    engine = create_engine(get_database_url(), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    try:
        # Session-level advisory lock on a dedicated connection; released when the
        # connection closes (even if this process dies), so it can never leak.
        with engine.connect() as lock_conn:
            logger.info("Waiting for migration lock...")
            lock_conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": ADVISORY_LOCK_KEY})
            try:
                # State is read *after* taking the lock: if another container
                # migrated while we waited, we see 'versioned' and just upgrade.
                state = detect_state(engine)
                logger.info("Database state: %s", state)
                if state == "legacy":
                    logger.info("Pre-Alembic database detected: running catch-up, then stamping baseline %s",
                                BASELINE_REVISION)
                    with create_engine(get_database_url(), poolclass=pool.NullPool).begin() as conn:
                        catch_up(conn)  # one transaction: all or nothing
                    command.stamp(cfg, BASELINE_REVISION)
                command.upgrade(cfg, "head")
                return state
            finally:
                lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": ADVISORY_LOCK_KEY})
    finally:
        engine.dispose()


def status() -> None:
    from alembic.script import ScriptDirectory

    engine = create_engine(get_database_url(), poolclass=pool.NullPool)
    try:
        state = detect_state(engine)
        head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
        current = None
        if state == "versioned":
            with engine.connect() as conn:
                current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        print(f"state={state} current={current} head={head}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)
    sys.path.insert(0, BACKEND_DIR)
    if "--status" in sys.argv:
        status()
    else:
        run_migrations()
