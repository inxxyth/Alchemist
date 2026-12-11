"""G3 SSO tests — pure signatures plus FastAPI auth middleware.

Run: python3 test_gibbon_sso.py
Integration (requires live Gibbon + API): python3 test_gibbon_sso.py --integration
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

os.environ.setdefault("MSOE_API_KEYS", "default:demo-api-key-2026")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET", "msoe-gibbon-hmac-2026-dev")
os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET", "msoe-synthetic-hmac-2026-dev")

import auth_gibbon  # noqa: E402  (env must be set first)

ROOT = Path(__file__).resolve().parent
BASE = os.environ.get("MSOE_TEST_BASE", "http://127.0.0.1:8000")


def _api_key() -> str:
    entry = os.environ["MSOE_API_KEYS"].split(",")[0]
    return entry.split(":", 1)[1].strip()


def _call(
    method: str,
    path: str,
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict]:
    body = None if payload is None else json.dumps(payload).encode()
    request_headers = {"Connection": "close", **(headers or {})}
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        BASE + path, data=body, headers=request_headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read().decode()
            try:
                parsed = json.loads(raw or "{}")
            except ValueError:
                parsed = {"raw": raw[:300]}
            return (
                response.status,
                {key.lower(): value for key, value in response.headers.items()},
                parsed,
            )
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        try:
            parsed = json.loads(raw or "{}")
        except ValueError:
            parsed = {"raw": raw[:300]}
        return (
            error.code,
            {key.lower(): value for key, value in error.headers.items()},
            parsed,
        )


def assertion(*, secret: str | None = None, **overrides: object) -> str:
    payload = {
        "person_id": "0000000001",
        "role": "teacher",
        "school_id": "default",
        "ts": int(time.time()),
        "nonce": "nonce-%d" % time.time_ns(),
    }
    payload.update(overrides)
    return auth_gibbon.sign_payload(
        payload, secret or os.environ["MSOE_GIBBON_SHARED_SECRET"]
    )


class AssertionTests(unittest.TestCase):
    def setUp(self) -> None:
        auth_gibbon.reset_replay_cache()

    def test_roundtrip(self) -> None:
        token = assertion()
        claims = auth_gibbon.verify_assertion(token)
        self.assertEqual(claims["person_id"], "0000000001")
        self.assertEqual(claims["role"], "teacher")

    def test_tampered_signature_rejected(self) -> None:
        token = assertion()
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_assertion(token[:-2] + ("AA" if token[-2:] != "AA" else "BB"))

    def test_bad_secret_rejected(self) -> None:
        token = auth_gibbon.sign_payload(
            {"person_id": "1", "role": "teacher", "school_id": "default",
             "ts": int(time.time()), "nonce": "n-bad-secret"},
            "wrong-secret",
        )
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_assertion(token)

    def test_expired_assertion_rejected(self) -> None:
        token = assertion(ts=int(time.time()) - 600)
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_assertion(token)

    def test_future_assertion_rejected(self) -> None:
        token = assertion(ts=int(time.time()) + 600)
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_assertion(token)

    def test_replay_rejected(self) -> None:
        token = assertion(nonce="replay-once")
        auth_gibbon.verify_assertion(token)
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_assertion(token)

    def test_service_role_keeps_its_full_permission_set(self) -> None:
        # `/api/v1/auth/session` issues role="service"; normalize_role used to
        # fall through to the teacher default, hiding executive/approvals pages
        # from a local service-key session.
        self.assertEqual(auth_gibbon.normalize_role("service"), "service")
        self.assertEqual(
            set(auth_gibbon.permissions_for_role("service")),
            set(auth_gibbon.ALL_PERMISSIONS),
        )

    def test_missing_claim_rejected(self) -> None:
        token = auth_gibbon.sign_payload(
            {"person_id": "1", "role": "teacher", "school_id": "default",
             "ts": int(time.time())},
            os.environ["MSOE_GIBBON_SHARED_SECRET"],
        )
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_assertion(token)


class SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        auth_gibbon.reset_replay_cache()

    def test_session_roundtrip(self) -> None:
        claims = auth_gibbon.verify_assertion(assertion(role="admin"))
        token = auth_gibbon.issue_session(claims)
        session = auth_gibbon.verify_session(token)
        self.assertEqual(session["role"], "admin")
        self.assertEqual(session["typ"], "session")
        self.assertGreater(session["exp"], int(time.time()))

    def test_expired_session_rejected(self) -> None:
        claims = auth_gibbon.verify_assertion(assertion())
        token = auth_gibbon.issue_session(claims, ttl_s=-1)
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_session(token)

    def test_assertion_cannot_be_used_as_session(self) -> None:
        token = assertion()
        with self.assertRaises(auth_gibbon.AuthError):
            auth_gibbon.verify_session(token)

    def test_teacher_permissions_exclude_compliance_and_executive(self) -> None:
        perms = auth_gibbon.permissions_for_role("teacher")
        self.assertIn("dashboard", perms)
        self.assertNotIn("compliance", perms)
        self.assertNotIn("executive", perms)

    def test_admin_has_every_permission(self) -> None:
        self.assertEqual(
            set(auth_gibbon.permissions_for_role("admin")),
            set(auth_gibbon.ALL_PERMISSIONS),
        )

    def test_unknown_role_falls_back_to_guest(self) -> None:
        # docs/RBAC-PLAN.md §2/§3: an unmapped role is least privilege, never
        # the teacher default and never admin.
        self.assertEqual(
            auth_gibbon.permissions_for_role("superuser"),
            ("chat",),
        )
        self.assertEqual(auth_gibbon.normalize_role("superuser"), "guest")


class MiddlewareTests(unittest.TestCase):
    """Live API tests.  Start the stack first; no DB import in this process."""

    def setUp(self) -> None:
        auth_gibbon.reset_replay_cache()

    def api_secret(self) -> str:
        """Sign with the host the API is actually configured for (Q-HOST)."""
        status, _headers, host = _call("GET", "/api/v1/host")
        self.assertEqual(status, 200, host)
        env_name = (
            "MSOE_SYNTHETIC_SHARED_SECRET"
            if host.get("adapter") == "synthetic"
            else "MSOE_GIBBON_SHARED_SECRET"
        )
        return os.environ[env_name]

    def exchange(self, role: str, nonce: str) -> dict:
        token = assertion(
            role=role, nonce=f"{nonce}-{time.time_ns()}-{os.urandom(4).hex()}",
            secret=self.api_secret(),
        )
        status, _headers, body = _call("POST", "/api/v1/auth/gibbon", {"assertion": token})
        self.assertEqual(status, 200, body)
        return body

    def test_health_is_public(self) -> None:
        status, _headers, body = _call("GET", "/health")
        self.assertEqual(status, 200, body)

    def test_me_requires_auth(self) -> None:
        status, _headers, _body = _call("GET", "/api/v1/me")
        self.assertEqual(status, 401)

    def test_api_key_still_works(self) -> None:
        status, _headers, body = _call(
            "GET", "/api/v1/me", headers={"X-API-Key": _api_key()}
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["user"]["role"], "service")

    def test_bearer_session_me(self) -> None:
        auth = self.exchange("teacher", "middleware-teacher-1")
        status, _headers, body = _call(
            "GET", "/api/v1/me",
            headers={"Authorization": "Bearer " + auth["token"]},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["user"]["role"], "teacher")
        self.assertIn("dashboard", body["permissions"])
        self.assertNotIn("compliance", body["permissions"])

    def test_cookie_session_me(self) -> None:
        auth = self.exchange("principal", "middleware-principal-1")
        status, _headers, body = _call(
            "GET", "/api/v1/me",
            headers={"Cookie": "msoe_session=" + auth["token"]},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["user"]["role"], "principal")

    def test_teacher_denied_compliance(self) -> None:
        auth = self.exchange("teacher", "middleware-teacher-2")
        status, _headers, _body = _call(
            "POST", "/api/v1/audit/compliance", {"school_id": "default"},
            headers={"Authorization": "Bearer " + auth["token"]},
        )
        self.assertEqual(status, 403)

    def test_teacher_denied_executive(self) -> None:
        auth = self.exchange("teacher", "middleware-teacher-3")
        status, _headers, _body = _call(
            "POST", "/api/v1/executive/query",
            {"query": "Which grade has the largest attendance gap this term?"},
            headers={"Authorization": "Bearer " + auth["token"]},
        )
        self.assertEqual(status, 403)

    def test_auth_exchange_issues_session(self) -> None:
        body = self.exchange("compliance", "middleware-exchange-1")
        self.assertTrue(body["token"])
        self.assertEqual(body["user"]["role"], "compliance")
        session = auth_gibbon.verify_session(body["token"], self.api_secret())
        self.assertEqual(session["person_id"], "0000000001")
        self.assertEqual(session["typ"], "session")

    def test_exchange_sets_httponly_cookie(self) -> None:
        token = assertion(
            role="admin", nonce=f"middleware-cookie-{time.time_ns()}",
            secret=self.api_secret(),
        )
        status, headers, _body = _call(
            "POST", "/api/v1/auth/gibbon", {"assertion": token}
        )
        self.assertEqual(status, 200)
        cookie = headers.get("set-cookie", "")
        self.assertIn("msoe_session=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=lax", cookie)

    def test_replayed_exchange_rejected(self) -> None:
        token = assertion(
            nonce=f"middleware-replay-{time.time_ns()}",
            secret=self.api_secret(),
        )
        first_status, _headers, _body = _call(
            "POST", "/api/v1/auth/gibbon", {"assertion": token}
        )
        self.assertEqual(first_status, 200)
        second_status, _headers, _body = _call(
            "POST", "/api/v1/auth/gibbon", {"assertion": token}
        )
        self.assertEqual(second_status, 401)

    def test_frame_ancestors_and_no_x_frame_options(self) -> None:
        status, headers, _body = _call("GET", "/app/")
        self.assertEqual(status, 200)
        csp = headers.get("content-security-policy", "")
        self.assertIn("frame-ancestors", csp)
        # Day 18: the list follows the active host manifest (the synthetic
        # profile frames from :8000, the Gibbon profile from :8080); the
        # MSOE_FRAME_ANCESTORS override still wins when an operator sets it.
        self.assertRegex(csp, r"http://127\.0\.0\.1:(8000|8080)")
        self.assertNotIn("*", csp)
        self.assertNotIn("x-frame-options", headers)

    def test_cors_is_restricted_to_the_gibbon_origin(self) -> None:
        allowed = "http://127.0.0.1:8080"
        status, headers, _body = _call(
            "OPTIONS",
            "/api/v1/me",
            headers={
                "Origin": allowed,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        self.assertIn(status, (200, 204))
        self.assertEqual(headers.get("access-control-allow-origin"), allowed)
        _status, headers, _body = _call(
            "OPTIONS",
            "/api/v1/me",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertNotEqual(headers.get("access-control-allow-origin"), "*")
        self.assertNotEqual(headers.get("access-control-allow-origin"), "http://evil.example")


class NoBrowserSecretTests(unittest.TestCase):
    def test_sources_do_not_persist_secrets(self) -> None:
        offenders: list[str] = []
        for path in (ROOT / "web" / "src").rglob("*"):
            if not path.is_file() or path.suffix not in {".ts", ".tsx", ".css", ".html"}:
                continue
            text = path.read_text(encoding="utf-8")
            for needle in ("localStorage", "sessionStorage", "demo-api-key-2026", "msoe.apiKey"):
                if needle in text:
                    offenders.append(f"{path.relative_to(ROOT)}: {needle}")
        self.assertEqual(offenders, [])

    def test_built_bundle_has_no_api_key_or_storage(self) -> None:
        assets = ROOT / "web" / "dist" / "assets"
        if not assets.is_dir():
            self.fail("web/dist/assets missing; run `npm --prefix web run build` first")
        offenders: list[str] = []
        for path in assets.glob("*.js"):
            text = path.read_text(encoding="utf-8")
            for needle in ("demo-api-key-2026", "msoe.apiKey", "localStorage", "sessionStorage"):
                if needle in text:
                    offenders.append(f"{path.name}: {needle}")
        self.assertEqual(offenders, [])

    def test_php_page_renders_no_api_key(self) -> None:
        module = ROOT / "gibbon" / "modules" / "MSOE Dashboard"
        page = (module / "msoeDashboard.php").read_text(encoding="utf-8")
        helpers = (module / "moduleFunctions.php").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"MSOE_API_KEY", page))
        self.assertNotIn("demo-api-key-2026", page)
        self.assertIn("gibbon=", helpers)
        self.assertNotIn("msoeGetSharedSecret()", page)


def _integration() -> int:
    """Live login → dashboard iframe assertion → API session → /me."""
    import http.cookiejar
    import json
    import urllib.parse
    import urllib.request

    gibbon_base = os.environ.get("GIBBON_BASE", "http://127.0.0.1:8080")
    api_base = os.environ.get("MSOE_API_BASE", "http://127.0.0.1:8000")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    html = opener.open(gibbon_base + "/login.php", timeout=30).read().decode("utf-8", "replace")
    hidden = {}
    for tag in re.findall(r"<input\b[^>]*>", html, re.I):
        if not re.search(r'type=["\']hidden["\']', tag, re.I):
            continue
        name = re.search(r'name=["\']([^"\']+)["\']', tag, re.I)
        value = re.search(r'value=["\']([^"\']*)["\']', tag, re.I)
        if name:
            hidden[name.group(1)] = value.group(1) if value else ""
    body = urllib.parse.urlencode({
        "username": "msoe_admin",
        "password": "msoe_admin_2026",
        "loginFormSubmitted": "Y",
        **hidden,
    }).encode()
    opener.open(
        urllib.request.Request(
            gibbon_base + "/login.php", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        ),
        timeout=30,
    ).read()
    q = urllib.parse.quote("/modules/MSOE Dashboard/msoeDashboard.php", safe="")
    page = opener.open(gibbon_base + "/index.php?q=" + q, timeout=30).read().decode("utf-8", "replace")
    match = re.search(r"<iframe[^>]+src=[\"']([^\"']*#gibbon=([^\"'&]+))", page, re.I)
    if not match:
        print("FAIL: dashboard iframe with signed assertion not found")
        return 1
    assertion_token = urllib.parse.unquote(match.group(2))
    request = urllib.request.Request(
        api_base + "/api/v1/auth/gibbon",
        data=json.dumps({"assertion": assertion_token}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        exchange = json.loads(response.read().decode())
    me_request = urllib.request.Request(
        api_base + "/api/v1/me",
        headers={"Authorization": "Bearer " + exchange["token"]},
    )
    with urllib.request.urlopen(me_request, timeout=30) as response:
        me = json.loads(response.read().decode())
    print("INTEGRATION OK:", {"role": me["user"]["role"], "permissions": me["permissions"]})
    return 0


if __name__ == "__main__":
    if "--integration" in sys.argv:
        raise SystemExit(_integration())
    unittest.main(verbosity=2)
