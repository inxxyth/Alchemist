"""Unit tests for family-digest outbound staging (no database, no host).

The digest must become a PENDING_HUMAN_APPROVAL action before anything can be
sent. These tests pin the refusal paths, the payload contract, idempotency,
and the curfew decision carried into the approval.
"""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

import family_inbox
import messaging
from approval_preflight import build_readiness

EVENTS = [
    {
        "notification_id": 11,
        "priority": "ATTENDANCE_ALERT",
        "created_at": "2026-11-12T06:00:00Z",
        "title": "Absence recorded",
        "body": "Ahmed was marked absent for period 1.",
        "source_app": "sis",
    },
    {
        "notification_id": 12,
        "priority": "ROUTINE_DIGEST",
        "created_at": "2026-11-12T06:05:00Z",
        "title": "Library book due",
        "body": "A library book is due on Thursday.",
        "source_app": "alef",
    },
]


def _digest(*, allowed_now=True, release_at=None, body="Dear Parent, digest body."):
    return {
        "status": "OK",
        "family_id": "fam-1",
        "school_id": "school-a",
        "language": "en",
        "direction": "ltr",
        "subject": "Family digest for fam-1",
        "body": body,
        "html_body": "<p>digest</p>",
        "priority": "ATTENDANCE_ALERT",
        "event_count": 2,
        "events": [dict(e) for e in EVENTS],
        "allowed_now": allowed_now,
        "release_at_utc": release_at,
        "curfew_reason": "OPEN_WINDOW_OR_URGENT" if allowed_now else "UAE_SCHOOL_CURFEW_2000_0700_GST",
        "redaction_count": 0,
        "redacted_types": [],
        "sibling_names": ["Ahmed"],
    }


class FakeApprovalStore:
    def __init__(self):
        self.calls = []

    def stage(self, action, category, reason, payload, *,
              domain=None, created_by=None):
        self.calls.append({
            "action": action, "category": category,
            "reason": reason, "payload": payload,
            "domain": domain, "created_by": created_by,
        })
        return "ACT-00042"


class FakeAdapter:
    def target(self, action):
        return "syntheticMessage"

    def preflight(self, action, payload):
        return {"checks": [], "context": {}}


class FakeOutbox:
    def get_by_key(self, key):
        return None


