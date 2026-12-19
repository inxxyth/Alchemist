#!/usr/bin/env bash
# Run a command with the bench env and external AI explicitly enabled.
# Requires ~/.config/alan-test/openrouter.conf (mode 600) with a key; never
# prints secret values. Keeps offline mode available via bench-review.conf.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf" "$HOME/.config/alan-test/openrouter.conf"; do
  if [ -f "$f" ]; then
    set -a
    # shellcheck disable=SC1090
    source "$f"
    set +a
  fi
done
export MSOE_LLM_EXTERNAL=on
if [ -z "${OPENROUTER_API_KEY:-}" ]; then
  echo "OPENROUTER_API_KEY is not configured; add ~/.config/alan-test/openrouter.conf (mode 600)" >&2
  exit 2
fi
exec "$@"
