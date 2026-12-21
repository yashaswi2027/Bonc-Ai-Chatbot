#!/usr/bin/env bash
# Pull latest commits from GitHub and rebuild/restart BONC AI Chatbot on VPS.
# Usage:
#   cd /opt/bonc-chatbot && sudo bash deploy/update.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ $EUID -eq 0 ]] || { echo "Run as root: sudo bash deploy/update.sh" >&2; exit 1; }

cd "$REPO_DIR"
BRANCH="${BRANCH:-$(git rev-parse --abbrev-ref HEAD)}"
APP_PORT="$(grep -E '^APP_PORT=' "$REPO_DIR/.env" | tail -n1 | cut -d= -f2- || true)"
APP_PORT="${APP_PORT:-8091}"

echo "==> Pulling latest commits from origin/$BRANCH"
git pull --ff-only origin "$BRANCH"

echo "==> Rebuilding and restarting containers"
APP_PORT="$APP_PORT" docker compose up -d --build
docker image prune -f >/dev/null

echo -n "==> Waiting for /ready"
for _ in $(seq 45); do
  if curl -fsS "http://127.0.0.1:$APP_PORT/ready" >/dev/null 2>&1; then
    echo " Updated and ready!"
    exit 0
  fi
  echo -n "."; sleep 2
done

echo
docker compose logs --tail 60 bonc-ai
echo "ERROR: Service did not report ready after update." >&2
exit 1