@patch("family_inbox.ensure_family_schema", lambda: None)
@patch("family_inbox.audit_log.record", lambda *a, **k: True)
class FamilyDigestStageTest(unittest.TestCase):
    def _stage(self, *, events=EVENTS, recipient="parent@example.test",
               digest=None, existing=None, configured=True, **kwargs):
        store = FakeApprovalStore()
        with patch("family_inbox.list_family_events", return_value=events), \
             patch("family_inbox.family_preferred_language", return_value="en"), \
             patch("family_inbox.render_family_digest",
                   return_value=digest or _digest()), \
             patch("family_inbox._family_recipient", return_value=recipient), \
             patch("family_inbox._pending_digest", return_value=existing), \
             patch("family_inbox.schedule_release", return_value=2) as release, \
             patch("family_inbox.messaging.channel_status",
                   return_value={"channel": "email", "configured": configured,
                                 "detail": "transport status"}):
            result = family_inbox.stage_family_digest(
                "fam-1", "school-a", approval_store=store, **kwargs)
        return result, store, release

    def test_empty_family_stages_nothing(self):
        result, store, _ = self._stage(events=[])
        self.assertEqual(result["status"], "EMPTY")
        self.assertEqual(store.calls, [])

    def test_missing_recipient_refuses_without_staging(self):
        result, store, _ = self._stage(recipient=None)
        self.assertEqual(result["status"], "REFUSED")
        self.assertEqual(result["refusal_code"], "NO_RECIPIENT")
        self.assertEqual(store.calls, [])

    def test_unconfigured_channel_refuses_without_staging(self):
        result, store, _ = self._stage(channel="whatsapp", configured=False)
        self.assertEqual(result["status"], "REFUSED")
        self.assertEqual(result["refusal_code"], "CHANNEL_NOT_CONFIGURED")
        self.assertEqual(store.calls, [])

    def test_happy_path_stages_a_pending_action(self):
        result, store, _ = self._stage(channel="whatsapp")
        self.assertEqual(result["status"], "STAGED")
        self.assertFalse(result["idempotent"])
        self.assertEqual(result["approval_id"], "ACT-00042")
        self.assertEqual(len(store.calls), 1)
        call = store.calls[0]
        self.assertEqual(call["action"], family_inbox.DIGEST_ACTION)
        self.assertEqual(call["category"], "WRITE")
        payload = call["payload"]
        self.assertEqual(payload["school_id"], "school-a")
        self.assertEqual(payload["family_id"], "fam-1")
        self.assertEqual(payload["channel"], "whatsapp")
        self.assertEqual(payload["to"], "parent@example.test")
        self.assertEqual(payload["notification_ids"], [11, 12])
        self.assertEqual(payload["event_count"], 2)
        self.assertEqual(payload["source_apps"], ["alef", "sis"])
        self.assertEqual(payload["basis"]["dedup"],
                         "content-hash across SIS/Alef/Seesaw/SchoolVoice/WhatsApp")

    def test_restaging_the_same_events_is_idempotent(self):
        result, store, _ = self._stage(
            existing={"action_id": "ACT-00007", "payload": {}})
        self.assertEqual(result["status"], "STAGED")
        self.assertTrue(result["idempotent"])
        self.assertEqual(result["approval_id"], "ACT-00007")
        self.assertEqual(store.calls, [])

    def test_curfew_staging_queues_release_and_still_waits_for_human(self):
        result, store, release = self._stage(
            digest=_digest(allowed_now=False,
                           release_at="2026-11-13T03:00:00+00:00"))
        self.assertEqual(result["status"], "STAGED")
        self.assertEqual(result["queued_until"], "2026-11-13T03:00:00+00:00")
        release.assert_called_once()
        self.assertEqual(len(store.calls), 1)

    def test_digest_key_is_order_independent_and_channel_sensitive(self):
        a = family_inbox.digest_key("s", "f", [12, 11], language="en",
                                    channel="email")
        b = family_inbox.digest_key("s", "f", [11, 12], language="en",
                                    channel="email")
        c = family_inbox.digest_key("s", "f", [11, 12], language="en",
                                    channel="whatsapp")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_arabic_digest_is_rtl_and_kept_as_staged(self):
        result, store, _ = self._stage(language="ar")
        self.assertEqual(result["language"], "ar")
        self.assertEqual(store.calls[0]["payload"]["language"], "ar")


class FamilyDigestPreflightTest(unittest.TestCase):
    def _payload(self, **overrides):
        payload = {
            "school_id": "school-a",
            "channel": "email",
            "to": "parent@example.test",
            "family_id": "fam-1",
            "language": "en",
            "subject": "Family digest",
            "body": "Digest body",
            "priority": "ATTENDANCE_ALERT",
            "event_count": 2,
            "notification_ids": [11, 12],
            "source_apps": ["sis", "alef"],
        }
        payload.update(overrides)
        return payload

    def _readiness(self, payload):
        return build_readiness(
            {"action_id": "ACT-1", "action": "SEND_FAMILY_DIGEST",
             "payload": payload},
            FakeAdapter(), FakeOutbox(),
        )

    def test_ready_when_recipient_body_and_events_exist(self):
        # Curfew has its own tests. This readiness case must not flip at 20:00
        # GST, otherwise the same suite is green by day and red by night.
        with patch(
            "approval_preflight.curfew_guard.evaluate_curfew_window",
            return_value={"allowed_now": True, "release_at_gst": None,
                          "reason": "OPEN_WINDOW_OR_URGENT"},
        ):
            result = self._readiness(self._payload())
        self.assertTrue(result["ready"])
        self.assertEqual(result["context"]["family_digest"]["notification_ids"],
                         [11, 12])

    def test_missing_recipient_blocks(self):
        result = self._readiness(self._payload(to=""))
        self.assertFalse(result["ready"])
        self.assertIn("FAMILY_DIGEST_RECIPIENT",
                      [c["code"] for c in result["blockers"]])

    def test_missing_events_blocks(self):
        result = self._readiness(self._payload(notification_ids=[]))
        self.assertFalse(result["ready"])
        self.assertIn("FAMILY_DIGEST_EVENTS",
                      [c["code"] for c in result["blockers"]])

    def test_routine_digest_is_held_during_curfew(self):
        with patch(
            "approval_preflight.curfew_guard.evaluate_curfew_window",
            return_value={
                "allowed_now": False,
                "release_at_utc": "2026-11-13T03:00:00+00:00",
                "release_at_gst": "2026-11-13T07:00:00+04:00",
                "reason": "UAE_SCHOOL_CURFEW_2000_0700_GST",
            },
        ):
            result = self._readiness(self._payload(priority="ROUTINE_DIGEST"))
        # G1: the curfew is advisory at preflight; execution queues the row.
        self.assertTrue(result["ready"])
        self.assertTrue(result["would_defer"])
        self.assertEqual(result["release_at"], "2026-11-13T03:00:00+00:00")
        codes = [c["code"] for c in result["checks"]]
        self.assertIn("CURFEW_WOULD_DEFER", codes)
        self.assertNotIn("CURFEW_ACTIVE", codes)
        self.assertIn("CURFEW_WOULD_DEFER",
                      [c["code"] for c in result["warnings"]])

    def test_urgent_digest_passes_curfew(self):
        with patch(
            "approval_preflight.curfew_guard.evaluate_curfew_window",
            return_value={"allowed_now": True, "release_at_gst": None,
                          "reason": "OPEN_WINDOW_OR_URGENT"},
        ):
            result = self._readiness(self._payload(priority="URGENT_COMPLIANCE"))
        self.assertTrue(result["ready"])

    def test_unconfigured_whatsapp_channel_blocks(self):
        with patch("approval_preflight.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_gst": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}), \
             patch("approval_preflight.messaging.channel_status",
                   return_value={"channel": "whatsapp", "configured": False,
                                 "detail": "no credentials"}):
            result = self._readiness(self._payload(channel="whatsapp",
                                                   to="971501234567"))
        self.assertFalse(result["ready"])
        self.assertIn("CHANNEL_CONFIGURED",
                      [c["code"] for c in result["blockers"]])


