#!/usr/bin/env bash
# Start the simulated school ERP on http://127.0.0.1:8100.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf"; do
  [ -f "$f" ] && { set -a; source "$f"; set +a; }
done
runtime="${HOME}/.cache/alan-bench"
mkdir -p "$runtime"
if [ -f "$runtime/erp.pid" ] && kill -0 "$(cat "$runtime/erp.pid")" 2>/dev/null && curl -fsS http://127.0.0.1:8100/health >/dev/null 2>&1; then
  echo "ERP already running (pid $(cat "$runtime/erp.pid"))"
  exit 0
fi
if curl -fsS http://127.0.0.1:8100/health >/dev/null 2>&1; then
  echo "port 8100 is in use by an untracked process; stop it first" >&2
  exit 1
fi
nohup python3 -m simulated_erp serve --host 127.0.0.1 --port 8100 --profile "${MSOE_BENCH_PROFILE:-standard}" --seed "${MSOE_BENCH_SEED:-20261216}" \
  >"$runtime/erp.log" 2>&1 &
echo $! >"$runtime/erp.pid"
for _ in $(seq 1 80); do
  kill -0 "$(cat "$runtime/erp.pid")" 2>/dev/null || { echo "ERP process exited; see $runtime/erp.log" >&2; exit 1; }
  curl -fsS http://127.0.0.1:8100/health >/dev/null 2>&1 && { echo "ERP started on :8100"; exit 0; }
  sleep 0.25
done
echo "ERP failed to start; see $runtime/erp.log" >&2
exit 1
