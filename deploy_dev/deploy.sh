#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="/opt/conjure"
SERVICE_NAME="conjure"

echo "=== Deploy started at $(date) ==="

cd "$PROJECT_DIR"

# Pull latest from production branch
git fetch origin production
git reset --hard origin/production

# Install/update dependencies
poetry install --no-interaction --no-ansi

# Schedule restart in a detached process so it survives the service being stopped
setsid bash -c "sleep 2 && sudo systemctl restart $SERVICE_NAME" &>/dev/null &

echo "=== Deploy finished at $(date) ==="
