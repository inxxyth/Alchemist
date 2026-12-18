#!/usr/bin/env bash
# Run a command with a fresh Google access token in env (token is never printed).
set -Eeuo pipefail
for f in "$HOME/.config/alan-test/google-oauth.conf" "$HOME/.config/alan-test/bench-review.conf"; do
  [ -f "$f" ] && { set -a; source "$f"; set +a; }
done
token="$(python3 - <<'PY'
import json, os
from pathlib import Path
import httpx
conf = Path.home() / ".config" / "alan-test" / "google-tokens.json"
label = os.environ.get("MSOE_GOOGLE_TOKEN_LABEL", "default")
entry = json.loads(conf.read_text(encoding="utf-8")).get(label, {})
refresh = str(entry.get("refresh_token", ""))
client_id = os.environ.get("MSOE_GOOGLE_CLIENT_ID", "")
client_secret = os.environ.get("MSOE_GOOGLE_CLIENT_SECRET", "")
if not (refresh and client_id and client_secret):
    raise SystemExit("Google OAuth token/config missing")
r = httpx.post(
    "https://oauth2.googleapis.com/token",
    data={"client_id": client_id, "client_secret": client_secret,
          "refresh_token": refresh, "grant_type": "refresh_token"},
    timeout=20.0,
)
r.raise_for_status()
print(r.json()["access_token"])
PY
)"
if [ -z "$token" ]; then
  echo "Could not mint a Google access token" >&2
  exit 1
fi
exec env MSOE_GMAIL_ACCESS_TOKEN="$token" MSOE_CONNECTOR_GOOGLE_TOKEN="$token" "$@"
