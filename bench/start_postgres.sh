#!/usr/bin/env bash
# Start the persistent local synthetic bench PostgreSQL 16 container and seed it.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf"; do
  [ -f "$f" ] && { set -a; source "$f"; set +a; }
done
: "${POSTGRES_PASSWORD:?missing POSTGRES_PASSWORD in ~/.config/alan-test/bench-postgres.conf}"
: "${MSOE_DATABASE_URL:?missing MSOE_DATABASE_URL in ~/.config/alan-test/bench-postgres.conf}"
name="alan-bench-pg"
if ! podman ps -a --format '{{.Names}}' | grep -qx "$name"; then
  podman run -d --name "$name" --pull=never \
    -p 127.0.0.1:55432:5432 \
    -e POSTGRES_DB="${POSTGRES_DB:-alan_bench}" \
    -e POSTGRES_USER="${POSTGRES_USER:-postgres}" \
    -e POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
    postgres:16 >/dev/null
elif ! podman ps --format '{{.Names}}' | grep -qx "$name"; then
  podman start "$name" >/dev/null
fi
for _ in $(seq 1 80); do
  if python3 - <<'PYCHECK' >/dev/null 2>&1
import os, psycopg
with psycopg.connect(os.environ["MSOE_DATABASE_URL"], connect_timeout=2) as c:
    c.execute("SELECT 1")
PYCHECK
  then
    ready=1
    break
  fi
  sleep 0.5
done
[ "${ready:-0}" = 1 ] || { echo "PostgreSQL container did not become ready"; exit 1; }
python3 -m app.migrate >/dev/null
python3 -m bench.seed_postgres --profile "${MSOE_BENCH_PROFILE:-standard}" --seed "${MSOE_BENCH_SEED:-20261216}"
