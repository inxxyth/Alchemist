"""Verify the full synthetic battle-test bench composition."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

import httpx

from bench.workspace_bridge import build_workspace_dataset
from simulated_erp.generator import SimulationConfig, generate_erp_dataset

ERP_BASE = os.environ.get("MSOE_BENCH_ERP_URL", "http://127.0.0.1:8100").rstrip("/")
API_BASE = os.environ.get("MSOE_BENCH_API_URL", "http://127.0.0.1:8000").rstrip("/")
VITE_URL = os.environ.get("MSOE_BENCH_VITE_URL", "http://127.0.0.1:5173/enterprise-app.html")
LAUNCHER_URL = os.environ.get("MSOE_BENCH_LAUNCHER_URL", "http://127.0.0.1:5199/").rstrip("/")
ERP_KEY = os.environ.get("MSOE_SIM_ERP_KEY_GROUP", "sim-erp-group-read")
PROFILE = os.environ.get("MSOE_BENCH_PROFILE", "standard")
SEED = int(os.environ.get("MSOE_BENCH_SEED", "20261216"))
SESSION_SECRET = os.environ.get("MSOE_SESSION_SECRET", "")


def _check(condition: bool, name: str, detail: str = "") -> bool:
    if condition:
        print(f"PASS {name}" + (f" {detail}" if detail else ""))
        return True
    print(f"FAIL {name}" + (f" {detail}" if detail else ""))
    return False


def _erp_checks() -> tuple[bool, str | None]:
    ok = True
    try:
        health = httpx.get(f"{ERP_BASE}/health", timeout=10.0)
        ok &= _check(health.status_code == 200 and health.json().get("status") == "ok", "erp_health")
    except Exception as exc:
        return False, f"erp_health error={type(exc).__name__}"
    try:
        headers = {"Authorization": f"Bearer {ERP_KEY}"}
        meta = httpx.get(f"{ERP_BASE}/api/v1/meta", headers=headers, timeout=20.0)
        if meta.status_code != 200:
            return False, f"erp_meta status={meta.status_code}"
        data = meta.json()
        expected = 732 if PROFILE == "standard" else 22
        ok &= _check(
            int(data.get("counts", {}).get("students", 0)) == expected,
            "erp_roster_count",
            f"students={data.get('counts', {}).get('students')} expected={expected}",
        )
        ok &= _check(
            data.get("roster_counts", {}).get("syn-school-alpha", 0) > 0
            and data.get("roster_counts", {}).get("syn-school-beta", 0) > 0,
            "erp_school_roster_counts",
            json.dumps(data.get("roster_counts", {}), sort_keys=True),
        )
        page = httpx.get(
            f"{ERP_BASE}/api/v1/students",
            headers=headers,
            params={"limit": 5},
            timeout=20.0,
        )
        if page.status_code != 200:
            return False, f"erp_students_status={page.status_code}"
        body = page.json()
        ok &= _check(
            body.get("count") == 5 and body.get("next_cursor"),
            "erp_students_pagination",
            f"total={body.get('total')}",
        )
        unauth = httpx.get(f"{ERP_BASE}/api/v1/students", timeout=10.0)
        ok &= _check(unauth.status_code == 401, "erp_auth_required")
        write = httpx.post(f"{ERP_BASE}/api/v1/students", headers=headers, json={}, timeout=10.0)
        ok &= _check(
            write.status_code == 405 and write.json().get("error", {}).get("code") == "READ_ONLY_SIMULATION",
            "erp_read_only_guard",
        )
        return ok, None
    except Exception as exc:
        return False, f"erp_meta error={type(exc).__name__}"


def _workspace_bridge_check() -> tuple[bool, str | None]:
    try:
        dataset = build_workspace_dataset(profile=PROFILE, seed=SEED)
        expected = 732 if PROFILE == "standard" else 22
        ok = _check(
            len(dataset.students) == expected and len(dataset.sections) > 0,
            "workspace_bridge_dataset",
            f"students={len(dataset.students)} sections={len(dataset.sections)}",
        )
        return ok, None
    except Exception as exc:
        return False, f"workspace_bridge error={type(exc).__name__}"


def _postgres_checks() -> tuple[bool, str | None]:
    dsn = os.environ.get("MSOE_DATABASE_URL", "").strip()
    if not dsn:
        print("FAIL postgres_configured MSOE_DATABASE_URL is missing")
        return False, "postgres not configured"
    try:
        import psycopg

        with psycopg.connect(dsn, connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.execute(
                    "SELECT count(*) FROM ent_csdm_entity WHERE source_system = 'simulated_erp'"
                )
                total = int(cur.fetchone()[0])
                cur.execute(
                    "SELECT count(*) FROM ent_csdm_entity "
                    "WHERE source_system = 'simulated_erp' AND entity_type = 'Student'"
                )
                students = int(cur.fetchone()[0])
        expected = 732 if PROFILE == "standard" else 22
        ok = _check(students == expected, "postgres_roster_rows", f"students={students} expected={expected}")
        ok &= _check(total > expected, "postgres_csdm_rows", f"total={total}")
        return ok, None
    except Exception as exc:
        print(f"FAIL postgres_connection error={type(exc).__name__}")
        return False, type(exc).__name__


def _launch_headers(client: httpx.Client) -> bool:
    if not SESSION_SECRET:
        print("FAIL review_launch MSOE_SESSION_SECRET missing")
        return False
    derived = hmac.new(SESSION_SECRET.encode(), b"host-launch", hashlib.sha256).hexdigest()
    from alan_platform.identity import HmacLaunchAssertionVerifier

    verifier = HmacLaunchAssertionVerifier(secret=derived, clock=lambda: datetime.now(timezone.utc))
    raw = verifier.sign(
        {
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
    )
    response = client.post(f"{API_BASE}/api/enterprise/v1/auth/launch", json={"assertion": raw})
    return _check(response.status_code == 200, "review_auth_launch", f"status={response.status_code}")


def _review_checks() -> tuple[bool, str | None]:
    ok = True
    try:
        health = httpx.get(f"{API_BASE}/health", timeout=10.0)
        ok &= _check(health.status_code == 200 and health.json().get("status") == "ok", "review_health")
        ready = httpx.get(f"{API_BASE}/ready", timeout=10.0)
        if ready.status_code != 200:
            print(f"FAIL review_ready status={ready.status_code}")
            return False, "ready failed"
        body = ready.json()
        ok &= _check(
            body.get("checks", {}).get("database") == "configured",
            "review_database_configured",
        )
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            ok &= _launch_headers(client)
            whoami = client.get(f"{API_BASE}/api/enterprise/v1/auth/whoami")
            ok &= _check(whoami.status_code == 200, "review_whoami", f"status={whoami.status_code}")
            today = client.get(f"{API_BASE}/api/enterprise/v1/today")
            ok &= _check(today.status_code == 200, "review_today", f"status={today.status_code}")
            csrf = client.cookies.get("alan_csrf", "")
            headers = {"X-CSRF-Token": csrf}
            created = client.post(
                f"{API_BASE}/api/enterprise/v1/threads",
                headers=headers,
                json={"mode": "chat_research", "title": "Bench verification thread"},
            )
            if created.status_code not in (200, 201):
                print(f"FAIL review_thread_create status={created.status_code}")
                return False, "thread create failed"
            thread_id = created.json().get("thread_id")
            response = client.post(
                f"{API_BASE}/api/enterprise/v1/threads/{thread_id}/messages",
                headers=headers,
                json={"content": "What is the current school roster count?"},
            )
            if response.status_code != 200:
                print(f"FAIL review_thread_message status={response.status_code}")
                return False, "thread message failed"
            payload = response.json()
            assistant_text = ""
            messages = (payload.get("thread") or {}).get("messages") or []
            if messages and isinstance(messages[-1], dict):
                assistant_text = str(messages[-1].get("content") or "")
            grounded = (
                payload.get("status") == "ok"
                and any(ch.isdigit() for ch in assistant_text)
                and "NO_EVIDENCE" not in assistant_text
                and (payload.get("refusal") is None)
            )
            ok &= _check(
                grounded,
                "review_workspace_dataset_injected",
                f"status={payload.get('status')} grounded={grounded}",
            )
            threads = client.get(f"{API_BASE}/api/enterprise/v1/threads")
            ok &= _check(threads.status_code == 200, "review_threads_list")
        return ok, None
    except Exception as exc:
        return False, f"review error={type(exc).__name__}"


def _static_checks() -> bool:
    ok = True
    try:
        vite = httpx.get(VITE_URL, timeout=10.0)
        ok &= _check(vite.status_code == 200 and "enterprise" in vite.text.lower(), "vite_app_shell")
    except Exception as exc:
        ok &= _check(False, "vite_app_shell", f"error={type(exc).__name__}")
    try:
        launcher = httpx.get(LAUNCHER_URL, timeout=10.0)
        ok &= _check(
            launcher.status_code == 200 and "alan:host-launch" in launcher.text,
            "launcher_page",
        )
        ok &= _check("enterprise-app.html" in launcher.text, "launcher_targets_production_shell")
    except Exception as exc:
        ok &= _check(False, "launcher_page", f"error={type(exc).__name__}")
    return ok


def _external_provider_info() -> None:
    google_conf = (os.environ.get("MSOE_GOOGLE_CLIENT_ID", "").strip() != "")
    print(f"INFO google_oauth_configured={str(google_conf).lower()}")
    print("INFO microsoft_oauth_configured=false (pending test-tenant credentials)")
    print("INFO whatsapp_configured=false (pending Business Cloud credentials)")


def main() -> int:
    print(f"INFO bench_profile={PROFILE} seed={SEED}")
    ok = True
    for name, check in (
        ("erp", _erp_checks),
        ("workspace_bridge", _workspace_bridge_check),
        ("postgres", _postgres_checks),
        ("review", _review_checks),
    ):
        passed, error = check()
        ok = passed and ok
        if error:
            print(f"FAIL {name} {error}")
    ok = _static_checks() and ok
    _external_provider_info()
    print("BENCH_READY=" + ("true" if ok else "false"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
