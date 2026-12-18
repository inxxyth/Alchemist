#!/usr/bin/env bash
# Reset mutable synthetic demo rows and re-seed. Never touches other tenants,
# never deletes the append-only audit log and never runs destructive DDL.
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
python3 -m app.seed --database-url "$MSOE_DATABASE_URL" --reset
