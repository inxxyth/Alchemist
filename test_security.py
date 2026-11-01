"""G7.4 — rate limiting, CSRF for cookie sessions, safe public host config."""

from __future__ import annotations

import json
import os
import time
import unittest
import uuid

os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET", "g7-test-secret-0123456789")

from fastapi.testclient import TestClient

import auth_gibbon
import main
import security

SECRET = os.environ["MSOE_GIBBON_SHARED_SECRET"]


class RateLimiterTest(unittest.TestCase):
    def test_fixed_window_is_per_key_and_expires(self):
        limiter = security.RateLimiter()
        self.assertTrue(limiter.allow("a", limit=2, window_s=60, now=1000))
        self.assertTrue(limiter.allow("a", limit=2, window_s=60, now=1001))
        self.assertFalse(limiter.allow("a", limit=2, window_s=60, now=1002))
        self.assertTrue(limiter.allow("b", limit=1, window_s=60, now=1002))
        self.assertTrue(limiter.allow("a", limit=2, window_s=60, now=1061))

    def test_separate_limits_for_auth_exchange(self):
        limiter = security.RateLimiter()
        self.assertTrue(limiter.allow("ip", limit=20, window_s=60, now=1))
        for now in range(2, 21):
            self.assertTrue(limiter.allow("ip", limit=20, window_s=60, now=now))
        self.assertFalse(limiter.allow("ip", limit=20, window_s=60, now=21))


class CsrfTest(unittest.TestCase):
    def test_tokens_are_bound_to_the_session(self):
        first = security.csrf_token(SECRET, "session-one")
        again = security.csrf_token(SECRET, "session-one")
        other = security.csrf_token(SECRET, "session-two")
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)
        self.assertTrue(security.verify_csrf(SECRET, "session-one", first))
        self.assertFalse(security.verify_csrf(SECRET, "session-one", other))


class ApiSecurityTest(unittest.TestCase):
    def setUp(self):
        security.rate_limiter.reset()
        auth_gibbon.reset_replay_cache()
        self.client = TestClient(main.app)

    def _login(self) -> dict:
        assertion = auth_gibbon.sign_payload({
            "person_id": "G7-ADMIN",
            "role": "admin",
            "school_id": "default",
            "ts": int(time.time()),
            "nonce": uuid.uuid4().hex,
        }, SECRET)
        response = self.client.post("/api/v1/auth/launch", json={"assertion": assertion})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body.get("csrf_token"))
        return body

    def test_public_host_config_is_safe_and_available(self):
        response = self.client.get("/api/v1/host")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        rendered = json.dumps(body)
        self.assertNotIn("secret", rendered.lower())
        self.assertEqual(body["adapter"], "gibbon")
        self.assertEqual(body["launch"]["param"], "gibbon")

    def test_cookie_mutation_without_csrf_is_rejected(self):
        self._login()
        response = self.client.post("/api/v1/auth/logout")
        self.assertEqual(response.status_code, 403, response.text)
        self.assertIn("csrf", response.text.lower())

    def test_cookie_mutation_with_csrf_succeeds(self):
        body = self._login()
        response = self.client.post(
            "/api/v1/auth/logout",
            headers={"X-MSOE-CSRF": body["csrf_token"]},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_bearer_mutation_is_not_csrf_gated(self):
        body = self._login()
        self.client.cookies.clear()
        response = self.client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {body['token']}"},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_legacy_exchange_alias_still_works(self):
        assertion = auth_gibbon.sign_payload({
            "person_id": "G7-LEGACY",
            "role": "teacher",
            "school_id": "default",
            "ts": int(time.time()),
            "nonce": uuid.uuid4().hex,
        }, SECRET)
        response = self.client.post("/api/v1/auth/gibbon", json={"assertion": assertion})
        self.assertEqual(response.status_code, 200, response.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
