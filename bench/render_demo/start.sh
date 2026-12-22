#!/usr/bin/env bash
set -euo pipefail
# The public sandbox does not inherit connector credentials or external AI settings.
exec env -i PATH="$PATH" PYTHONUNBUFFERED=1 \
  ALAN_DEMO_ORIGIN="${ALAN_DEMO_ORIGIN:-https://alan-by-alchemist.onrender.com}" \
  ALAN_PANEL_ORIGIN="${ALAN_PANEL_ORIGIN:-https://alan-erp-testing.onrender.com}" \
  python -m uvicorn bench.render_demo.workspace:app --host 0.0.0.0 --port "${PORT:-10000}"
