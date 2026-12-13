#!/bin/bash

# Startup script for MAESTRO backend
# This script initializes the database and runs migrations before starting the FastAPI server

echo "🚀 Starting MAESTRO Backend..."

# Wait for PostgreSQL to be ready
echo "⏳ Waiting for PostgreSQL to be ready..."
for i in {1..30}; do
    python -c "
from database.database import test_connection
if test_connection():
    print('✅ PostgreSQL is ready!')
    exit(0)
" && break
    echo "Waiting for PostgreSQL... ($i/30)"
    sleep 2
done

# Initialize PostgreSQL database if needed (also runs the Alembic migrations).
# Do not start the server on a half-initialised schema: exit so the container
# restarts / reports unhealthy and dependants (doc-processor, nginx) keep waiting.
if [[ "$DATABASE_URL" == postgresql* ]]; then
    echo "🐘 Initializing PostgreSQL database..."
    if python -m database.init_postgres; then
        echo "✅ PostgreSQL initialization completed!"
    else
        echo "❌ PostgreSQL initialization failed - not starting the server"
        exit 1
    fi
fi

# Start the FastAPI server
echo "🌐 Starting FastAPI server..."
# Convert LOG_LEVEL to lowercase for uvicorn and fall back to "error" for values
# uvicorn does not accept (e.g. a typo, or WARN instead of WARNING).
UVICORN_LOG_LEVEL=$(echo "${LOG_LEVEL:-error}" | tr '[:upper:]' '[:lower:]')
case "$UVICORN_LOG_LEVEL" in
    critical|error|warning|info|debug|trace) ;;
    *)
        echo "⚠️  Unknown LOG_LEVEL '${LOG_LEVEL}' - using 'error'"
        UVICORN_LOG_LEVEL=error
        ;;
esac

# Auto-reload is for development only: it watches the filesystem and restarts
# the server (killing running missions) when a file changes. Opt in with
# UVICORN_RELOAD=true; only the source directories are watched, never data/.
RELOAD_ARGS=()
if [ "${UVICORN_RELOAD:-false}" = "true" ]; then
    echo "🔁 UVICORN_RELOAD=true - auto-reload enabled (development only)"
    RELOAD_ARGS=(--reload --reload-dir /app/api --reload-dir /app/services
        --reload-dir /app/ai_researcher --reload-dir /app/database
        --reload-dir /app/auth --reload-dir /app/config --reload-dir /app/utils
        --reload-exclude 'ai_researcher/data/*' --reload-exclude 'data/*')
fi

exec uvicorn main:app --host 0.0.0.0 --port 8000 "${RELOAD_ARGS[@]}" --log-level "$UVICORN_LOG_LEVEL" --timeout-keep-alive 1800 --timeout-graceful-shutdown 1800
