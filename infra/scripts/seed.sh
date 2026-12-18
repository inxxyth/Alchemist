#!/usr/bin/env bash
# Seed deterministic synthetic demo data into PostgreSQL (no real PII).
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
python3 -m app.seed --database-url "$MSOE_DATABASE_URL" "$@"
