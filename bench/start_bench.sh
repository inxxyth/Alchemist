#!/usr/bin/env bash
# Bring up the complete local synthetic battle-test bench.
set -Eeuo pipefail
cd "$(dirname "$0")"
bash ./start_postgres.sh
bash ./start_erp.sh
bash ./start_review_backend.sh
bash ./start_policy_mcp.sh
bash ./start_vite.sh
bash ./start_launcher.sh
echo "Bench processes up. Run: bash bench/verify_bench.sh"
