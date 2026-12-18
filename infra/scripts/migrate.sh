#!/usr/bin/env bash
# Apply additive, idempotent migrations. Requires MSOE_DATABASE_URL.
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
python3 -m app.migrate
