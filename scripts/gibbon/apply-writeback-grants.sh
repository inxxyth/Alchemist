#!/usr/bin/env bash
set -Eeuo pipefail

# Apply the Phase G4 least-privilege Gibbon write account.
# Re-runnable: CREATE USER IF NOT EXISTS + idempotent GRANTs.
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
podman exec -i gibbon_db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" gibbon' \
  < "$here/writeback-grants.sql"
echo "[writeback] grants applied to msoe_write@%"
