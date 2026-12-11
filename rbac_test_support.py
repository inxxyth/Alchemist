"""Shared signed browser-session helper for permission-aware tests.

A2 made scopes authoritative, so a service API key is no longer a superuser.
Tests that exercise approval/sinker/domain flows must authenticate as a real
role instead.  This helper issues the same short-lived signed session the host
launch endpoint would, without needing a live HTTP server.
"""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET",
                      "rbac-test-session-secret-0123456789")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET",
                      "rbac-test-session-secret-0123456789")

import auth_gibbon


def session_headers(role: str, school_id: str, *,
                    person_id: str | None = None) -> dict[str, str]:
    """Return ``Authorization: Bearer`` headers for a signed browser session."""
    import main as main_module

    person = str(person_id or f"pytest-{role}-{uuid.uuid4().hex[:10]}")
    token = auth_gibbon.issue_session({
        "person_id": person,
        "role": role,
        "role_source": "host",
        "host_role": role,
        "school_id": str(school_id),
    }, main_module.HOST_ADAPTER.signing_secret())
    return {"Authorization": f"Bearer {token}"}


__all__ = ["session_headers"]
