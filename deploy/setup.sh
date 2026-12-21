#!/usr/bin/env bash
# First-time setup of BONC AI Chatbot on Ubuntu VPS.
# Can be run directly on a fresh server (it clones the repo if /opt/bonc-chatbot doesn't exist):
#   curl -fsSL https://raw.githubusercontent.com/yashaswi2027/Bonc-Ai-Chatbot/yashasvi/deploy/setup.sh | sudo bash
# Or after cloning manually:
#   sudo bash deploy/setup.sh
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/yashaswi2027/Bonc-Ai-Chatbot.git}"
BRANCH="${BRANCH:-yashasvi}"
INSTALL_DIR="${INSTALL_DIR:-/opt/bonc-chatbot}"
SITE_NAME="bonc-chatbot"

say()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWARNING:\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Run as root: sudo bash deploy/setup.sh"

# 1. Install Git, Docker, Nginx if missing
say "Checking packages (git, docker, nginx)"
pkgs=()
command -v git >/dev/null || pkgs+=(git)
docker compose version >/dev/null 2>&1 || pkgs+=(docker.io docker-compose-v2)
command -v nginx >/dev/null || pkgs+=(nginx)
if ((${#pkgs[@]})); then
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y "${pkgs[@]}"
fi
systemctl enable --now docker nginx

# 2. Clone repo if not already inside it
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "$SCRIPT_DIR/../docker-compose.yml" ]]; then
  REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
else
  REPO_DIR="$INSTALL_DIR"
  if [[ ! -d "$REPO_DIR/.git" ]]; then
    say "Cloning $REPO_URL ($BRANCH) into $REPO_DIR"
    git clone -b "$BRANCH" "$REPO_URL" "$REPO_DIR"
  fi
fi

ENV_FILE="$REPO_DIR/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  cp "$REPO_DIR/.env.example" "$ENV_FILE"
  die "Created $ENV_FILE from .env.example. Fill in SQL_SERVER_*, JWT_SECRET, ROOT_PATH=/svm/chatbot, then re-run: sudo bash $REPO_DIR/deploy/setup.sh"
fi

env_get() {
  local v
  v="$(grep -E "^$1=" "$ENV_FILE" | tail -n1 | cut -d= -f2- || true)"
  v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
  printf '%s' "${v:-${2:-}}"
}

APP_PORT="$(env_get APP_PORT 8091)"
PREFIX="$(env_get ROOT_PATH /svm/chatbot)"
PREFIX="${PREFIX%/}"

# 3. Start Docker Compose stack (Qdrant + Redis + BONC AI Chatbot)
say "Building and starting Docker containers"
cd "$REPO_DIR"
APP_PORT="$APP_PORT" docker compose up -d --build

echo -n "Waiting for /ready"
for i in $(seq 45); do
  if curl -fsS "http://127.0.0.1:$APP_PORT/ready" >/dev/null 2>&1; then
    echo " ready!"
    break
  fi
  (( i == 45 )) && { echo; docker compose logs --tail 60 bonc-ai; die "Chatbot API did not become ready."; }
  echo -n "."; sleep 2
done

# 4. Install Nginx location snippet
say "Configuring Nginx snippet for $PREFIX -> 127.0.0.1:$APP_PORT"
mkdir -p /etc/nginx/snippets
SNIPPET="/etc/nginx/snippets/$SITE_NAME.conf"
sed -e "s#__PREFIX__#$PREFIX#g" -e "s/__APP_PORT__/$APP_PORT/g" \
  "$REPO_DIR/deploy/nginx-bonc-chatbot-location.conf" > "$SNIPPET"

if ! grep -qsE "^[[:space:]]*include[[:space:]]+(/etc/nginx/)?snippets/$SITE_NAME[.]conf;" /etc/nginx/sites-enabled/*; then
  cat <<EOF

One manual step left: open your HTTPS Nginx site config (e.g. /etc/nginx/sites-enabled/boncaistageapi...)
and inside its "listen 443 ssl" server block, add:

    include snippets/$SITE_NAME.conf;

Then run:
    sudo nginx -t && sudo systemctl reload nginx

Swagger will be live at: https://<DOMAIN>$PREFIX/docs
EOF
  exit 0
fi

nginx -t && systemctl reload nginx
say "Done! Swagger UI: https://<DOMAIN>$PREFIX/docs | Demo UI: https://<DOMAIN>$PREFIX/demo"
