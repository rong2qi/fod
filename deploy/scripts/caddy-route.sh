#!/usr/bin/env bash
set -Eeuo pipefail

MODE=${1:-install}
FOD_ROOT=${FOD_ROOT:-/opt/fod}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=load-deploy-config.sh
source "$SCRIPT_DIR/load-deploy-config.sh"
load_fod_deploy_config
SECRETS_DIR="$FOD_ROOT/secrets"
BACKUP_DIR="$FOD_ROOT/backups"
CADDYFILE=${CADDYFILE:-/etc/caddy/Caddyfile}
CADDY_CONTAINER=${CADDY_CONTAINER:-caddy}
CADDY_CONTAINER_CONFIG=${CADDY_CONTAINER_CONFIG:-/etc/caddy/Caddyfile}
CADDY_FALLBACK=${CADDY_FALLBACK:-http://127.0.0.1:8081}

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
if [[ "$MODE" != install && "$MODE" != remove ]]; then
  echo "Usage: $0 [install|remove]" >&2
  exit 2
fi
if [[ ! -f "$CADDYFILE" ]]; then
  echo "Caddyfile not found: $CADDYFILE" >&2
  exit 1
fi

install -d -m 0750 "$BACKUP_DIR"
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
backup="$BACKUP_DIR/Caddyfile.$timestamp.before-$MODE.bak"
cp --archive -- "$CADDYFILE" "$backup"
chmod 0600 "$backup"

restore_backup() {
  python3 "$SCRIPT_DIR/caddy_patch.py" --caddyfile "$CADDYFILE" --mode restore --restore-file "$backup"
  docker exec "$CADDY_CONTAINER" caddy validate --config "$CADDY_CONTAINER_CONFIG" --adapter caddyfile >/dev/null
  docker exec "$CADDY_CONTAINER" caddy reload --config "$CADDY_CONTAINER_CONFIG" --adapter caddyfile >/dev/null
}

patch_args=(--caddyfile "$CADDYFILE" --mode "$MODE" --fallback "$CADDY_FALLBACK")
if [[ "$MODE" == install ]]; then
  patch_args+=(--hash-file "$SECRETS_DIR/basic-auth.hash")
  if [[ -f "$SECRETS_DIR/basic-auth.env" ]]; then
    # shellcheck disable=SC1090
    source "$SECRETS_DIR/basic-auth.env"
    patch_args+=(--username "$BASIC_AUTH_USERNAME")
  fi
fi

if ! python3 "$SCRIPT_DIR/caddy_patch.py" "${patch_args[@]}"; then
  python3 "$SCRIPT_DIR/caddy_patch.py" --caddyfile "$CADDYFILE" --mode restore --restore-file "$backup"
  echo "Caddy patch failed; restored $backup" >&2
  exit 1
fi

if ! docker exec "$CADDY_CONTAINER" caddy validate --config "$CADDY_CONTAINER_CONFIG" --adapter caddyfile; then
  restore_backup
  echo "Caddy validation failed; restored and reloaded $backup" >&2
  exit 1
fi

if ! docker exec "$CADDY_CONTAINER" caddy reload --config "$CADDY_CONTAINER_CONFIG" --adapter caddyfile; then
  restore_backup
  echo "Caddy reload failed; restored and reloaded $backup" >&2
  exit 1
fi

if [[ "$MODE" == install && ! -s "$SECRETS_DIR/pre-fod-caddy-backup" ]]; then
  printf '%s\n' "$backup" >"$SECRETS_DIR/pre-fod-caddy-backup"
  chmod 0600 "$SECRETS_DIR/pre-fod-caddy-backup"
fi

echo "Caddy $MODE completed; backup: $backup"
