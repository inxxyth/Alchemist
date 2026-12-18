#!/usr/bin/env bash
# Run one bounded durable worker cycle in offline mode.
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
MSOE_LLM_EXTERNAL=off python3 -m app.worker --max-iterations "${1:-1}" --offline
