#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=load-deploy-config.sh
source "$SCRIPT_DIR/load-deploy-config.sh"
load_fod_deploy_config
RELEASES_DIR="$FOD_ROOT/releases"
CURRENT_LINK="$FOD_ROOT/current"
SECRETS_DIR="$FOD_ROOT/secrets"
ENV_FILE="$SECRETS_DIR/fod.env"
PUBLIC_ORIGIN=${PUBLIC_ORIGIN:-}

SOURCE_DIR=""
RELEASE_ID=""
release_dir=""
old_release=""
old_previous_release=""
had_previous_release=0
current_switched=0
new_stack_started=0
caddy_installed=0
backup_timer_touched=0

compose_for() {
  local release=$1
  local image_tag=$2
  shift 2
  FOD_IMAGE_TAG="$image_tag" FOD_ENV_FILE="$ENV_FILE" FOD_DATA_DIR="$FOD_ROOT/data" \
    docker compose --project-name fod --env-file "$ENV_FILE" \
    --file "$release/docker-compose.yml" "$@"
}

switch_current_link() {
  local target=$1
  local temporary_link="$CURRENT_LINK.next.$$"
  rm -f -- "$temporary_link"
  ln -s "$target" "$temporary_link"
  mv -Tf "$temporary_link" "$CURRENT_LINK"
}

wait_for_app() {
  local release=$1
  local image_tag=$2
  local description=$3
  for attempt in $(seq 1 60); do
    if curl --fail --silent --max-time 3 http://127.0.0.1:4321/healthz >/dev/null; then
      return 0
    fi
    if [[ "$attempt" -eq 60 ]]; then
      echo "$description did not become healthy within 120 seconds." >&2
      compose_for "$release" "$image_tag" ps >&2 || true
      return 1
    fi
    sleep 2
  done
}

restore_previous_pointer() {
  if [[ "$had_previous_release" -eq 1 ]]; then
    printf '%s\n' "$old_previous_release" >"$SECRETS_DIR/previous-release"
    chmod 0600 "$SECRETS_DIR/previous-release"
  else
    rm -f -- "$SECRETS_DIR/previous-release"
  fi
}

bring_up_release() {
  local release=$1
  local image_tag=$2
  if ! compose_for "$release" "$image_tag" up --detach --no-build; then
    echo "Cached image fod-app:$image_tag was unavailable; rebuilding the preserved release." >&2
    compose_for "$release" "$image_tag" build fod-app || return 1
    compose_for "$release" "$image_tag" up --detach || return 1
  fi
  wait_for_app "$release" "$image_tag" "Restored release $image_tag"
}

