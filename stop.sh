#!/bin/bash

# Maestro shutdown script

echo "🛑 Stopping Maestro..."

cd "$(dirname "${BASH_SOURCE[0]}")"

# Source GPU detection to determine which compose files were used
source ./detect_gpu.sh

# Same file selection as start.sh: nvidia -> base + GPU override; mac, cpu,
# cpu_forced, nvidia_no_docker, amd_* -> the CPU file.
COMPOSE_FILES="$(get_compose_files)"

# JWT_SECRET_KEY / ADMIN_PASSWORD are required by the compose file even for
# "down"; .env normally provides them, otherwise use throwaway values.
export JWT_SECRET_KEY="${JWT_SECRET_KEY:-unused-for-down}"
export ADMIN_PASSWORD="${ADMIN_PASSWORD:-unused-for-down}"

# Stop services
docker compose $COMPOSE_FILES down

echo "✅ Maestro stopped."
