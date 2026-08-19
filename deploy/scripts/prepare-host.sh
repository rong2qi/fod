#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=load-deploy-config.sh
source "$SCRIPT_DIR/load-deploy-config.sh"
load_fod_deploy_config
SECRETS_DIR="$FOD_ROOT/secrets"
DATA_DIR="$FOD_ROOT/data"
CADDY_CONTAINER=${CADDY_CONTAINER:-caddy}
PUBLIC_ORIGIN=${PUBLIC_ORIGIN:-}
PUBLIC_HOST=${PUBLIC_HOST:-}
BASIC_AUTH_USERNAME=${BASIC_AUTH_USERNAME:-fod-admin}

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root (for example: sudo bash $0)." >&2
  exit 1
fi
require_public_origin
if [[ -z "$PUBLIC_HOST" ]]; then
  PUBLIC_HOST=${PUBLIC_ORIGIN#https://}
  PUBLIC_HOST=${PUBLIC_HOST%%:*}
fi
PUBLIC_URL="$PUBLIC_ORIGIN/fod/"

for command_name in docker openssl curl tar realpath sha256sum awk python3 \
  systemctl install find sed grep; do
  command -v "$command_name" >/dev/null 2>&1 || {
    echo "Required command is missing: $command_name" >&2
    exit 1
  }
done

docker compose version >/dev/null
docker inspect "$CADDY_CONTAINER" >/dev/null

install -d -m 0750 "$FOD_ROOT" "$FOD_ROOT/releases" "$FOD_ROOT/data" "$FOD_ROOT/backups"
install -d -m 0700 "$SECRETS_DIR" "$DATA_DIR/postgres" "$FOD_ROOT/backups/postgres"

umask 077

if [[ ! -s "$SECRETS_DIR/fod.env" ]]; then
  postgres_password=$(openssl rand -hex 24)
  cat >"$SECRETS_DIR/fod.env" <<EOF
APP_ENV=production
TIMEZONE=Asia/Shanghai
FRONTEND_DIR=/srv/fod/frontend
AUTO_CREATE_SCHEMA=false
POSTGRES_DB=fod
POSTGRES_USER=fod_app
POSTGRES_PASSWORD=$postgres_password
DATABASE_URL=postgresql+psycopg://fod_app:$postgres_password@fod-db:5432/fod
SEED_ON_START=true
WORKER_INTERVAL_SECONDS=300
WORKER_HEARTBEAT_FILE=/tmp/fod-worker-heartbeat
WORKER_HEARTBEAT_GRACE_SECONDS=120
LOG_LEVEL=INFO
EOF
  chmod 0600 "$SECRETS_DIR/fod.env"
  unset postgres_password
  echo "Generated $SECRETS_DIR/fod.env"
else
  # Normalize legacy variable names and force Alembic to remain the only
  # production schema manager. Existing seed and operator-tuned values remain.
  sed -i \
    -e 's/^APP_TIMEZONE=/TIMEZONE=/' \
    -e 's/^APP_FRONTEND_DIR=/FRONTEND_DIR=/' \
    "$SECRETS_DIR/fod.env"
  if grep -q '^AUTO_CREATE_SCHEMA=' "$SECRETS_DIR/fod.env"; then
    sed -i 's/^AUTO_CREATE_SCHEMA=.*/AUTO_CREATE_SCHEMA=false/' "$SECRETS_DIR/fod.env"
  else
    printf 'AUTO_CREATE_SCHEMA=false\n' >>"$SECRETS_DIR/fod.env"
  fi
  grep -q '^WORKER_HEARTBEAT_FILE=' "$SECRETS_DIR/fod.env" \
    || printf 'WORKER_HEARTBEAT_FILE=/tmp/fod-worker-heartbeat\n' >>"$SECRETS_DIR/fod.env"
  grep -q '^WORKER_HEARTBEAT_GRACE_SECONDS=' "$SECRETS_DIR/fod.env" \
    || printf 'WORKER_HEARTBEAT_GRACE_SECONDS=120\n' >>"$SECRETS_DIR/fod.env"
  chmod 0600 "$SECRETS_DIR/fod.env"
  echo "Keeping existing $SECRETS_DIR/fod.env"
fi

if [[ ! -s "$SECRETS_DIR/basic-auth.env" || ! -s "$SECRETS_DIR/basic-auth.hash" ]]; then
  basic_auth_password=$(openssl rand -hex 18)
  basic_auth_hash=$(printf '%s\n' "$basic_auth_password" \
    | docker exec -i "$CADDY_CONTAINER" caddy hash-password --algorithm bcrypt)
  printf 'BASIC_AUTH_USERNAME=%s\n' \
    "$BASIC_AUTH_USERNAME" >"$SECRETS_DIR/basic-auth.env"
  printf '%s\n' "$basic_auth_hash" >"$SECRETS_DIR/basic-auth.hash"
  cat >"$SECRETS_DIR/initial-access.txt" <<EOF
FOD dashboard: $PUBLIC_URL
Username: $BASIC_AUTH_USERNAME
Password: $basic_auth_password

Retrieve this file with: sudo cat $SECRETS_DIR/initial-access.txt
Rotate the password after handoff with: sudo bash $FOD_ROOT/current/deploy/scripts/rotate-basic-auth.sh
EOF
  cat >"$SECRETS_DIR/fod.netrc" <<EOF
machine $PUBLIC_HOST
login $BASIC_AUTH_USERNAME
password $basic_auth_password
EOF
  chmod 0600 "$SECRETS_DIR/basic-auth.env" "$SECRETS_DIR/basic-auth.hash" \
    "$SECRETS_DIR/initial-access.txt" "$SECRETS_DIR/fod.netrc"
  unset basic_auth_password basic_auth_hash
  echo "Generated independent FOD Basic Auth credentials. The password was not printed."
else
  chmod 0600 "$SECRETS_DIR/basic-auth.env" "$SECRETS_DIR/basic-auth.hash"
  # Recreate local verification/handoff files if the core credential exists but
  # an operator removed one of the convenience files.
  # shellcheck disable=SC1090
  source "$SECRETS_DIR/basic-auth.env"
  # Older private deployments stored a redundant plaintext password in this
  # file. Keep only the non-secret username; authenticated verification uses
  # the root-only netrc file.
  printf 'BASIC_AUTH_USERNAME=%s\n' "$BASIC_AUTH_USERNAME" >"$SECRETS_DIR/basic-auth.env"
  if [[ ! -s "$SECRETS_DIR/fod.netrc" ]]; then
    echo "Missing $SECRETS_DIR/fod.netrc; run configure-private-access.sh." >&2
    exit 1
  fi
  if [[ ! -s "$SECRETS_DIR/initial-access.txt" ]]; then
    echo "Missing $SECRETS_DIR/initial-access.txt; run configure-private-access.sh." >&2
    exit 1
  fi
  chmod 0600 "$SECRETS_DIR/fod.netrc" "$SECRETS_DIR/initial-access.txt"
  unset BASIC_AUTH_PASSWORD || true
  echo "Keeping existing FOD Basic Auth credentials"
fi

echo "Host directories and secrets are ready under $FOD_ROOT"