rollback_on_error() {
  local status=$?
  if [[ $# -gt 0 ]]; then
    status=$1
  fi
  trap - ERR
  set +e
  echo "Deployment failed; starting non-destructive rollback." >&2

  if [[ -n "$old_release" && -d "$old_release" ]]; then
    if [[ "$current_switched" -eq 1 ]]; then
      if ! switch_current_link "$old_release"; then
        echo "CRITICAL: could not restore the previous current symlink: $old_release" >&2
      fi
      restore_previous_pointer
    fi

    if [[ "$new_stack_started" -eq 1 ]]; then
      old_tag=$(basename -- "$old_release")
      if ! bring_up_release "$old_release" "$old_tag"; then
        echo "CRITICAL: previous FOD containers could not be restored automatically." >&2
      fi
    fi

    # An update keeps the pre-existing FOD route. If this release had already
    # reinstalled it, reinstall from the restored release and verify it again.
    if [[ "$caddy_installed" -eq 1 ]]; then
      bash "$old_release/deploy/scripts/caddy-route.sh" install || \
        echo "CRITICAL: previous FOD route could not be reinstalled." >&2
      bash "$old_release/deploy/scripts/verify-deployment.sh" || \
        echo "CRITICAL: restored FOD release failed public verification." >&2
    fi
  else
    # A failed first release must remove only the route it introduced. Data,
    # backups, secrets and the failed immutable release remain recoverable.
    if [[ "$caddy_installed" -eq 1 && -f "$release_dir/deploy/scripts/caddy-route.sh" ]]; then
      bash "$release_dir/deploy/scripts/caddy-route.sh" remove || \
        echo "CRITICAL: first-release FOD route could not be removed." >&2
    fi
    if [[ "$new_stack_started" -eq 1 && -f "$release_dir/docker-compose.yml" ]]; then
      compose_for "$release_dir" "$RELEASE_ID" down || \
        echo "CRITICAL: failed first-release containers could not be stopped." >&2
    fi
    if [[ "$current_switched" -eq 1 ]]; then
      resolved_current=$(realpath -- "$CURRENT_LINK" 2>/dev/null || true)
      if [[ "$resolved_current" == "$release_dir" ]]; then
        rm -f -- "$CURRENT_LINK"
      fi
      restore_previous_pointer
    fi
    if [[ "$backup_timer_touched" -eq 1 ]]; then
      systemctl disable --now fod-postgres-backup.timer >/dev/null 2>&1 || true
    fi
  fi

  exit "$status"
}

main() {
  SOURCE_DIR=${1:-$(pwd -P)}
  RELEASE_ID=${2:-$(date -u +%Y%m%dT%H%M%SZ)}

  if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    echo "Run this script as root." >&2
    exit 1
  fi
  require_public_origin
  if [[ ! "$RELEASE_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]]; then
    echo "Invalid release id: $RELEASE_ID" >&2
    exit 2
  fi

  SOURCE_DIR=$(realpath -- "$SOURCE_DIR")
  for required in docker-compose.yml deploy/Dockerfile backend/requirements.txt backend/app frontend; do
    if [[ ! -e "$SOURCE_DIR/$required" ]]; then
      echo "Release source is missing: $required" >&2
      exit 1
    fi
  done

  bash "$SOURCE_DIR/deploy/scripts/prepare-host.sh"

  release_dir="$RELEASES_DIR/$RELEASE_ID"
  if [[ -e "$release_dir" ]]; then
    echo "Release already exists: $release_dir" >&2
    exit 1
  fi

  if [[ -L "$CURRENT_LINK" ]]; then
    old_release=$(realpath -- "$CURRENT_LINK")
    case "$old_release" in
      "$RELEASES_DIR"/*) ;;
      *) echo "Current release is outside $RELEASES_DIR; refusing: $old_release" >&2; exit 1 ;;
    esac
  fi
  if [[ -f "$SECRETS_DIR/previous-release" ]]; then
    had_previous_release=1
    old_previous_release=$(cat "$SECRETS_DIR/previous-release")
  fi

  # Register the recovery trap before creating a release or changing current.
  trap rollback_on_error ERR

  baseline_body="$FOD_ROOT/backups/homepage.$RELEASE_ID.before.body"
  baseline_status=$(curl --silent --show-error --output "$baseline_body" \
    --write-out '%{http_code}' --max-time 15 "$PUBLIC_ORIGIN/")
  chmod 0600 "$baseline_body"
  printf 'captured_at=%s\nhttp_status=%s\nsha256=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$baseline_status" "$(sha256sum "$baseline_body" | awk '{print $1}')" \
    >"$baseline_body.meta"
  chmod 0600 "$baseline_body.meta"
  if [[ "$baseline_status" -lt 200 || "$baseline_status" -ge 400 ]]; then
    echo "Existing homepage is unhealthy before deployment: HTTP $baseline_status" >&2
    return 1
  fi

  install -d -m 0750 "$release_dir"
  tar --exclude=.git --exclude=.env --exclude='.env.*' --exclude=.venv \
    --exclude='**/__pycache__' --exclude=.pytest_cache --exclude=node_modules \
    --exclude=test-results --exclude=playwright-report -C "$SOURCE_DIR" -cf - . \
    | tar -C "$release_dir" -xf -
  chown -R root:root "$release_dir"
  chmod -R go-w "$release_dir"

  # Validate and build before current is changed. An update also takes a
  # verified logical backup immediately before the new Alembic migration runs.
  compose_for "$release_dir" "$RELEASE_ID" config --quiet
  compose_for "$release_dir" "$RELEASE_ID" build --pull fod-app
  if [[ -n "$old_release" ]]; then
    echo "Creating the pre-migration PostgreSQL backup for release $RELEASE_ID"
    FOD_ROOT="$FOD_ROOT" bash "$release_dir/deploy/scripts/backup-postgres.sh"
  else
    echo "First release has no existing FOD database; pre-migration backup skipped."
  fi

  switch_current_link "$release_dir"
  current_switched=1
  printf '%s\n' "$old_release" >"$SECRETS_DIR/previous-release"
  chmod 0600 "$SECRETS_DIR/previous-release"

  new_stack_started=1
  compose_for "$release_dir" "$RELEASE_ID" up --detach
  wait_for_app "$release_dir" "$RELEASE_ID" "FOD app"

  bash "$release_dir/deploy/scripts/caddy-route.sh" install
  caddy_installed=1
  bash "$release_dir/deploy/scripts/verify-deployment.sh" "$baseline_body"

  backup_timer_touched=1
  install -m 0644 "$release_dir/deploy/systemd/fod-postgres-backup.service" /etc/systemd/system/fod-postgres-backup.service
  install -m 0644 "$release_dir/deploy/systemd/fod-postgres-backup.timer" /etc/systemd/system/fod-postgres-backup.timer
  systemctl daemon-reload
  systemctl enable --now fod-postgres-backup.timer

  trap - ERR
  echo "FOD release $RELEASE_ID is live at $PUBLIC_ORIGIN/fod/"
  echo "Retrieve the initial access credential with: sudo cat $SECRETS_DIR/initial-access.txt"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
