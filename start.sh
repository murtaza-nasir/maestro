#!/bin/bash

# Maestro startup script with automatic GPU detection

set -e

echo "[START] Starting Maestro..."

# Run from the directory this script lives in (compose files and .env are here)
cd "$(dirname "${BASH_SOURCE[0]}")"

# --- .env handling ----------------------------------------------------------

# Check if .env file exists; if not, generate one with random secrets
if [ ! -f .env ]; then
    echo "[WARN] No .env file found. Generating one with random secrets (setup-env.sh --auto)..."
    if [ -f setup-env.sh ]; then
        bash ./setup-env.sh --auto
        echo "[OK] Created .env file. Review it and re-run ./setup-env.sh for custom options."
    else
        echo "[ERROR] setup-env.sh not found. Copy .env.example to .env and set JWT_SECRET_KEY and ADMIN_PASSWORD."
        exit 1
    fi
fi

# Read a KEY from .env (last assignment wins, CR and quotes stripped)
env_file_value() {
    awk -F= -v k="$1" 'index($0, k "=") == 1 { v = substr($0, length(k) + 2) } END { print v }' .env \
        | tr -d '\r' | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}

# Set KEY=value in .env (replace the line, or append when missing)
env_file_set() {
    local key="$1" value="$2" tmp
    tmp=$(mktemp)
    if awk -v k="$key" 'index($0, k "=") == 1 { found = 1 } END { exit !found }' .env; then
        V="$value" awk -v k="$key" 'index($0, k "=") == 1 { print k "=" ENVIRON["V"]; next } { print }' .env > "$tmp"
    else
        { cat .env; echo "$key=$value"; } > "$tmp"
    fi
    cat "$tmp" > .env
    rm -f "$tmp"
}

random_secret() {
    if command -v openssl &> /dev/null; then
        openssl rand -hex "$(( $1 / 2 ))"
    else
        LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1"
    fi
}

is_placeholder() {
    [ -z "$1" ] || [[ "$1" == CHANGE_THIS* ]] || [[ "$1" == GENERATE_A_RANDOM_KEY* ]] \
        || [ "$1" = "your-secret-key-change-this" ]
}

# JWT_SECRET_KEY is required by docker-compose.yml. A missing or placeholder value
# is replaced by a random one (existing login sessions become invalid once).
if is_placeholder "$(env_file_value JWT_SECRET_KEY)"; then
    echo "[WARN] JWT_SECRET_KEY is missing or still a placeholder - generating a random one in .env"
    env_file_set JWT_SECRET_KEY "$(random_secret 64)"
fi

# ADMIN_PASSWORD is only used when the admin user is first created, so a stored
# admin keeps its current password. Generate one for a missing value; warn for placeholders.
admin_pw="$(env_file_value ADMIN_PASSWORD)"
if [ -z "$admin_pw" ]; then
    echo "[WARN] ADMIN_PASSWORD is not set - generating a random one in .env (used only if the admin user does not exist yet)"
    env_file_set ADMIN_PASSWORD "$(random_secret 16)"
elif is_placeholder "$admin_pw"; then
    echo "[WARN] ADMIN_PASSWORD in .env is still the template placeholder. Run ./setup-env.sh or edit .env"
    echo "       before first login on a new install."
fi

# Load .env into this shell without executing it (values may contain spaces,
# quotes, # or $). Compose reads .env itself; we only need a few values here.
load_env() {
    local line key value
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
        key="${BASH_REMATCH[1]}"
        value="${BASH_REMATCH[2]}"
        if [[ "$value" =~ ^\"(.*)\"[[:space:]]*$ ]] || [[ "$value" =~ ^\'(.*)\'[[:space:]]*$ ]]; then
            value="${BASH_REMATCH[1]}"
        else
            value="${value%%[[:space:]]#*}"          # strip trailing "# comment"
            value="${value%"${value##*[![:space:]]}"}" # trim trailing whitespace
        fi
        export "$key=$value"
    done < .env
}
load_env

# --- GPU detection (after .env so FORCE_CPU_MODE from .env is honoured) -----

source ./detect_gpu.sh

COMPOSE_FILES="$(get_compose_files)"
if [ "$GPU_SUPPORT" = "nvidia" ]; then
    export GPU_AVAILABLE=true
    echo "[GPU] NVIDIA GPU detected - enabling GPU support"
else
    export GPU_AVAILABLE=false
    case "$GPU_SUPPORT" in
        mac)              echo "[INFO] macOS detected - running in CPU mode" ;;
        cpu_forced)       echo "[INFO] FORCE_CPU_MODE=true - running in CPU mode" ;;
        nvidia_no_docker) echo "[WARN] NVIDIA GPU found but Docker cannot use it (install nvidia-container-toolkit) - running in CPU mode" ;;
        *)                echo "[INFO] No GPU detected - running in CPU mode" ;;
    esac
fi

# Ensure cache directories exist (Docker will create them but this ensures proper permissions)
mkdir -p maestro_model_cache maestro_datalab_cache maestro_backend/data reports pdfs

# Check if images exist, build if needed
echo "[CHECK] Checking Docker images..."
if ! docker image inspect maestro-backend > /dev/null 2>&1; then
    echo "[BUILD] Building Docker images for first time setup..."
    docker compose $COMPOSE_FILES --profile cli build
elif ! docker image inspect maestro-cli > /dev/null 2>&1; then
    echo "[BUILD] Building CLI image..."
    docker compose $COMPOSE_FILES --profile cli build cli
fi

# Start services (waits for postgres -> backend -> nginx to report healthy)
echo "[DOCKER] Starting Docker services (waiting for health checks - the first start can take several minutes)..."
if ! docker compose $COMPOSE_FILES up -d; then
    echo "[ERROR] Failed to start services. Check logs with: docker compose $COMPOSE_FILES logs backend"
    exit 1
fi

# Check if services are running
sleep 5
if docker compose $COMPOSE_FILES ps | grep -q "Up"; then
    echo "[OK] Maestro is running!"
    echo ""
    echo "[ACCESS] Access MAESTRO at:"
    # Use the new nginx proxy port if available, fallback to old config for backward compatibility
    if [ -n "${MAESTRO_PORT}" ]; then
        if [ "${MAESTRO_PORT}" = "80" ]; then
            echo "         http://localhost"
        else
            echo "         http://localhost:${MAESTRO_PORT}"
        fi
    else
        # Backward compatibility
        echo "         Frontend: http://${FRONTEND_HOST:-localhost}:${FRONTEND_PORT:-3030}"
        echo "         Backend API: http://${BACKEND_HOST:-localhost}:${BACKEND_PORT:-8001}"
    fi
    echo ""
    echo "[STATUS] GPU Available: ${GPU_AVAILABLE}"
    echo ""
    echo "[NOTE] IMPORTANT - First Run:"
    echo "       Initial startup takes 5-10 minutes to download AI models"
    echo "       Monitor progress with: docker compose $COMPOSE_FILES logs -f backend"
    echo "       Wait for message: MAESTRO Backend Started Successfully!"
else
    echo "[ERROR] Failed to start services. Check logs with: docker compose $COMPOSE_FILES logs"
    exit 1
fi
