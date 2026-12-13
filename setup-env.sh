#!/bin/bash

# MAESTRO - Environment Setup Script
# This script helps you set up your .env file for the first time

set -e

# Usage: ./setup-env.sh [--auto]
#   --auto  Non-interactive: localhost setup, port 80, random secrets. Used by
#           start.sh when no .env exists yet. Never overwrites an existing .env.
AUTO=false
if [ "$1" = "--auto" ]; then
    AUTO=true
fi

# Set KEY=value in .env without going through sed (passwords may contain any
# character, including / & \ that would break a sed replacement).
set_env() {
    local key="$1" value="$2" tmp
    tmp=$(mktemp)
    V="$value" awk -v k="$key" 'index($0, k "=") == 1 { print k "=" ENVIRON["V"]; next } { print }' .env > "$tmp"
    cat "$tmp" > .env
    rm -f "$tmp"
}

# True if KEY is missing from .env or still holds one of the template placeholders
is_placeholder() {
    local value
    value=$(awk -F= -v k="$1" 'index($0, k "=") == 1 { sub(/^[^=]*=/, ""); print; exit }' .env)
    [ -z "$value" ] || [[ "$value" == CHANGE_THIS* ]] || [[ "$value" == GENERATE_A_RANDOM_KEY* ]]
}

gen_password() {
    if command -v openssl &> /dev/null; then
        openssl rand -base64 48 | tr -d "=+/\n" | cut -c1-"$1"
    else
        LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1"
    fi
}

echo "# MAESTRO - Environment Setup"
echo "=================================="

# Check if .env already exists
if [ -f ".env" ] && [ "$AUTO" = "true" ]; then
    echo ".env already exists - nothing to do."
    exit 0
fi
if [ -f ".env" ]; then
    echo "⚠️  .env file already exists!"
    read -p "Do you want to overwrite it? (y/N): " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "Setup cancelled."
        exit 0
    fi
fi

# Copy .env.example to .env
if [ ! -f ".env.example" ]; then
    echo "❌ .env.example file not found!"
    echo "Please make sure you're in the correct directory."
    exit 1
fi

cp .env.example .env
echo "✅ Created .env from .env.example"

# Prompt for basic configuration
echo ""
echo "📝 Basic Configuration Setup"
echo "You can modify these values later in the .env file"
echo ""

# Detect OS for sed compatibility
if [[ "$OSTYPE" == "darwin"* ]]; then
    # macOS requires backup extension for in-place editing
    SED_INPLACE=(-i '')
else
    # Linux doesn't require backup extension
    SED_INPLACE=(-i)
fi

# Simple setup mode
echo ""
echo "Choose setup mode:"
echo "1) Simple (localhost only) - Recommended for most users"
echo "2) Network (access from other devices)"
echo "3) Custom domain (for reverse proxy setups)"
if [ "$AUTO" = "true" ]; then
    setup_mode=1
else
    read -p "Choice (1-3, default: 1): " setup_mode
fi
setup_mode=${setup_mode:-1}

case $setup_mode in
    2)
        # Auto-detect machine IP for network access
        if [[ "$OSTYPE" == "darwin"* ]]; then
            # macOS-specific IP detection
            ip=$(ifconfig | grep -Eo 'inet (addr:)?([0-9]*\.){3}[0-9]*' | grep -Eo '([0-9]*\.){3}[0-9]*' | grep -v '127.0.0.1' | head -1)
        else
            # Linux IP detection
            ip=$(hostname -I 2>/dev/null | awk '{print $1}')
        fi
        
        if [ -n "$ip" ]; then
            echo "🔍 Auto-detected IP: $ip"
            read -p "Use this IP? (Y/n): " use_detected
            if [[ $use_detected =~ ^[Nn]$ ]]; then
                read -p "Enter IP address: " ip
            fi
        else
            read -p "Enter IP address: " ip
        fi
        
        # Add the IP to CORS allowed origins
        sed "${SED_INPLACE[@]}" "s/CORS_ALLOWED_ORIGINS=\*/CORS_ALLOWED_ORIGINS=http:\/\/$ip,http:\/\/localhost/" .env
        echo "✅ Configured for network access from: $ip"
        ;;
    3)
        read -p "Enter your domain (e.g., researcher.local or app.example.com): " domain
        read -p "Using HTTPS? (y/N): " use_https
        
        if [[ $use_https =~ ^[Yy]$ ]]; then
            protocol="https"
        else
            protocol="http"
        fi
        
        # Set CORS for the custom domain
        sed "${SED_INPLACE[@]}" "s/CORS_ALLOWED_ORIGINS=\*/CORS_ALLOWED_ORIGINS=$protocol:\/\/$domain/" .env
        sed "${SED_INPLACE[@]}" "s/ALLOW_CORS_WILDCARD=true/ALLOW_CORS_WILDCARD=false/" .env
        echo "✅ Configured for custom domain: $protocol://$domain"
        ;;
    *)
        # Simple localhost setup - no changes needed
        echo "✅ Using simple localhost configuration"
        echo "   The application will be accessible at: http://localhost"
        ;;
esac

# Port configuration
echo ""
if [ "$AUTO" != "true" ]; then
    read -p "Port for MAESTRO (default: 80): " maestro_port
