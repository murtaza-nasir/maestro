#!/usr/bin/env python3
"""
PostgreSQL Database Initialization Script

Brings the database schema to the latest Alembic revision (creating it on a
fresh database, or adopting a pre-Alembic install), then makes sure a default
admin user exists. Run at container start by start.sh:

    python -m database.init_postgres

Schema changes live in alembic/versions/; see docs/DATABASE_MIGRATIONS.md.
"""

import os
import sys
import time
import logging
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.database import DATABASE_URL, engine, init_db, test_connection
from database import models  # Import all models

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def wait_for_database(max_retries=30, retry_interval=2):
    """Wait for database to be available"""
    for attempt in range(max_retries):
        try:
            if test_connection():
                logger.info("Database is ready!")
                return True
        except Exception as e:
            logger.warning(f"Database not ready yet (attempt {attempt + 1}/{max_retries}): {str(e)}")
            time.sleep(retry_interval)
    
    logger.error("Database did not become available in time")
    return False

def create_default_admin():
    """Create a default admin user if none exists"""
    from sqlalchemy.orm import Session
    from passlib.context import CryptContext
    from datetime import datetime, timezone
    
    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
    
    try:
        with Session(engine) as session:
            # Check if any admin exists
            admin_exists = session.query(models.User).filter_by(is_admin=True).first()
            if not admin_exists:
                # Get admin credentials from environment or use defaults
                admin_username = os.environ.get('ADMIN_USERNAME', 'admin')
                admin_password = os.environ.get('ADMIN_PASSWORD')
                generated_password = False
                if not admin_password:
                    # Never fall back to a well-known password: generate one and show it once.
                    import secrets
                    admin_password = secrets.token_urlsafe(16)
                    generated_password = True
                
                # Create default admin
                admin = models.User(
                    username=admin_username,
                    email="admin@maestro.local",  # Added email field
                    hashed_password=pwd_context.hash(admin_password),
                    full_name="System Administrator",
                    is_admin=True,
                    is_active=True,
                    role="admin",
                    user_type="admin",
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc)
                )
                session.add(admin)
                session.commit()
                logger.info(f"Default admin user created (username: {admin_username})")
                if generated_password:
                    logger.warning(
                        "ADMIN_PASSWORD is not set; generated a random admin password: %s "
                        "(shown once - log in and change it, or set ADMIN_PASSWORD in .env)",
                        admin_password,
                    )
                elif admin_password == 'admin123':
                    logger.warning("⚠️  IMPORTANT: Using default password - change immediately!")
                else:
                    logger.info("Admin user created with custom password from environment")
            else:
                logger.info("Admin user already exists")
    except Exception as e:
        logger.error(f"Failed to create default admin: {str(e)}")

def verify_database_setup():
    """Verify that the database is properly set up"""
    try:
        with engine.connect() as conn:
            # Check UUID extension
            result = conn.execute(text(
                "SELECT * FROM pg_extension WHERE extname = 'uuid-ossp'"
            ))
            if not result.fetchone():
                logger.error("UUID extension not found!")
                return False
            
            # Check pgvector extension
            result = conn.execute(text(
                "SELECT * FROM pg_extension WHERE extname = 'vector'"
            ))
            if not result.fetchone():
                logger.error("PGVector extension not found!")
                return False
            
            # Check critical tables
            critical_tables = [
                'users', 'documents', 'document_groups', 
                'chats', 'messages', 'writing_sessions'
            ]
            
            for table in critical_tables:
                result = conn.execute(text(
                    f"SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = '{table}')"
                ))
                if not result.scalar():
                    logger.error(f"Table '{table}' not found!")
                    return False
            
            logger.info("Database setup verified successfully")
            return True
            
    except Exception as e:
        logger.error(f"Database verification failed: {str(e)}")
        return False

def main():
    """Main initialization function"""
    logger.info("Starting PostgreSQL database initialization...")
    
    # Skip if using SQLite
    if DATABASE_URL.startswith("sqlite"):
        logger.info("Using SQLite database, skipping PostgreSQL initialization")
        init_db()
        return
    
    # Wait for database to be available
    if not wait_for_database():
        sys.exit(1)
    
    # Create / upgrade the schema (advisory-locked, so it is safe when several
    # containers start at once). A failure must stop startup, not be ignored.
    try:
        from database.migrate import run_migrations
        initial_state = run_migrations()
        logger.info(f"Database migrations complete (started from: {initial_state})")
    except Exception as e:
        logger.error(f"❌ Database migration failed: {e}", exc_info=True)
        sys.exit(1)

    # Create default admin
    create_default_admin()
    
    # Verify setup
    if verify_database_setup():
        logger.info("✅ PostgreSQL database initialization completed successfully!")
    else:
        logger.error("❌ Database setup verification failed")
        sys.exit(1)

if __name__ == "__main__":
    main()