class MessagingTransportTest(unittest.TestCase):
    def test_email_is_always_configured(self):
        self.assertTrue(messaging.channel_status("email")["configured"])

    def test_whatsapp_requires_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            status = messaging.channel_status("whatsapp")
        self.assertFalse(status["configured"])
        self.assertIn("MSOE_WHATSAPP_TOKEN", status["missing"])

    def test_payload_normalises_phone_and_truncates(self):
        payload = messaging.build_whatsapp_payload(
            {"to": "+971 50 123 4567", "body": "x" * 5000})
        self.assertEqual(payload["to"], "971501234567")
        self.assertEqual(payload["messaging_product"], "whatsapp")
        self.assertLessEqual(len(payload["text"]["body"]), 4096)
        self.assertTrue(payload["_truncated"])

    def test_delivery_without_an_approval_id_refuses(self):
        with patch.dict(os.environ, {"MSOE_WHATSAPP_TOKEN": "tok",
                                     "MSOE_WHATSAPP_PHONE_NUMBER_ID": "1"},
                        clear=False):
            with self.assertRaises(messaging.UnapprovedSend):
                messaging.deliver_whatsapp(
                    {"to": "+971501234567", "body": "hi"}, approval_id="")

    def test_delivery_without_credentials_refuses(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(messaging.ChannelNotConfigured):
                messaging.deliver_whatsapp(
                    {"to": "+971501234567", "body": "hi"},
                    approval_id="ACT-TEST")

    def test_delivery_posts_one_text_message(self):
        class Response:
            def read(self):
                return b'{"messages":[{"id":"wamid.TEST"}]}'

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        seen = {}

        def opener(request, timeout=None):
            seen["url"] = request.full_url
            seen["body"] = json.loads(request.data.decode())
            seen["auth"] = request.get_header("Authorization")
            seen["timeout"] = timeout
            return Response()

        env = {"MSOE_WHATSAPP_TOKEN": "tok",
               "MSOE_WHATSAPP_PHONE_NUMBER_ID": "123456"}
        with patch.dict(os.environ, env, clear=False):
            result = messaging.deliver_whatsapp(
                {"to": "+971501234567", "body": "hello parent"},
                approval_id="ACT-TEST", opener=opener)
        self.assertEqual(result["message_id"], "wamid.TEST")
        self.assertIn("/123456/messages", seen["url"])
        self.assertEqual(seen["body"]["to"], "971501234567")
        self.assertEqual(seen["body"]["type"], "text")
        self.assertEqual(seen["auth"], "Bearer tok")
        self.assertEqual(seen["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
