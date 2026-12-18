#!/usr/bin/env bash
# Start the signed host-launch wrapper on http://127.0.0.1:5199/.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf"; do
  [ -f "$f" ] && { set -a; source "$f"; set +a; }
done
runtime="${HOME}/.cache/alan-bench"
mkdir -p "$runtime"
if [ -f "$runtime/launcher.pid" ] && kill -0 "$(cat "$runtime/launcher.pid")" 2>/dev/null && curl -fsS http://127.0.0.1:5199/ >/dev/null 2>&1; then
  echo "Launcher already running (pid $(cat "$runtime/launcher.pid"))"
  exit 0
fi
if curl -fsS http://127.0.0.1:5199/ >/dev/null 2>&1; then
  echo "port 5199 is in use by an untracked process; stop it first" >&2
  exit 1
fi
nohup python3 -m bench.review_launcher >"$runtime/launcher.log" 2>&1 &
echo $! >"$runtime/launcher.pid"
for _ in $(seq 1 40); do
  kill -0 "$(cat "$runtime/launcher.pid")" 2>/dev/null || { echo "Launcher process exited; see $runtime/launcher.log" >&2; exit 1; }
  curl -fsS http://127.0.0.1:5199/ >/dev/null 2>&1 && { echo "Launcher started on :5199"; exit 0; }
  sleep 0.25
done
echo "Launcher failed to start; see $runtime/launcher.log" >&2
exit 1
