#!/usr/bin/env bash
# Bring up the local synthetic demo: migrate, seed, run one offline worker cycle.
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
: "${MSOE_SESSION_SECRET:?MSOE_SESSION_SECRET is required}"
bash "$(dirname "$0")/migrate.sh"
bash "$(dirname "$0")/seed.sh"
bash "$(dirname "$0")/worker.sh" 1
echo "Synthetic demo database is ready. Start the API with: MSOE_LLM_EXTERNAL=off python3 -m app"
