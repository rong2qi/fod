#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
CURRENT_LINK="$FOD_ROOT/current"
ENV_FILE="$FOD_ROOT/secrets/fod.env"

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
if [[ ! -f "$CURRENT_LINK/docker-compose.yml" ]]; then
  echo "No deployed FOD release was found." >&2
  exit 1
fi

bash "$CURRENT_LINK/deploy/scripts/caddy-route.sh" remove
docker compose --project-name fod --env-file "$ENV_FILE" --file "$CURRENT_LINK/docker-compose.yml" down
systemctl disable --now fod-postgres-backup.timer 2>/dev/null || true

echo "FOD public route and containers were stopped. Database files, releases, secrets and backups remain under $FOD_ROOT."
