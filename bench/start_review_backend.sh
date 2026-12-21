#!/usr/bin/env bash
# Start the Alan bench API with Postgres and the synthetic ERP workspace dataset.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
for f in "$HOME/.config/alan-test/bench-review.conf" "$HOME/.config/alan-test/bench-postgres.conf" "$HOME/.config/alan-test/openrouter.conf" "$HOME/.config/alan-test/google-oauth.conf" "$HOME/.config/alan-test/work-recipients.conf"; do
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
if [ "${MSOE_BENCH_EXTERNAL_AI:-on}" = "on" ]; then
  if [ -f ".env" ]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
  fi
  if [ -z "${OPENROUTER_API_KEY:-}" ]; then
    echo "MSOE_BENCH_EXTERNAL_AI=on but OPENROUTER_API_KEY is not configured" >&2
    exit 1
  fi
  export MSOE_LLM_EXTERNAL=on
  export MSOE_INVESTIGATION_PLANNER_MODEL="${MSOE_INVESTIGATION_PLANNER_MODEL:-nvidia/nemotron-3.5-lightning:free}"
else
  export MSOE_LLM_EXTERNAL=off
fi
export MSOE_POLICY_MCP_URL="${MSOE_POLICY_MCP_URL:-http://127.0.0.1:8091}"
export MSOE_POLICY_MCP_TOKEN="${MSOE_POLICY_MCP_TOKEN:-local-bench-policy-mcp-token}"
export MSOE_ALAN_EVENT_WORKER="${MSOE_ALAN_EVENT_WORKER:-on}"
export MSOE_DURABLE_THREADS="${MSOE_DURABLE_THREADS:-on}"
export MSOE_ALAN_DURABLE_WORKER="${MSOE_ALAN_DURABLE_WORKER:-on}"
export MSOE_DURABLE_WORKER_INTERVAL="${MSOE_DURABLE_WORKER_INTERVAL:-300}"
export MSOE_EVENT_WORKER_INTERVAL="${MSOE_EVENT_WORKER_INTERVAL:-300}"
if [ -f "$HOME/.config/alan-test/google-tokens.json" ] && [ -n "${MSOE_GOOGLE_CLIENT_ID:-}" ] && [ -n "${MSOE_GOOGLE_CLIENT_SECRET:-}" ]; then
  _gtoken="$(python3 -m bench.mint_google_token 2>/dev/null || true)"
  if [ -n "$_gtoken" ]; then
    export MSOE_GMAIL_ACCESS_TOKEN="$_gtoken"
    export MSOE_CONNECTOR_GOOGLE_TOKEN="$_gtoken"
  fi
  unset _gtoken
  if _classroom_token="$(MSOE_GOOGLE_TOKEN_LABEL=classroom-teacher python3 -m bench.mint_google_token 2>/dev/null)" &&
    [ -n "$_classroom_token" ]; then
    export MSOE_CONNECTOR_GOOGLE_TOKEN="$_classroom_token"
  fi
  unset _classroom_token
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
