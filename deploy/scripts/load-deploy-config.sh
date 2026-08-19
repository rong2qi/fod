#!/usr/bin/env bash

load_fod_deploy_config() {
  local config_file=${FOD_DEPLOY_CONFIG:-${FOD_ROOT:-/opt/fod}/secrets/deploy.env}
  if [[ -r "$config_file" ]]; then
    # The file is created root-owned with mode 0600 by
    # configure-private-access.sh and contains deployment metadata, not the
    # plaintext login password.
    # shellcheck disable=SC1090
    set -a
    source "$config_file"
    set +a
  fi
}

require_public_origin() {
  if [[ -z ${PUBLIC_ORIGIN:-} ]]; then
    echo "PUBLIC_ORIGIN is not configured. Run configure-private-access.sh first." >&2
    return 1
  fi
  if [[ ! "$PUBLIC_ORIGIN" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]]; then
    echo "PUBLIC_ORIGIN must be an HTTPS origin without a path." >&2
    return 1
  fi
}
