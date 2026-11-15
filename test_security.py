"""G7.4 — rate limiting, CSRF for cookie sessions, safe public host config."""

from __future__ import annotations

import json
import os
import time
import unittest
import uuid
from unittest.mock import patch

os.environ.setdefault("MSOE_SYNTHETIC_SHARED_SECRET", "g7-test-secret-0123456789")
os.environ.setdefault("MSOE_GIBBON_SHARED_SECRET", "g7-test-secret-0123456789")

from fastapi.testclient import TestClient

import auth_gibbon
import main
import security

SECRET = os.environ[main.HOST_CONFIG.launch_secret_env]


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


class RateLimitScopeTest(unittest.TestCase):
    """The API window is scoped to the credential, not the shared address."""

    def setUp(self):
        security.rate_limiter.reset()
        auth_gibbon.reset_replay_cache()
        self.client = TestClient(main.app)

    def _login(self) -> str:
        assertion = auth_gibbon.sign_payload({
            "person_id": "G7-ADMIN",
            "role": "admin",
            "school_id": "default",
            "ts": int(time.time()),
            "nonce": uuid.uuid4().hex,
        }, SECRET)
        response = self.client.post(
            "/api/v1/auth/launch", json={"assertion": assertion})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["token"]

    def test_two_sessions_do_not_share_one_ip_budget(self):
        first = self._login()
        second = self._login()
        with patch.object(main, "API_RATE_LIMIT_PER_MINUTE", 3):
            first_headers = {"Authorization": f"Bearer {first}"}
            for _ in range(3):
                allowed = self.client.get("/api/v1/me", headers=first_headers)
                self.assertEqual(allowed.status_code, 200, allowed.text)
            blocked = self.client.get("/api/v1/me", headers=first_headers)
            self.assertEqual(blocked.status_code, 429, blocked.text)
            # Under address keying this request was the one that made the
            # browser look signed out. A different session has its own window.
            other = self.client.get(
                "/api/v1/me",
                headers={"Authorization": f"Bearer {second}"},
            )
            self.assertEqual(other.status_code, 200, other.text)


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
        self.assertEqual(body["adapter"], main.HOST_CONFIG.adapter)
        self.assertEqual(body["launch"]["param"], main.HOST_CONFIG.launch_param)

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

    def test_cross_school_isolation_enforced_across_services_and_approvals(self):
        prior_keys = dict(main.API_KEYS)
        try:
            main.API_KEYS = {
                "school_alpha": "alpha-secret-key",
                "school_beta": "beta-secret-key",
            }
            for endpoint, payload in (
                ("/api/v1/audit/compliance", {"school_id": "school_beta"}),
                ("/api/v1/executive/query", {"query": "How many Grade 7 students?", "school_id": "school_beta"}),
                ("/api/v1/sis/sync", {"school_id": "school_beta", "students": []}),
            ):
                resp = self.client.post(
                    endpoint,
                    json=payload,
                    headers={"X-API-Key": "alpha-secret-key"},
                )
                self.assertEqual(resp.status_code, 403, f"{endpoint}: {resp.text}")

            resp_get = self.client.get(
                "/api/v1/approvals/pending?school_id=school_beta",
                headers={"X-API-Key": "alpha-secret-key"},
            )
            self.assertEqual(resp_get.status_code, 403, resp_get.text)

            beta_action = main.approval_store.stage(
                "SEND_PARENT_NOTIFICATION",
                "WRITE",
                "Beta school test notification",
                {"school_id": "school_beta", "to": "parent@beta.example"},
            )
            alpha_list = self.client.get(
                "/api/v1/approvals/pending",
                headers={"X-API-Key": "alpha-secret-key"},
            ).json()
            alpha_ids = {a["action_id"] for a in alpha_list.get("pending_actions", [])}
            self.assertNotIn(beta_action, alpha_ids)

            cross_exec = self.client.post(
                f"/api/v1/approvals/{beta_action}/execute",
                json={"decision": "approve", "reviewer": "alpha-attacker"},
                headers={"X-API-Key": "alpha-secret-key"},
            )
            self.assertEqual(cross_exec.status_code, 403, cross_exec.text)
        finally:
            main.API_KEYS = prior_keys

    def test_cross_school_isolation_extended_routes(self):
        """M1: every tenant-scoped route refuses School A key + school_id B."""
        prior_keys = dict(main.API_KEYS)
        try:
            main.API_KEYS = {
                "school_alpha": "alpha-secret-key",
                "school_beta": "beta-secret-key",
            }
            headers = {"X-API-Key": "alpha-secret-key"}
            # NOTE: /api/v1/sis/webhook is signature-gated (401) before the
            # handler, so its tenant check is exercised separately; /sis/sync
            # and /sis/status are covered by the existing isolation test.
            for endpoint, payload in (
                ("/api/v1/curriculum/harmonize",
                 {"lesson_plan": "Lesson plan padded to twenty characters long.",
                  "subject": "Maths", "grade_level": 5, "school_id": "school_beta"}),
                ("/api/v1/operations/substitute-dispatch",
                 {"teacher_name": "Nobody", "leave_date": "2026-11-03",
                  "subject_needed": "Maths", "school_id": "school_beta"}),
                ("/api/v1/sis/sync", {"school_id": "school_beta", "students": []}),
                ("/api/v1/inclusion/report", {"school_id": "school_beta"}),
            ):
                resp = self.client.post(endpoint, json=payload, headers=headers)
                self.assertEqual(resp.status_code, 403, f"{endpoint}: {resp.text}")

            for url in (
                "/api/v1/roi/report?school_id=school_beta",
                "/api/v1/audit/log?school_id=school_beta",
                "/api/v1/graph/paths?school_id=school_beta",
            ):
                resp = self.client.get(url, headers=headers)
                self.assertEqual(resp.status_code, 403, f"{url}: {resp.text}")

            # Sinker execute: cross-school refused, same-school unapproved
            # action refused with APPROVAL_REQUIRED.
            resp = self.client.post(
                "/api/v1/sinker/execute",
                json={"school_id": "school_beta", "action_id": "ACT-00000",
                      "portal_target": "adek_esis", "payload": {}},
                headers=headers)
            self.assertEqual(resp.status_code, 403, resp.text)

            resp = self.client.post(
                "/api/v1/sinker/execute",
                json={"school_id": "school_alpha", "action_id": "ACT-00000",
                      "portal_target": "adek_esis", "payload": {}},
                headers=headers)
            self.assertEqual(resp.status_code, 409, resp.text)
            self.assertEqual(resp.json()["detail"]["code"], "APPROVAL_REQUIRED")
        finally:
            main.API_KEYS = prior_keys

    def test_role_permissions_for_new_plays(self):
        comp_assertion = auth_gibbon.sign_payload({
            "person_id": "G7-COMP",
            "role": "compliance",
            "school_id": "default",
            "ts": int(time.time()),
            "nonce": uuid.uuid4().hex,
        }, SECRET)
        comp_login = self.client.post(
            "/api/v1/auth/launch", json={"assertion": comp_assertion}
        ).json()
        self.client.cookies.clear()
        triage_resp = self.client.post(
            "/api/v1/audit/scan-triage",
            json={"crossed_out_ratio": 0.1, "contrast_score": 0.9},
            headers={"Authorization": f"Bearer {comp_login['token']}"},
        )
        self.assertEqual(triage_resp.status_code, 200, triage_resp.text)

        teacher_assertion = auth_gibbon.sign_payload({
            "person_id": "G7-TEACHER",
            "role": "teacher",
            "school_id": "default",
            "ts": int(time.time()),
            "nonce": uuid.uuid4().hex,
        }, SECRET)
        teacher_login = self.client.post(
            "/api/v1/auth/launch", json={"assertion": teacher_assertion}
        ).json()
        self.client.cookies.clear()
        forbidden_resp = self.client.post(
            "/api/v1/audit/scan-triage",
            json={"crossed_out_ratio": 0.1},
            headers={"Authorization": f"Bearer {teacher_login['token']}"},
        )
        self.assertEqual(forbidden_resp.status_code, 403, forbidden_resp.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
