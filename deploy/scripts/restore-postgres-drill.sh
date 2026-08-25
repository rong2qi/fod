#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
BACKUP_DIR="$FOD_ROOT/backups/postgres"
RESTORE_IMAGE=${RESTORE_IMAGE:-postgres:16-alpine}
DRILL_TMPFS_SIZE=${DRILL_TMPFS_SIZE:-2g}
EXPECTED_ALEMBIC_REVISION=${EXPECTED_ALEMBIC_REVISION:-20260824_0003}
# These are synthetic, non-customer markers from the transitional fixture. A
# formal-data drill must supply an equally non-production validation triple;
# it must not disable these checks.
RESTORE_SENTINEL_EVENT_ID=${RESTORE_SENTINEL_EVENT_ID:-focus-0-scan}
RESTORE_SENTINEL_ALERT_DEDUPE_KEY=${RESTORE_SENTINEL_ALERT_DEDUPE_KEY:-seed:cus_history_001:payment_failed}
RESTORE_SENTINEL_FOLLOWUP_ACTOR=${RESTORE_SENTINEL_FOLLOWUP_ACTOR:-seed}

restore_validation_query() {
  cat <<'SQL'
SELECT
  (SELECT version_num FROM alembic_version LIMIT 1),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'project_groups'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'customer_events'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'customer_alerts'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'followup_records'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'metric_snapshots'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'audit_logs'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'organizations'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'users'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'memberships'),
  (SELECT (count(*) = 1)::int FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'alembic_version'),
  (SELECT count(*) FROM project_groups),
  (SELECT count(*) FROM customer_events),
  (SELECT count(*) FROM customer_alerts),
  (SELECT count(*) FROM followup_records),
  (SELECT count(*) FROM metric_snapshots),
  (SELECT count(*) FROM customer_events WHERE event_id = :'restore_sentinel_event_id'),
  (SELECT count(*) FROM customer_alerts WHERE dedupe_key = :'restore_sentinel_alert_dedupe_key'),
  (SELECT count(*) FROM followup_records WHERE actor = :'restore_sentinel_followup_actor'),
  (SELECT count(*) FROM followup_records AS followup
     INNER JOIN customer_alerts AS alert ON alert.id = followup.alert_id
     WHERE followup.actor = :'restore_sentinel_followup_actor'
       AND alert.dedupe_key = :'restore_sentinel_alert_dedupe_key');
SQL
}

collect_restore_validation_record() {
  local container=$1
  docker exec "$container" psql --username postgres --dbname fod_restore \
    -v ON_ERROR_STOP=1 -AtF $'\t' \
    -v "restore_sentinel_event_id=$RESTORE_SENTINEL_EVENT_ID" \
    -v "restore_sentinel_alert_dedupe_key=$RESTORE_SENTINEL_ALERT_DEDUPE_KEY" \
    -v "restore_sentinel_followup_actor=$RESTORE_SENTINEL_FOLLOWUP_ACTOR" \
    --command "$(restore_validation_query)"
}

validate_restore_validation_record() {
  local expected_revision=$1
  local record=$2
  local -a fields
  local index
  local -a table_names=(
    project_groups customer_events customer_alerts followup_records metric_snapshots
    audit_logs organizations users memberships alembic_version
  )

  if [[ $(printf '%s\n' "$record" | awk 'NF {count++} END {print count + 0}') -ne 1 ]]; then
    echo "Restore validation returned an invalid number of records." >&2
    return 1
  fi
  IFS=$'\t' read -r -a fields <<<"$record"
  if [[ ${#fields[@]} -ne 20 ]]; then
    echo "Restore validation returned an unexpected field count." >&2
    return 1
  fi
  if [[ "${fields[0]}" != "$expected_revision" ]]; then
    echo "Restore revision mismatch: expected=$expected_revision actual=${fields[0]}" >&2
    return 1
  fi
  for index in "${!table_names[@]}"; do
    if [[ "${fields[index + 1]}" != 1 ]]; then
      echo "Restore required table is missing: ${table_names[index]}" >&2
      return 1
    fi
  done
  for index in 11 12 13 14 15; do
    if [[ ! "${fields[index]}" =~ ^[0-9]+$ ]]; then
      echo "Restore row count is invalid: ${fields[index]}" >&2
      return 1
    fi
  done
  for index in 16 17 18 19; do
    if [[ "${fields[index]}" != 1 ]]; then
      echo "Restore synthetic sentinel validation failed at field $index." >&2
      return 1
    fi
  done
}

verify_restored_application() {
  local container=$1
  local expected_revision=$2
  local record
  record=$(collect_restore_validation_record "$container")
  validate_restore_validation_record "$expected_revision" "$record"
  printf 'Isolated restore drill passed: alembic_revision=%s validation=application-schema-and-synthetic-sentinels\n' \
    "$expected_revision"
}

main() {
  local archive=${1:-}
  local checksum_file expected actual container password attempt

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

  # The drill has no host port, no network and no persistent volume. Its
  # database exists only in tmpfs and is destroyed by the EXIT trap.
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
  verify_restored_application "$container" "$EXPECTED_ALEMBIC_REVISION"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
