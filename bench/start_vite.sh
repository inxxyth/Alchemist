#!/usr/bin/env bash
# Start Vite dev server for the production shell on http://127.0.0.1:5173.
set -Eeuo pipefail
cd "$(dirname "$0")/../web"
runtime="${HOME}/.cache/alan-bench"
mkdir -p "$runtime"
if [ -f "$runtime/vite.pid" ] && kill -0 "$(cat "$runtime/vite.pid")" 2>/dev/null && curl -fsS http://127.0.0.1:5173/enterprise-app.html >/dev/null 2>&1; then
  echo "Vite already running (pid $(cat "$runtime/vite.pid"))"
  exit 0
fi
if curl -fsS http://127.0.0.1:5173/enterprise-app.html >/dev/null 2>&1; then
  echo "port 5173 is in use by an untracked process; stop it first" >&2
  exit 1
fi
nohup npx vite --host 127.0.0.1 --port 5173 >"$runtime/vite.log" 2>&1 &
echo $! >"$runtime/vite.pid"
for _ in $(seq 1 80); do
  kill -0 "$(cat "$runtime/vite.pid")" 2>/dev/null || { echo "Vite process exited; see $runtime/vite.log" >&2; exit 1; }
  curl -fsS http://127.0.0.1:5173/enterprise-app.html >/dev/null 2>&1 && { echo "Vite started on :5173"; exit 0; }
  sleep 0.25
done
echo "Vite failed to start; see $runtime/vite.log" >&2
exit 1
