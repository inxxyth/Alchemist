"""Authenticated client for live battle-test calls against the bench review API."""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime, timezone
from typing import Any

import httpx

API_BASE = os.environ.get("MSOE_BENCH_API_URL", "http://127.0.0.1:8000").rstrip("/")
SESSION_SECRET = os.environ.get("MSOE_SESSION_SECRET", "")

PRINCIPAL = {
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


def signed_assertion(claims: dict[str, Any] | None = None) -> str:
    if not SESSION_SECRET:
        raise SystemExit("MSOE_SESSION_SECRET is required (source bench-review.conf).")
    derived = hmac.new(SESSION_SECRET.encode(), b"host-launch", hashlib.sha256).hexdigest()
    from alan_platform.identity import HmacLaunchAssertionVerifier

    verifier = HmacLaunchAssertionVerifier(
        secret=derived, clock=lambda: datetime.now(timezone.utc)
    )
    return verifier.sign(dict(claims or PRINCIPAL))


def authenticated_client(claims: dict[str, Any] | None = None) -> httpx.Client:
    """Return a signed-in client with the CSRF header already set."""
    client = httpx.Client(base_url=API_BASE, timeout=30.0, follow_redirects=True)
    response = client.post(
        "/api/enterprise/v1/auth/launch", json={"assertion": signed_assertion(claims)}
    )
    if response.status_code != 200:
        client.close()
        raise RuntimeError(f"bench launch failed: {response.status_code}")
    client.headers["X-CSRF-Token"] = client.cookies.get("alan_csrf", "")
    return client


def chat(client: httpx.Client, content: str, *, mode: str = "chat_research") -> dict[str, Any]:
    created = client.post(
        "/api/enterprise/v1/threads",
        json={"mode": mode, "title": content[:120]},
    )
    created.raise_for_status()
    thread_id = created.json()["thread_id"]
    response = client.post(
        f"/api/enterprise/v1/threads/{thread_id}/messages",
        json={"content": content},
    )
    response.raise_for_status()
    return response.json()
