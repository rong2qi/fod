#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
BACKUP_DIR="$FOD_ROOT/backups/postgres"
CURRENT="$FOD_ROOT/current"
ENV_FILE="$FOD_ROOT/secrets/fod.env"
archive=${1:-}

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
if [[ -z "$archive" ]]; then
  echo "Usage: $0 /opt/fod/backups/postgres/fod_<timestamp>.dump" >&2
  exit 2
fi

archive=$(realpath -- "$archive")
case "$archive" in
  "$BACKUP_DIR"/fod_*.dump) ;;
  *) echo "Backup archive is outside the managed directory: $archive" >&2; exit 1 ;;
esac
checksum_file="$archive.sha256"
if [[ ! -s "$archive" || ! -s "$checksum_file" ]]; then
  echo "Backup archive or checksum is missing: $archive" >&2
  exit 1
fi

expected=$(awk 'NR == 1 {print $1}' "$checksum_file")
actual=$(sha256sum "$archive" | awk '{print $1}')
if [[ ! "$expected" =~ ^[[:xdigit:]]{64}$ || "$actual" != "$expected" ]]; then
  echo "Backup checksum validation failed: $archive" >&2
  exit 1
fi
if [[ ! -L "$CURRENT" || ! -f "$CURRENT/docker-compose.yml" ]]; then
  echo "A running FOD release is required for the pg_restore parser." >&2
  exit 1
fi

image_tag=$(basename -- "$(realpath -- "$CURRENT")")
if ! FOD_IMAGE_TAG="$image_tag" FOD_ENV_FILE="$ENV_FILE" FOD_DATA_DIR="$FOD_ROOT/data" \
  docker compose --project-name fod --env-file "$ENV_FILE" --file "$CURRENT/docker-compose.yml" \
  exec -T fod-db pg_restore --list <"$archive" >/dev/null; then
  echo "pg_restore rejected the backup archive: $archive" >&2
  exit 1
fi

echo "Backup checksum and PostgreSQL archive structure are valid: $archive"
