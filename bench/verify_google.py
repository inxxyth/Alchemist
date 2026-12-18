"""Verify the Google OAuth connection without printing secrets or tokens."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

TOKEN_FILE = Path(
    os.environ.get(
        "MSOE_GOOGLE_TOKEN_FILE",
        str(Path.home() / ".config" / "alan-test" / "google-tokens.json"),
    )
)
LABEL = os.environ.get("MSOE_GOOGLE_TOKEN_LABEL", "default")


def main() -> int:
    failures: list[str] = []
    client_id = os.environ.get("MSOE_GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("MSOE_GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret or "REPLACE_WITH" in client_id or "REPLACE_WITH" in client_secret:
        print("FAIL google_oauth_config missing_or_placeholder")
        return 1
    if not TOKEN_FILE.is_file():
        print(f"FAIL google_token_file missing path={TOKEN_FILE}")
        return 1
    mode = TOKEN_FILE.stat().st_mode & 0o777
    print(f"INFO google_token_file_present=true mode={oct(mode)}")
    try:
        tokens = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        entry = tokens.get(LABEL, {})
        refresh_token = str(entry.get("refresh_token", ""))
    except (OSError, json.JSONDecodeError):
        print("FAIL google_token_file unreadable_or_malformed")
        return 1
    if not refresh_token:
        print(f"FAIL google_refresh_token missing label={LABEL}")
        return 1
    try:
        response = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=20.0,
        )
    except httpx.HTTPError as exc:
        print(f"FAIL google_token_refresh network_error={type(exc).__name__}")
        return 1
    if response.status_code != 200:
        print(f"FAIL google_token_refresh status={response.status_code}")
        return 1
    body = response.json()
    access_token = str(body.get("access_token", ""))
    if not access_token:
        print("FAIL google_token_refresh missing_access_token")
        return 1
    print(f"PASS google_token_refresh scope_count={len(str(body.get('scope', '')).split())}")
    headers = {"Authorization": f"Bearer {access_token}"}

    try:
        userinfo = httpx.get(
            "https://openidconnect.googleapis.com/v1/userinfo", headers=headers, timeout=20.0
        )
        if userinfo.status_code == 200:
            email = str(userinfo.json().get("email", ""))
            local, _, domain = email.partition("@")
            masked = f"{local[:1]}***@{domain}" if email else "(unknown)"
            print(f"PASS google_userinfo account={masked}")
        else:
            failures.append(f"google_userinfo status={userinfo.status_code}")
    except httpx.HTTPError as exc:
        failures.append(f"google_userinfo network_error={type(exc).__name__}")

    try:
        gmail = httpx.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
            headers=headers,
            timeout=20.0,
        )
        if gmail.status_code == 200:
            payload = gmail.json()
            print(
                "PASS gmail_api messages_total="
                f"{payload.get('messagesTotal')} threads_total={payload.get('threadsTotal')}"
            )
        else:
            failures.append(f"gmail_api status={gmail.status_code}")
    except httpx.HTTPError as exc:
        failures.append(f"gmail_api network_error={type(exc).__name__}")

    try:
        classroom = httpx.get(
            "https://classroom.googleapis.com/v1/courses",
            headers=headers,
            params={"courseStates": "ACTIVE", "pageSize": 50},
            timeout=20.0,
        )
        if classroom.status_code == 200:
            courses = classroom.json().get("courses", [])
            print(f"PASS classroom_api active_courses={len(courses)}")
            if len(courses) == 0:
                print(
                    "WARN classroom_roster_ready=false reason=no_active_course "
                    "(create a test class/students in the connected Google account)"
                )
        else:
            failures.append(f"classroom_api status={classroom.status_code}")
    except httpx.HTTPError as exc:
        failures.append(f"classroom_api network_error={type(exc).__name__}")

    for failure in failures:
        print(f"FAIL {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
