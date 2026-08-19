#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
CURRENT="$FOD_ROOT/current"
ENV_FILE="$FOD_ROOT/secrets/fod.env"
include_db=0

if [[ ${1:-} == "--include-db" ]]; then
  include_db=1
elif [[ $# -gt 0 ]]; then
  echo "Usage: $0 [--include-db]" >&2
  exit 2
fi
if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
if [[ ! -L "$CURRENT" || ! -f "$CURRENT/docker-compose.yml" || ! -f "$ENV_FILE" ]]; then
  echo "A deployed FOD release and environment file are required." >&2
  exit 1
fi

image_tag=$(basename -- "$(realpath -- "$CURRENT")")
compose_current() {
  FOD_IMAGE_TAG="$image_tag" FOD_ENV_FILE="$ENV_FILE" FOD_DATA_DIR="$FOD_ROOT/data" \
    docker compose --project-name fod --env-file "$ENV_FILE" --file "$CURRENT/docker-compose.yml" "$@"
}

wait_for_service_health() {
  local service=$1
  local attempts=${2:-60}
  local container_id=""
  local state=""
  for attempt in $(seq 1 "$attempts"); do
    container_id=$(compose_current ps --quiet "$service")
    if [[ -n "$container_id" ]]; then
      state=$(docker inspect --format \
        '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
        "$container_id" 2>/dev/null || true)
      [[ "$state" == healthy || "$state" == running ]] && return 0
    fi
    sleep 2
  done
  echo "Service $service did not recover; last state: ${state:-missing}" >&2
  compose_current ps >&2 || true
  return 1
}

echo "Verifying the release before restart testing."
bash "$CURRENT/deploy/scripts/verify-deployment.sh"

if [[ "$include_db" -eq 1 ]]; then
  echo "Restarting PostgreSQL and waiting for its healthcheck."
  compose_current restart fod-db
  wait_for_service_health fod-db 60
fi

echo "Restarting the API container and waiting for database-backed health."
compose_current restart fod-app
wait_for_service_health fod-app 60

echo "Restarting the Worker and waiting for a fresh successful-cycle heartbeat."
compose_current restart fod-worker
wait_for_service_health fod-worker 90

bash "$CURRENT/deploy/scripts/verify-deployment.sh"
echo "Container restart recovery passed for release $image_tag."
