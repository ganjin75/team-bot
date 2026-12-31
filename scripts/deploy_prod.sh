#!/usr/bin/env bash
set -euo pipefail

# Repeatable production deployment for team-bot
# Usage: TEAMBOT_REMOTE_HOST=user@your-server TEAMBOT_REMOTE_DIR=/opt/team-bot ./scripts/deploy_prod.sh
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE_HOST="${TEAMBOT_REMOTE_HOST:?Please set TEAMBOT_REMOTE_HOST (e.g. user@your-server)}"
REMOTE_DIR="${TEAMBOT_REMOTE_DIR:-/opt/team-bot}"
PUBLIC_BASE="${TEAMBOT_PUBLIC_BASE:-https://www.soulbot.com.cn/teambot}"

echo "=== 1. Pre-flight syntax & unit tests ==="
node --check "${ROOT_DIR}/skills/alumni-onboard/platform.mjs"
node --check "${ROOT_DIR}/skills/wechat-ilink/ilink.mjs"
(cd "${ROOT_DIR}/server" && PYTHONPATH=../seed-agent .venv/bin/pytest -q tests ../seed-agent/tests)
(cd "${ROOT_DIR}/cli" && npm test)

echo "=== 2. Sync repository to ${REMOTE_HOST}:${REMOTE_DIR} ==="
rsync -az --delete \
  --exclude '.venv' \
  --exclude 'node_modules' \
  --exclude '.pytest_cache' \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  --exclude '*.db' \
  --exclude '.env' \
  --exclude 'seed-cli.json' \
  --exclude 'uploads' \
  --exclude 'data' \
  --exclude 'dist' \
  "${ROOT_DIR}/" "${REMOTE_HOST}:${REMOTE_DIR}/"

echo "=== 3. Remote migrate, build CLI, and restart systemd services ==="
ssh "${REMOTE_HOST}" "
set -e
cd ${REMOTE_DIR}/server
.venv/bin/alembic upgrade head
.venv/bin/alembic current
cd ${REMOTE_DIR}/cli
npm run build >/dev/null
systemctl restart teambot-server teambot-onboarding teambot-routing
sleep 2
systemctl is-active teambot-server teambot-onboarding teambot-routing
"

echo "=== 4. Live HTTPS verification (with startup retry) ==="
HEALTH_OK=0
for attempt in $(seq 1 15); do
  if HEALTH_OUT="$(curl -fsS "${PUBLIC_BASE}/health" 2>/dev/null)"; then
    echo "${HEALTH_OUT}"
    HEALTH_OK=1
    break
  fi
  sleep 1
done
if [ "${HEALTH_OK}" -ne 1 ]; then
  echo "ERROR: ${PUBLIC_BASE}/health failed after 15s" >&2
  exit 1
fi
VERSION_OUT="$(curl -fsS "${PUBLIC_BASE}/api/v1/version")"
echo "${VERSION_OUT}"
echo "DEPLOY_PROD_OK"
