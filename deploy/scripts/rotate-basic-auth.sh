#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=load-deploy-config.sh
source "$SCRIPT_DIR/load-deploy-config.sh"
load_fod_deploy_config
SECRETS_DIR="$FOD_ROOT/secrets"
CADDY_CONTAINER=${CADDY_CONTAINER:-caddy}
PUBLIC_ORIGIN=${PUBLIC_ORIGIN:-}
PUBLIC_HOST=${PUBLIC_HOST:-}
BASIC_AUTH_USERNAME=${BASIC_AUTH_USERNAME:-fod-admin}

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
require_public_origin
if [[ -z "$PUBLIC_HOST" ]]; then
  PUBLIC_HOST=${PUBLIC_ORIGIN#https://}
  PUBLIC_HOST=${PUBLIC_HOST%%:*}
fi
PUBLIC_URL="$PUBLIC_ORIGIN/fod/"

umask 077
temporary_dir=$(mktemp -d "$SECRETS_DIR/.basic-auth-rotation.XXXXXX")
for secret_name in basic-auth.env basic-auth.hash initial-access.txt fod.netrc; do
  if [[ -f "$SECRETS_DIR/$secret_name" ]]; then
    cp --archive -- "$SECRETS_DIR/$secret_name" "$temporary_dir/$secret_name"
  fi
done

restore_on_error() {
  status=$?
  trap - ERR
  for secret_name in basic-auth.env basic-auth.hash initial-access.txt fod.netrc; do
    if [[ -f "$temporary_dir/$secret_name" ]]; then
      cp --archive -- "$temporary_dir/$secret_name" "$SECRETS_DIR/$secret_name"
    fi
  done
  rm -rf -- "$temporary_dir"
  echo "Credential rotation failed; previous credential files were restored." >&2
  exit "$status"
}
trap restore_on_error ERR

password=$(openssl rand -hex 18)
password_hash=$(printf '%s\n' "$password" \
  | docker exec -i "$CADDY_CONTAINER" caddy hash-password --algorithm bcrypt)
printf 'BASIC_AUTH_USERNAME=%s\n' \
  "$BASIC_AUTH_USERNAME" >"$SECRETS_DIR/basic-auth.env"
printf '%s\n' "$password_hash" >"$SECRETS_DIR/basic-auth.hash"
cat >"$SECRETS_DIR/initial-access.txt" <<EOF
FOD dashboard: $PUBLIC_URL
Username: $BASIC_AUTH_USERNAME
Password: $password

This credential was rotated at $(date -u +%Y-%m-%dT%H:%M:%SZ).
EOF
cat >"$SECRETS_DIR/fod.netrc" <<EOF
machine $PUBLIC_HOST
login $BASIC_AUTH_USERNAME
password $password
EOF
chmod 0600 "$SECRETS_DIR/basic-auth.env" "$SECRETS_DIR/basic-auth.hash" \
  "$SECRETS_DIR/initial-access.txt" "$SECRETS_DIR/fod.netrc"
unset password password_hash

bash "$FOD_ROOT/current/deploy/scripts/caddy-route.sh" install
trap - ERR
rm -rf -- "$temporary_dir"
echo "Basic Auth was rotated. Retrieve it with: sudo cat $SECRETS_DIR/initial-access.txt"
