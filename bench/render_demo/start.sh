#!/usr/bin/env bash
set -euo pipefail
# Pass only the model credential. Connector credentials and worker settings stay outside the sandbox.
exec env -i PATH="$PATH" PYTHONUNBUFFERED=1 \
  OPENROUTER_API_KEY="${OPENROUTER_API_KEY:-}" \
  MSOE_LLM_EXTERNAL="${ALAN_DEMO_AI_PLANNING:-off}" \
  MSOE_INVESTIGATION_PLANNER_MODEL="nvidia/nemotron-3.5-lightning:free" \
  ALAN_DEMO_ORIGIN="${ALAN_DEMO_ORIGIN:-https://alan-by-alchemist.onrender.com}" \
  ALAN_PANEL_ORIGIN="${ALAN_PANEL_ORIGIN:-https://alan-erp-testing.onrender.com}" \
  python -m uvicorn bench.render_demo.workspace:app --host 0.0.0.0 --port "${PORT:-10000}"
