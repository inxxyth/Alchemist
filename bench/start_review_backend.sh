#!/usr/bin/env bash
# Start the Alan bench API with Postgres and the synthetic ERP workspace dataset.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf" "$HOME/.config/alan-test/openrouter.conf"; do
  # openrouter.conf is optional and sourced last so a bench operator can enable
  # external AI with free defaults (OPENROUTER_API_KEY, MSOE_LLM_EXTERNAL=on)
  # without editing the repo or printing secrets.
  [ -f "$f" ] && { set -a; source "$f"; set +a; }
done
runtime="${HOME}/.cache/alan-bench"
mkdir -p "$runtime"
if [ -f "$runtime/review-backend.pid" ] && kill -0 "$(cat "$runtime/review-backend.pid")" 2>/dev/null && curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
  echo "Review backend already running (pid $(cat "$runtime/review-backend.pid"))"
  exit 0
fi
if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
  echo "port 8000 is in use by an untracked process; stop it first" >&2
  exit 1
fi
nohup python3 -m bench.review_backend >"$runtime/review-backend.log" 2>&1 &
echo $! >"$runtime/review-backend.pid"
for _ in $(seq 1 80); do
  kill -0 "$(cat "$runtime/review-backend.pid")" 2>/dev/null || { echo "Review backend process exited; see $runtime/review-backend.log" >&2; exit 1; }
  curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1 && { echo "Review backend started on :8000"; exit 0; }
  sleep 0.25
done
echo "Review backend failed to start; see $runtime/review-backend.log" >&2
exit 1
