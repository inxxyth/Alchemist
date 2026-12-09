#!/usr/bin/env bash
# Local runner for the Neon-provisioned database.
#
# `neon init`/`neon deploy` write DATABASE_URL and DATABASE_URL_UNPOOLED into
# the gitignored .env. The Python app resolves DATABASE_URL in db_config.py.
# This wrapper sources that file without overriding anything the caller
# exported explicitly; production (Render) supplies DATABASE_URL as a real
# environment variable and does not need this script.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  # Export the file's assignments for this process only. Values are never
  # printed; .env is gitignored and must never be committed.
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

: "${DATABASE_URL:?DATABASE_URL is not set; run neon init/deploy first}"

exec python3 main.py
