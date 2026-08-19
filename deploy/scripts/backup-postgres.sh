#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
CURRENT="$FOD_ROOT/current"
BACKUP_DIR="$FOD_ROOT/backups/postgres"
ENV_FILE="$FOD_ROOT/secrets/fod.env"
COMPOSE_FILE="$CURRENT/docker-compose.yml"
IMAGE_TAG=""

compose_current() {
  FOD_IMAGE_TAG="$IMAGE_TAG" FOD_ENV_FILE="$ENV_FILE" FOD_DATA_DIR="$FOD_ROOT/data" \
    docker compose --project-name fod --env-file "$ENV_FILE" --file "$COMPOSE_FILE" "$@"
}

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
if [[ ! -f "$COMPOSE_FILE" || ! -f "$ENV_FILE" ]]; then
  echo "FOD release or environment file is missing." >&2
  exit 1
fi
IMAGE_TAG=$(basename -- "$(realpath -- "$CURRENT")")

resolved_backup_dir=$(realpath -m -- "$BACKUP_DIR")
if [[ "$resolved_backup_dir" != "$FOD_ROOT/backups/postgres" ]]; then
  echo "Unexpected backup target; refusing to continue: $resolved_backup_dir" >&2
  exit 1
fi

install -d -m 0700 "$BACKUP_DIR"
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
temporary="$BACKUP_DIR/.fod_$timestamp.dump.partial"
destination="$BACKUP_DIR/fod_$timestamp.dump"

cleanup() {
  rm -f -- "$temporary"
}
trap cleanup EXIT

compose_current exec -T fod-db sh -ec \
  'pg_dump --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" --format=custom --compress=6 --no-owner --no-acl' \
  >"$temporary"

if [[ ! -s "$temporary" ]]; then
  echo "PostgreSQL backup is empty; refusing to publish it." >&2
  exit 1
fi

# A non-empty file is not sufficient: make pg_restore parse the archive before
# it is published or allowed to age out an older known-good backup.
if ! compose_current exec -T fod-db pg_restore --list <"$temporary" >/dev/null; then
  echo "PostgreSQL backup archive validation failed; refusing to publish it." >&2
  exit 1
fi

mv -- "$temporary" "$destination"
chmod 0600 "$destination"
sha256sum "$destination" >"$destination.sha256"
chmod 0600 "$destination.sha256"

find "$BACKUP_DIR" -maxdepth 1 -type f -name 'fod_*.dump' -mtime +6 -delete
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'fod_*.dump.sha256' -mtime +6 -delete

trap - EXIT
echo "PostgreSQL backup completed: $destination"
