"""
Async database configuration using SQLAlchemy with asyncpg driver.
This provides non-blocking database operations for the application.
"""
import os
import asyncio
import logging
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import text
from sqlalchemy.pool import NullPool
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

# Get the base PostgreSQL URL from environment
DATABASE_URL = os.getenv(
    "DATABASE_URL", 
    "postgresql://maestro_user:maestro_password@postgres:5432/maestro_db"
)

# Convert to async PostgreSQL URL for asyncpg driver
# Replace postgresql:// with postgresql+asyncpg://
if DATABASE_URL.startswith("postgresql://"):
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://")
elif DATABASE_URL.startswith("postgres://"):
    # Handle Heroku-style URLs
    ASYNC_DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+asyncpg://")
else:
    # Fallback for other formats or SQLite (which won't work with async)
    logger.error(f"Unsupported database URL format for async: {DATABASE_URL}")
    ASYNC_DATABASE_URL = None

# Pool sizing for the pooled engine (main event loop). Keep the totals of the sync and
# async pools well below Postgres max_connections (100 by default).
ASYNC_DB_POOL_SIZE = int(os.getenv("ASYNC_DB_POOL_SIZE", "10"))
ASYNC_DB_MAX_OVERFLOW = int(os.getenv("ASYNC_DB_MAX_OVERFLOW", "10"))
DB_POOL_RECYCLE = int(os.getenv("DB_POOL_RECYCLE", "1800"))

# Why two engines: asyncpg connections are bound to the event loop that created them.
# The API runs on the main uvicorn loop, but every mission runs in a worker thread with
# its own short-lived event loop. A single pooled engine would hand a connection created
# on one loop to another loop ("attached to a different loop" errors), which is why this
# module used NullPool everywhere. Now the main loop (registered at startup via
# set_pooled_loop) gets a real connection pool, and any other loop keeps NullPool, so
# connections never cross loops and nothing is left pooled on a loop that has closed.
_pooled_loop = None

if ASYNC_DATABASE_URL:
    # Pooled engine, used only on the registered main event loop
    async_engine = create_async_engine(
        ASYNC_DATABASE_URL,
        pool_size=ASYNC_DB_POOL_SIZE,
        max_overflow=ASYNC_DB_MAX_OVERFLOW,
        pool_pre_ping=True,  # Verify connections before using
        pool_recycle=DB_POOL_RECYCLE,
        echo=False,  # Set to True for SQL query debugging
        future=True,  # Use SQLAlchemy 2.0 style
    )
    # Unpooled engine for every other event loop (mission threads, scripts)
    nullpool_async_engine = create_async_engine(
        ASYNC_DATABASE_URL,
        poolclass=NullPool,
        echo=False,
        future=True,
    )
    
    logger.info(f"Created async engine for PostgreSQL database")
else:
    async_engine = None
    nullpool_async_engine = None
    logger.error("Async database engine not created - invalid database URL")

def set_pooled_loop(loop=None):
    """Register the event loop allowed to use the pooled engine (call from the main loop at startup)."""
    global _pooled_loop
    if loop is None:
        loop = asyncio.get_running_loop()
    _pooled_loop = loop

def _engine_for_current_loop():
    """Pooled engine on the registered main loop, NullPool engine anywhere else."""
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None
    if _pooled_loop is not None and current_loop is _pooled_loop:
        return async_engine
    return nullpool_async_engine

# Create async session factory (the engine is chosen per session, see _engine_for_current_loop)
AsyncSessionLocal = async_sessionmaker(
    async_engine,
    class_=AsyncSession,
    expire_on_commit=False,  # Don't expire objects after commit
    autocommit=False,
    autoflush=False,
)

@asynccontextmanager
async def get_async_db():
    """
    Async context manager for database sessions.
    Usage:
        async with get_async_db() as session:
            result = await session.execute(query)
    """
    if not async_engine:
        raise RuntimeError("Async database engine not initialized")
    
    async with AsyncSessionLocal(bind=_engine_for_current_loop()) as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

async def get_async_db_session() -> AsyncSession:
    """
    Get an async database session.
    Caller is responsible for closing the session.
    """
    if not async_engine:
        raise RuntimeError("Async database engine not initialized")
    
    return AsyncSessionLocal(bind=_engine_for_current_loop())

async def test_async_connection():
    """Test async database connection"""
    if not async_engine:
        logger.error("Cannot test connection - async engine not initialized")
        return False
    
    try:
        async with _engine_for_current_loop().connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            result.fetchone()
        logger.info("Async database connection test successful")
        return True
    except Exception as e:
        logger.error(f"Async database connection test failed: {str(e)}")
        return False

async def init_async_db():
    """
    Initialize async database tables.
    Note: Table creation should typically use sync operations at startup.
    This is here for completeness.
    """
    if not async_engine:
        logger.error("Cannot initialize database - async engine not initialized")
        return
    
    try:
        # Import all models to ensure they're registered
        from . import models
        
        # For async, we'd typically use sync operations for DDL
        # or use Alembic for migrations
        logger.info("Async database initialization would typically use sync DDL or migrations")
    except Exception as e:
        logger.error(f"Failed to initialize async database: {str(e)}")
        raise