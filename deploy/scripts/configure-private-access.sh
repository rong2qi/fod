#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
SECRETS_DIR="$FOD_ROOT/secrets"
DEPLOY_ENV="$SECRETS_DIR/deploy.env"

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi

install -d -m 0750 "$FOD_ROOT"
install -d -m 0700 "$SECRETS_DIR"
umask 077

if [[ -r "$DEPLOY_ENV" ]]; then
  # Existing values are used only as visible prompt defaults. This file is
  # root-owned and created by this script.
  # shellcheck disable=SC1090
  source "$DEPLOY_ENV"
fi

prompt_value() {
  local variable_name=$1
  local label=$2
  local default_value=$3
  local entered=""
  if [[ -n "$default_value" ]]; then
    read -r -p "$label [$default_value]: " entered
    printf -v "$variable_name" '%s' "${entered:-$default_value}"
  else
    while [[ -z "$entered" ]]; do
      read -r -p "$label: " entered
    done
    printf -v "$variable_name" '%s' "$entered"
  fi
}

prompt_value public_origin "Public HTTPS origin (without /fod)" "${PUBLIC_ORIGIN:-}"
prompt_value caddy_container "Caddy container name" "${CADDY_CONTAINER:-caddy}"
prompt_value caddyfile "Host Caddyfile path" "${CADDYFILE:-/etc/caddy/Caddyfile}"
prompt_value caddy_container_config "Caddyfile path inside the container" \
  "${CADDY_CONTAINER_CONFIG:-/etc/caddy/Caddyfile}"
prompt_value caddy_fallback "Existing fallback reverse-proxy URL" \
  "${CADDY_FALLBACK:-http://127.0.0.1:8081}"
prompt_value basic_auth_username "Dashboard username" "${BASIC_AUTH_USERNAME:-fod-admin}"

if [[ ! "$public_origin" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]]; then
  echo "Public origin must be an HTTPS origin without a path." >&2
  exit 2
fi
if [[ ! "$basic_auth_username" =~ ^[A-Za-z0-9._-]{1,64}$ ]]; then
  echo "Username may contain only letters, digits, dot, underscore and hyphen." >&2
  exit 2
fi
if [[ "$caddy_container" == *$'\n'* || "$caddyfile" == *$'\n'* \
  || "$caddy_container_config" == *$'\n'* || "$caddy_fallback" == *$'\n'* ]]; then
  echo "Deployment values must be single-line strings." >&2
  exit 2
fi

password=""
password_confirmation=""
while :; do
  read -r -s -p "Dashboard password (16-128 non-whitespace characters): " password
  printf '\n'
  read -r -s -p "Confirm dashboard password: " password_confirmation
  printf '\n'
  if [[ "$password" != "$password_confirmation" ]]; then
    echo "Passwords do not match; try again." >&2
    continue
  fi
  if (( ${#password} < 16 || ${#password} > 128 )) \
    || [[ "$password" =~ [[:space:]\\\"] ]]; then
    echo "Password must be 16-128 characters and contain no whitespace, backslash or quote." >&2
    continue
  fi
  break
done
unset password_confirmation

docker inspect "$caddy_container" >/dev/null
password_hash=$(printf '%s\n' "$password" \
  | docker exec -i "$caddy_container" caddy hash-password --algorithm bcrypt)
if [[ ! "$password_hash" =~ ^\$2[a-z]?\$ ]]; then
  unset password password_hash
  echo "Caddy did not return a valid bcrypt hash." >&2
  exit 1
fi

public_host=${public_origin#https://}
public_host=${public_host%%:*}
stage_dir=$(mktemp -d "$SECRETS_DIR/.private-access-stage.XXXXXX")
backup_dir=$(mktemp -d "$SECRETS_DIR/.private-access-backup.XXXXXX")
secret_names=(deploy.env basic-auth.env basic-auth.hash initial-access.txt fod.netrc)
for secret_name in "${secret_names[@]}"; do
  if [[ -f "$SECRETS_DIR/$secret_name" ]]; then
    cp --archive -- "$SECRETS_DIR/$secret_name" "$backup_dir/$secret_name"
  fi
done

restore_on_error() {
  local status=$?
  trap - ERR
  for secret_name in "${secret_names[@]}"; do
    if [[ -f "$backup_dir/$secret_name" ]]; then
      cp --archive -- "$backup_dir/$secret_name" "$SECRETS_DIR/$secret_name"
    else
      rm -f -- "$SECRETS_DIR/$secret_name"
    fi
  done
  rm -rf -- "$stage_dir" "$backup_dir"
  unset password password_hash
  echo "Private access configuration failed; previous files were restored." >&2
  exit "$status"
}
trap restore_on_error ERR

{
  printf 'PUBLIC_ORIGIN=%q\n' "$public_origin"
  printf 'PUBLIC_HOST=%q\n' "$public_host"
  printf 'CADDY_CONTAINER=%q\n' "$caddy_container"
  printf 'CADDYFILE=%q\n' "$caddyfile"
  printf 'CADDY_CONTAINER_CONFIG=%q\n' "$caddy_container_config"
  printf 'CADDY_FALLBACK=%q\n' "$caddy_fallback"
} >"$stage_dir/deploy.env"
printf 'BASIC_AUTH_USERNAME=%s\n' "$basic_auth_username" >"$stage_dir/basic-auth.env"
printf '%s\n' "$password_hash" >"$stage_dir/basic-auth.hash"
cat >"$stage_dir/initial-access.txt" <<EOF
FOD dashboard: $public_origin/fod/
Username: $basic_auth_username
Password: $password

This file is root-only. Do not copy it into the repository or shell history.
EOF
cat >"$stage_dir/fod.netrc" <<EOF
machine $public_host
login $basic_auth_username
password $password
EOF

for secret_name in "${secret_names[@]}"; do
  install -m 0600 "$stage_dir/$secret_name" "$SECRETS_DIR/$secret_name"
done
unset password password_hash

if [[ -x "$FOD_ROOT/current/deploy/scripts/caddy-route.sh" ]]; then
  bash "$FOD_ROOT/current/deploy/scripts/caddy-route.sh" install
fi

trap - ERR
rm -rf -- "$stage_dir" "$backup_dir"
echo "Private dashboard access is configured. Credentials were not printed."
echo "Retrieve them only when needed: sudo cat $SECRETS_DIR/initial-access.txt"
