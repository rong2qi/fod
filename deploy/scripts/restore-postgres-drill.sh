#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
BACKUP_DIR="$FOD_ROOT/backups/postgres"
RESTORE_IMAGE=${RESTORE_IMAGE:-postgres:16-alpine}
DRILL_TMPFS_SIZE=${DRILL_TMPFS_SIZE:-2g}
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

container="fod-restore-drill-$(date -u +%Y%m%dT%H%M%SZ)-$$"
password=$(openssl rand -hex 24)
cleanup() {
  docker rm --force "$container" >/dev/null 2>&1 || true
  unset password
}
trap cleanup EXIT

# The drill has no host port, no network and no persistent volume. Its database
# exists only in tmpfs and is destroyed by the EXIT trap.
docker run --detach --rm --name "$container" --network none \
  --tmpfs "/var/lib/postgresql/data:rw,nosuid,size=$DRILL_TMPFS_SIZE" \
  --env POSTGRES_PASSWORD="$password" --env POSTGRES_DB=fod_restore \
  "$RESTORE_IMAGE" >/dev/null

for attempt in $(seq 1 60); do
  if docker exec "$container" pg_isready --username postgres --dbname fod_restore >/dev/null 2>&1; then
    break
  fi
  [[ "$attempt" -lt 60 ]] || { echo "Isolated PostgreSQL did not become ready." >&2; exit 1; }
  sleep 1
done

docker exec -i "$container" pg_restore --username postgres --dbname fod_restore \
  --no-owner --no-acl --exit-on-error <"$archive"

table_count=$(docker exec "$container" psql --username postgres --dbname fod_restore \
  --tuples-only --no-align --command \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';")
schema_version=$(docker exec "$container" psql --username postgres --dbname fod_restore \
  --tuples-only --no-align --command "SELECT version_num FROM alembic_version LIMIT 1;")
if [[ ! "$table_count" =~ ^[0-9]+$ || "$table_count" -lt 1 || -z "$schema_version" ]]; then
  echo "Restore completed but expected application schema was not found." >&2
  exit 1
fi

echo "Isolated restore drill passed: tables=$table_count alembic_revision=$schema_version"
