"""Dev-only signed launcher for the production Alan shell on the bench."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from alan_platform.identity import HmacLaunchAssertionVerifier

PORT = int(os.environ.get("MSOE_BENCH_LAUNCHER_PORT", "5199"))
SESSION_SECRET = os.environ.get("MSOE_SESSION_SECRET", "").strip()
APP_URL = os.environ.get("MSOE_BENCH_APP_URL", "http://127.0.0.1:5173/enterprise-app.html")
APP_ORIGIN = os.environ.get("MSOE_BENCH_APP_ORIGIN", "http://127.0.0.1:5173")


def _signed_assertion() -> str:
    if not SESSION_SECRET:
        raise SystemExit("MSOE_SESSION_SECRET is required for the bench launcher.")
    derived = hmac.new(SESSION_SECRET.encode(), b"host-launch", hashlib.sha256).hexdigest()
    verifier = HmacLaunchAssertionVerifier(
        secret=derived, clock=lambda: datetime.now(timezone.utc)
    )
    payload = {
        "provider": "host-embed",
        "subject_id": "syn-subject-review-principal",
        "actor_id": "syn-actor-review-principal",
        "group_id": "syn-group-001",
        "school_id": "syn-school-alpha",
        "role_ids": ["principal", "it_admin"],
        "scopes": ["school:syn-school-alpha"],
        "mfa_verified": True,
        "locale": "en",
        "timezone": "Asia/Dubai",
    }
    return verifier.sign(payload)


def _page() -> str:
    assertion_json = json.dumps(_signed_assertion())
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Alan — synthetic battle-test bench</title>
  <style>
    html, body {{ margin: 0; height: 100%; background: #0f172a; font-family: system-ui, sans-serif; }}
    iframe {{ width: 100%; height: 100%; border: 0; display: block; }}
  </style>
  <script>
    window.__alanAssertion = {assertion_json};
    window.__alanSent = false;
    window.__alanLaunch = function () {{
      if (window.__alanSent) return;
      window.__alanSent = true;
      setTimeout(function () {{
        var frame = document.getElementById("alan-app");
        if (!frame || !frame.contentWindow) return;
        frame.contentWindow.postMessage(
          {{ type: "alan:host-launch", assertion: window.__alanAssertion }},
          {json.dumps(APP_ORIGIN)}
        );
      }}, 900);
    }};
  </script>
</head>
<body>
  <iframe id="alan-app" src="{APP_URL}" title="Alan production workspace" onload="window.__alanLaunch()"></iframe>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = _page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        print("launcher:", fmt % args, flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
