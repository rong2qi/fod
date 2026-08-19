#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
CURRENT_LINK="$FOD_ROOT/current"
RELEASES_DIR="$FOD_ROOT/releases"
SECRETS_DIR="$FOD_ROOT/secrets"
ENV_FILE="$SECRETS_DIR/fod.env"

current=""
current_tag=""
target=""
target_tag=""
old_previous_release=""
had_previous_release=0
rollback_started=0
target_stack_started=0
target_route_installed=0

compose_for() {
  local release=$1
  local image_tag=$2
  shift 2
  FOD_IMAGE_TAG="$image_tag" FOD_ENV_FILE="$ENV_FILE" FOD_DATA_DIR="$FOD_ROOT/data" \
    docker compose --project-name fod --env-file "$ENV_FILE" \
    --file "$release/docker-compose.yml" "$@"
}

switch_current_link() {
  local destination=$1
  local temporary_link="$CURRENT_LINK.rollback.$$"
  rm -f -- "$temporary_link"
  ln -s "$destination" "$temporary_link"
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

restore_original_on_error() {
  local status=$?
  if [[ $# -gt 0 ]]; then
    status=$1
  fi
  trap - ERR
  set +e
  echo "Rollback target failed; restoring the original release and containers." >&2

  if [[ "$rollback_started" -eq 1 ]]; then
    if ! switch_current_link "$current"; then
      echo "CRITICAL: original current symlink could not be restored: $current" >&2
    fi
    restore_previous_pointer

    if [[ "$target_stack_started" -eq 1 ]]; then
      if ! bring_up_release "$current" "$current_tag"; then
        echo "CRITICAL: original FOD containers could not be restored automatically." >&2
      fi
    fi

    if [[ "$target_route_installed" -eq 1 ]]; then
      bash "$current/deploy/scripts/caddy-route.sh" install || \
        echo "CRITICAL: original FOD route could not be reinstalled." >&2
      bash "$current/deploy/scripts/verify-deployment.sh" || \
        echo "CRITICAL: restored original release failed public verification." >&2
    fi
  fi

  exit "$status"
}

main() {
  local requested_release=${1:-}

  if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
    echo "Run this script as root." >&2
    exit 1
  fi
  if [[ ! -L "$CURRENT_LINK" ]]; then
    echo "No current FOD release was found." >&2
    exit 1
  fi

  if [[ -n "$requested_release" ]]; then
    if [[ ! "$requested_release" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]]; then
      echo "Invalid release id: $requested_release" >&2
      exit 2
    fi
    target="$RELEASES_DIR/$requested_release"
  else
    target=$(cat "$SECRETS_DIR/previous-release" 2>/dev/null || true)
  fi

  if [[ -z "$target" || ! -d "$target" || ! -f "$target/docker-compose.yml" ]]; then
    echo "No valid previous release was found. Use disable-fod.sh for a pre-FOD rollback." >&2
    exit 1
  fi
  target=$(realpath -- "$target")
  case "$target" in
    "$RELEASES_DIR"/*) ;;
    *) echo "Rollback target is outside $RELEASES_DIR; refusing: $target" >&2; exit 1 ;;
  esac

  current=$(realpath -- "$CURRENT_LINK")
  case "$current" in
    "$RELEASES_DIR"/*) ;;
    *) echo "Current release is outside $RELEASES_DIR; refusing: $current" >&2; exit 1 ;;
  esac
  if [[ "$target" == "$current" ]]; then
    echo "Rollback target is already current: $target" >&2
    exit 1
  fi

  current_tag=$(basename -- "$current")
  target_tag=$(basename -- "$target")
  if [[ -f "$SECRETS_DIR/previous-release" ]]; then
    had_previous_release=1
    old_previous_release=$(cat "$SECRETS_DIR/previous-release")
  fi

  echo "Creating a PostgreSQL backup before switching application releases."
  FOD_ROOT="$FOD_ROOT" bash "$current/deploy/scripts/backup-postgres.sh"

  # Build the target before current changes. Database schema is never migrated
  # downward; the target release must be compatible with the current schema.
  compose_for "$target" "$target_tag" config --quiet
  compose_for "$target" "$target_tag" build fod-app

  trap restore_original_on_error ERR
  switch_current_link "$target"
  rollback_started=1

  target_stack_started=1
  compose_for "$target" "$target_tag" up --detach --no-build
  wait_for_app "$target" "$target_tag" "Rollback target $target_tag"

  bash "$target/deploy/scripts/caddy-route.sh" install
  target_route_installed=1
  bash "$target/deploy/scripts/verify-deployment.sh"

  printf '%s\n' "$current" >"$SECRETS_DIR/previous-release"
  chmod 0600 "$SECRETS_DIR/previous-release"
  trap - ERR
  echo "Rolled back to release $target_tag; database schema, data and backups were preserved."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