fi
maestro_port=${maestro_port:-80}
sed "${SED_INPLACE[@]}" "s/MAESTRO_PORT=80/MAESTRO_PORT=$maestro_port/" .env

# Database Security Configuration
echo ""
echo "🔐 Database Security Setup"
echo "Choose how to set database passwords:"
echo "1) Generate secure random passwords (recommended)"
echo "2) Enter custom passwords"
echo "3) Skip (keep the template database password - NOT RECOMMENDED; the admin password and JWT secret are still randomised)"
if [ "$AUTO" = "true" ]; then
    pass_mode=1
else
    read -p "Choice (1-3, default: 1): " pass_mode
fi
pass_mode=${pass_mode:-1}

case $pass_mode in
    1)
        # Generate secure random passwords
        # An existing PostgreSQL volume was initialised with the old default
        # password (the data directory keeps it), so a new random one would lock
        # the backend out. Keep the default in that case.
        if command -v docker &> /dev/null && docker volume ls -q 2>/dev/null | grep -q 'postgres-data$'; then
            echo "⚠️  An existing PostgreSQL data volume was found - keeping the default"
            echo "   POSTGRES_PASSWORD so it can still be opened. To rotate it, change the"
            echo "   role password inside PostgreSQL first, then update .env."
            postgres_pass="maestro_password"
        else
            postgres_pass=$(gen_password 25)
        fi
        admin_pass=$(gen_password 16)

        set_env POSTGRES_PASSWORD "$postgres_pass"
        set_env ADMIN_PASSWORD "$admin_pass"
        admin_pass_generated=true

        echo "✅ Generated secure passwords"
        echo "   Database credentials are stored in .env"
        ;;
    2)
        # Custom passwords
        read -sp "Enter PostgreSQL password: " postgres_pass
        echo
        read -sp "Confirm PostgreSQL password: " postgres_pass_confirm
        echo
        if [ "$postgres_pass" != "$postgres_pass_confirm" ]; then
            echo "❌ Passwords don't match. Generating a random database password instead."
            postgres_pass=$(gen_password 25)
        fi
        set_env POSTGRES_PASSWORD "$postgres_pass"
        
        read -sp "Enter Admin password: " admin_pass
        echo
        read -sp "Confirm Admin password: " admin_pass_confirm
        echo
        if [ "$admin_pass" != "$admin_pass_confirm" ]; then
            echo "❌ Passwords don't match. Generating a random admin password instead."
            admin_pass=$(gen_password 16)
            admin_pass_generated=true
        fi
        set_env ADMIN_PASSWORD "$admin_pass"

        echo "✅ Custom passwords set"
        ;;
    *)
        echo "⚠️  WARNING: the database password stays at the template value."
        echo "   Please change POSTGRES_PASSWORD in .env before deploying to production"
        ;;
esac

# JWT secret and admin password have no defaults in docker-compose.yml, so make
# sure they are always real random values, whatever was chosen above.
if is_placeholder JWT_SECRET_KEY; then
    set_env JWT_SECRET_KEY "$(gen_password 64)"
fi
if is_placeholder ADMIN_PASSWORD; then
    admin_pass=$(gen_password 16)
    set_env ADMIN_PASSWORD "$admin_pass"
    admin_pass_generated=true
fi

if [ "$admin_pass_generated" = "true" ]; then
    echo ""
    echo "⚠️  SAVE THESE CREDENTIALS (shown only once, also stored in .env):"
    echo "   Admin Username: admin"
    echo "   Admin Password: $admin_pass"
fi

# Timezone
# (--auto must not prompt: with no terminal, read hits EOF and set -e aborts the script)
if [ "$AUTO" != "true" ]; then
    read -p "Timezone (default: America/Chicago): " timezone
fi
timezone=${timezone:-America/Chicago}
sed "${SED_INPLACE[@]}" "s|TZ=America/Chicago|TZ=$timezone|" .env
sed "${SED_INPLACE[@]}" "s|VITE_SERVER_TIMEZONE=America/Chicago|VITE_SERVER_TIMEZONE=$timezone|" .env

echo ""
echo "🎉 Setup complete!"
echo ""
echo "Your .env file has been created."
echo ""
echo "Access MAESTRO at:"
if [ "$maestro_port" = "80" ]; then
    case $setup_mode in
        2) echo "  http://$ip" ;;
        3) echo "  $protocol://$domain" ;;
        *) echo "  http://localhost" ;;
    esac
else
    case $setup_mode in
        2) echo "  http://$ip:$maestro_port" ;;
        3) echo "  $protocol://$domain:$maestro_port" ;;
        *) echo "  http://localhost:$maestro_port" ;;
    esac
fi
echo ""
echo "Login credentials:"
echo "  Username: admin"
if [ "$admin_pass_generated" = "true" ]; then
    echo "  Password: $admin_pass"
else
    echo "  Password: the one you entered above (also in .env as ADMIN_PASSWORD)"
fi
echo ""
echo "Start MAESTRO with (detects your GPU automatically):"
echo "  ./start.sh"
echo ""
echo "⚠️  IMPORTANT - First Run:"
echo "  Initial startup takes 5-10 minutes to download AI models"
echo "  Monitor progress with: docker compose logs -f maestro-backend"
echo "  Wait for message: MAESTRO Backend Started Successfully!"
echo ""
echo "To modify settings later:"
echo "  nano .env"
