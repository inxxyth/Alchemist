#!/usr/bin/env python3
"""Print a fresh Google access token (for command substitution only; never log)."""
from __future__ import annotations
import json, os
from pathlib import Path
import httpx

entry = json.loads((Path.home() / ".config/alan-test/google-tokens.json").read_text()).get(os.environ.get("MSOE_GOOGLE_TOKEN_LABEL", "default"), {})
response = httpx.post(
    "https://oauth2.googleapis.com/token",
    data={
        "client_id": os.environ.get("MSOE_GOOGLE_CLIENT_ID", ""),
        "client_secret": os.environ.get("MSOE_GOOGLE_CLIENT_SECRET", ""),
        "refresh_token": entry.get("refresh_token", ""),
        "grant_type": "refresh_token",
    },
    timeout=20.0,
)
print(response.json().get("access_token", "") if response.status_code == 200 else "")
