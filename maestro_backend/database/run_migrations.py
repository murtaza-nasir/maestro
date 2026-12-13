"""Run database migrations.

Kept as a thin entry point for backwards compatibility. Migrations are managed
by Alembic (see maestro_backend/alembic/ and docs/DATABASE_MIGRATIONS.md); the
logic lives in database/migrate.py.

    python -m database.run_migrations           # upgrade to head
    python -m database.run_migrations status    # show state, change nothing
"""
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.migrate import run_migrations as _run, status as _status  # noqa: E402

logger = logging.getLogger(__name__)


def run_migrations() -> bool:
    """Upgrade the database to the latest revision. Returns True on success."""
    try:
        _run()
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("Migration error: %s", e, exc_info=True)
        return False


def get_migration_status():
    _status()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    if len(sys.argv) > 1 and sys.argv[1] == "status":
        _status()
        return
    if len(sys.argv) > 1 and sys.argv[1] != "run":
        print("Usage: python -m database.run_migrations [status|run]")
        sys.exit(1)
    sys.exit(0 if run_migrations() else 1)


if __name__ == "__main__":
    main()
