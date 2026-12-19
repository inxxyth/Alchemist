#!/usr/bin/env bash
# Start the live UAE Policy MCP server on 127.0.0.1:8091 (official source fetch).
set -Eeuo pipefail
cd "$(dirname "$0")/.."
runtime="${HOME}/.cache/alan-bench"
mkdir -p "$runtime"
if [ -f "$runtime/policy-mcp.pid" ] && kill -0 "$(cat "$runtime/policy-mcp.pid")" 2>/dev/null && curl -fsS http://127.0.0.1:8091/health >/dev/null 2>&1; then
  echo "Policy MCP already running (pid $(cat "$runtime/policy-mcp.pid"))"
  exit 0
fi
export MSOE_POLICY_MCP_HOST=127.0.0.1
export MSOE_POLICY_MCP_PORT=8091
export MSOE_POLICY_MCP_TOKEN="${MSOE_POLICY_MCP_TOKEN:-local-bench-policy-mcp-token}"
nohup python3 -m bench.policy_mcp_server >"$runtime/policy-mcp.log" 2>&1 &
echo $! >"$runtime/policy-mcp.pid"
for _ in $(seq 1 40); do
  kill -0 "$(cat "$runtime/policy-mcp.pid")" 2>/dev/null || { echo "Policy MCP exited; see $runtime/policy-mcp.log" >&2; exit 1; }
  curl -fsS http://127.0.0.1:8091/health >/dev/null 2>&1 && { echo "Policy MCP started on :8091"; exit 0; }
  sleep 0.2
done
echo "Policy MCP failed to start" >&2
exit 1
