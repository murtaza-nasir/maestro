#!/bin/bash
# Container entrypoint: when started as root, repair ownership of the writable
# mount points (bind mounts / volumes written by earlier root-run containers),
# then drop privileges to the unprivileged "app" user and exec the command.
# Set MAESTRO_RUN_AS_ROOT=true to skip both steps and keep running as root.
set -e

APP_USER=app

if [ "$(id -u)" = "0" ] && [ "${MAESTRO_RUN_AS_ROOT:-false}" != "true" ]; then
    for dir in /app/ai_researcher/data /app/data /app/reports /app/pdfs \
               "${HF_HOME:-/home/app/.cache/huggingface}" /home/app/.cache/datalab; do
        if [ -d "$dir" ]; then
            # Cheap check first: only walk and chown if something is not owned by app.
            if [ -n "$(find "$dir" -xdev ! -user "$APP_USER" -print -quit 2>/dev/null)" ]; then
                echo "[entrypoint] Fixing ownership of $dir for user $APP_USER..."
                chown -R "$APP_USER:$APP_USER" "$dir" 2>/dev/null \
                    || echo "[entrypoint] WARNING: could not chown $dir (continuing)"
            fi
        fi
    done
    exec setpriv --reuid="$APP_USER" --regid="$APP_USER" --init-groups "$@"
fi

exec "$@"
