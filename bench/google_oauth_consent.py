#!/usr/bin/env python3
"""Generate Google OAuth consent URL / exchange code for Classroom write scopes.

Never prints client secrets, tokens or email addresses. Usage:
  python3 -m bench.google_oauth_consent --url
  python3 -m bench.google_oauth_consent --exchange <auth_code>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

import httpx

SCOPES = (
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/classroom.courses",
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.rosters.readonly",
    "https://www.googleapis.com/auth/classroom.profile.emails",
    "https://www.googleapis.com/auth/classroom.announcements",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.students",
    "https://www.googleapis.com/auth/classroom.coursework.me",
)


def _conf() -> dict[str, str]:
    values: dict[str, str] = {}
    for key in ("MSOE_GOOGLE_CLIENT_ID", "MSOE_GOOGLE_CLIENT_SECRET", "MSOE_GOOGLE_REDIRECT_URI"):
        if os.environ.get(key):
            values[key] = os.environ[key]
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", action="store_true")
    parser.add_argument("--exchange", metavar="CODE")
    parser.add_argument("--label", default=os.environ.get("MSOE_GOOGLE_TOKEN_LABEL", "default"))
    args = parser.parse_args()
    conf = _conf()
    client_id = conf.get("MSOE_GOOGLE_CLIENT_ID", "")
    redirect = conf.get("MSOE_GOOGLE_REDIRECT_URI", "")
    if not client_id or not redirect:
        print("Google OAuth config missing (MSOE_GOOGLE_CLIENT_ID / MSOE_GOOGLE_REDIRECT_URI)", file=sys.stderr)
        return 2
    if args.url or not args.exchange:
        params = {
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
        }
        print("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))
        return 0
    client_secret = conf.get("MSOE_GOOGLE_CLIENT_SECRET", "")
    if not client_secret:
        print("Google OAuth client secret missing", file=sys.stderr)
        return 2
    response = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": args.exchange,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
        },
        timeout=20.0,
    )
    if response.status_code != 200:
        print(f"Token exchange failed with HTTP {response.status_code}", file=sys.stderr)
        return 1
    payload = response.json()
    refresh = str(payload.get("refresh_token", ""))
    if not refresh:
        print("No refresh_token returned; re-run consent with prompt=consent", file=sys.stderr)
        return 1
    path = Path.home() / ".config" / "alan-test" / "google-tokens.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    entry = dict(existing.get(args.label, {}))
    entry["refresh_token"] = refresh
    if payload.get("scope"):
        entry["scopes"] = str(payload["scope"]).split()
    existing[args.label] = entry
    path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    os.chmod(path, 0o600)
    print(f"Updated Google refresh token label={args.label} scopes={len(entry.get('scopes', []))} (values not printed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
