#!/usr/bin/env bash
set -euo pipefail
python -m pip install -r requirements.txt
npm ci --prefix web --include=dev
VITE_ALAN_TEST_PANEL="${ALAN_PANEL_ORIGIN:-https://alan-erp-testing.onrender.com}" npm run build --prefix web
