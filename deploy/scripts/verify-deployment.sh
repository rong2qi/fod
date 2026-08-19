#!/usr/bin/env bash
set -Eeuo pipefail

FOD_ROOT=${FOD_ROOT:-/opt/fod}
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=load-deploy-config.sh
source "$SCRIPT_DIR/load-deploy-config.sh"
load_fod_deploy_config
BASELINE_BODY=${1:-}
PUBLIC_ORIGIN=${PUBLIC_ORIGIN:-}
NETRC_FILE="$FOD_ROOT/secrets/fod.netrc"
temporary_dir=$(mktemp -d)

require_public_origin

cleanup() {
  rm -rf -- "$temporary_dir"
}
trap cleanup EXIT

echo "Checking private application health"
curl --fail --silent --show-error --max-time 10 http://127.0.0.1:4321/healthz >"$temporary_dir/health.json"

unauthenticated_status=$(curl --silent --output /dev/null --write-out '%{http_code}' \
  --max-time 10 "$PUBLIC_ORIGIN/fod/")
if [[ "$unauthenticated_status" != 401 ]]; then
  echo "Expected unauthenticated /fod/ to return 401, got $unauthenticated_status" >&2
  exit 1
fi

authenticated_status=$(curl --netrc-file "$NETRC_FILE" --silent --output "$temporary_dir/fod.html" \
  --write-out '%{http_code}' --max-time 15 "$PUBLIC_ORIGIN/fod/")
if [[ "$authenticated_status" != 200 ]]; then
  echo "Expected authenticated /fod/ to return 200, got $authenticated_status" >&2
  exit 1
fi

api_status=$(curl --netrc-file "$NETRC_FILE" --silent --output "$temporary_dir/api-health.json" \
  --write-out '%{http_code}' --max-time 10 "$PUBLIC_ORIGIN/fod/healthz")
if [[ "$api_status" != 200 ]]; then
  echo "Expected authenticated /fod/healthz to return 200, got $api_status" >&2
  exit 1
fi

overview_status=$(curl --netrc-file "$NETRC_FILE" --silent --output "$temporary_dir/overview.json" \
  --write-out '%{http_code}' --max-time 15 "$PUBLIC_ORIGIN/fod/api/v1/dashboard/overview?period=day")
if [[ "$overview_status" != 200 ]]; then
  echo "Expected authenticated dashboard overview API to return 200, got $overview_status" >&2
  exit 1
fi

alerts_status=$(curl --netrc-file "$NETRC_FILE" --silent --output "$temporary_dir/alerts.json" \
  --write-out '%{http_code}' --max-time 15 "$PUBLIC_ORIGIN/fod/api/v1/alerts?page=1&page_size=1")
if [[ "$alerts_status" != 200 ]]; then
  echo "Expected authenticated alerts API to return 200, got $alerts_status" >&2
  exit 1
fi

python3 - "$temporary_dir/overview.json" "$temporary_dir/alerts.json" <<'PY'
import json
import sys
from pathlib import Path

overview = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
alerts = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
if not {"period", "funnel", "metrics"}.issubset(overview):
    raise SystemExit("dashboard overview response is missing required fields")
if not {"items", "total", "page", "page_size"}.issubset(alerts):
    raise SystemExit("alerts response is missing required fields")
PY

root_status=$(curl --silent --show-error --output "$temporary_dir/root.body" \
  --write-out '%{http_code}' --max-time 15 "$PUBLIC_ORIGIN/")
if [[ "$root_status" -lt 200 || "$root_status" -ge 400 ]]; then
  echo "Existing homepage is unhealthy after deployment: HTTP $root_status" >&2
  exit 1
fi

if [[ -n "$BASELINE_BODY" ]]; then
  if [[ ! -f "$BASELINE_BODY" ]]; then
    echo "Baseline file does not exist: $BASELINE_BODY" >&2
    exit 1
  fi
  if ! cmp --silent -- "$BASELINE_BODY" "$temporary_dir/root.body"; then
    echo "Existing homepage response changed after FOD routing; refusing deployment." >&2
    exit 1
  fi
fi

echo "Verification passed: root preserved, TLS trusted, /fod/ protected, UI and core read APIs available"
