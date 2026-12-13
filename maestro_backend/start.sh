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

# Initialize PostgreSQL database if needed
if [[ "$DATABASE_URL" == postgresql* ]]; then
    echo "🐘 Initializing PostgreSQL database..."
    python -m database.init_postgres
    
    if [ $? -eq 0 ]; then
        echo "✅ PostgreSQL initialization completed!"
    else
        echo "⚠️  PostgreSQL initialization had issues (may be already initialized)"
    fi
fi

# Skip migrations - PostgreSQL schema is managed via SQL files
echo "📊 Skipping migrations (PostgreSQL schema managed via SQL files)"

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
