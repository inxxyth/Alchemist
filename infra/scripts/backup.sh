#!/usr/bin/env bash
# Encrypted synthetic tenant backup drill.
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
: "${MSOE_SESSION_SECRET:?MSOE_SESSION_SECRET is required}"
group_id="${1:?group id required}"
school_id="${2:?school id required}"
out="${3:-/tmp/opencode/alan-tenant-backup.json}"
mkdir -p "$(dirname "$out")"
python3 -m app.backup export --group-id "$group_id" --school-id "$school_id" --out "$out"
echo "backup written to $out"
