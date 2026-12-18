#!/usr/bin/env bash
# Verify the full synthetic battle-test bench (no secrets printed).
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf" "$HOME/.config/alan-test/google-oauth.conf"; do
  if [ -f "$f" ]; then
    set -a
    # shellcheck disable=SC1090
    source "$f"
    set +a
  fi
done
export MSOE_BENCH_PROFILE="${MSOE_BENCH_PROFILE:-standard}"
export MSOE_BENCH_SEED="${MSOE_BENCH_SEED:-20261216}"
status=0
echo "== Google connection =="
python3 -m bench.verify_google || status=1
echo "== Bench composition =="
python3 -m bench.verify_bench || status=1
exit "$status"
