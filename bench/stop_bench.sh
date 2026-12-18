#!/usr/bin/env bash
# Stop local bench app processes (and optionally PostgreSQL with --postgres).
set -Eeuo pipefail
runtime="${HOME}/.cache/alan-bench"
for name in launcher review-backend vite erp; do
  pidfile="$runtime/${name}.pid"
  if [ -f "$pidfile" ]; then
    pid="$(cat "$pidfile")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      echo "stopped $name pid $pid"
    fi
    rm -f "$pidfile"
  fi
done
if [ "${1:-}" = "--postgres" ]; then
  podman stop alan-bench-pg >/dev/null 2>&1 || true
  echo "stopped postgres container alan-bench-pg"
fi
