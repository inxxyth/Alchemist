#!/usr/bin/env bash
# Restore and verify an encrypted synthetic tenant backup archive.
set -Eeuo pipefail
: "${MSOE_DATABASE_URL:?MSOE_DATABASE_URL is required}"
: "${MSOE_SESSION_SECRET:?MSOE_SESSION_SECRET is required}"
group_id="${1:?group id required}"
school_id="${2:?school id required}"
in_path="${3:?backup path required}"
python3 -m app.backup restore --group-id "$group_id" --school-id "$school_id" --in "$in_path"
