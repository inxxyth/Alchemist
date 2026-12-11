"""Unit tests for approval readiness composition (no database, no host)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from approval_preflight import build_readiness


class FakeAdapter:
    def __init__(self, target="gibbonMessenger", result=None):
        self._target = target
        self._result = result or {"checks": [], "context": {}}

    def target(self, action):
        return self._target

    def preflight(self, action, payload):
        return self._result


class FakeOutbox:
    def __init__(self, row=None):
        self.row = row

    def get_by_key(self, key):
        return self.row


class ApprovalReadinessTest(unittest.TestCase):
    def test_ready_when_host_checks_pass(self):
        adapter = FakeAdapter(result={
            "checks": [{"code": "RECIPIENT_RESOLVED", "ok": True,
                        "severity": "blocker", "detail": "1 parent", "source": "host"}],
            "context": {"recipient": {"email": "parent@example.test"}},
        })
        result = build_readiness({"action_id": "ACT-1", "action": "SEND_PARENT_NOTIFICATION",
                                  "payload": {}}, adapter, FakeOutbox())
        self.assertTrue(result["ready"])
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["context"]["recipient"]["email"], "parent@example.test")
        self.assertEqual(result["write_target"], "gibbonMessenger")

    def test_host_blocker_makes_approval_not_ready(self):
        adapter = FakeAdapter(result={
            "checks": [{"code": "RECIPIENT_NOT_IN_HOST", "ok": False,
                        "severity": "blocker", "detail": "no person", "source": "host"}],
            "context": {},
        })
        result = build_readiness({"action_id": "ACT-2", "action": "SEND_PARENT_NOTIFICATION",
                                  "payload": {"to": "missing@example.test"}},
                                 adapter, FakeOutbox())
        self.assertFalse(result["ready"])
        self.assertEqual([c["code"] for c in result["blockers"]],
                         ["RECIPIENT_NOT_IN_HOST"])

    def test_simulated_action_is_allowed_with_a_warning(self):
        adapter = FakeAdapter(target=None)
        result = build_readiness({"action_id": "ACT-3", "action": "SEND_MESSAGE",
                                  "payload": {}}, adapter, FakeOutbox())
        self.assertTrue(result["ready"])
        self.assertEqual(result["warnings"][0]["code"], "SIMULATED_WRITE")


    def test_routine_agent_notification_reports_a_deferral_during_curfew(self):
        adapter = FakeAdapter(result={"checks": [], "context": {}})
        with patch(
            "approval_preflight.curfew_guard.evaluate_curfew_window",
            return_value={
                "allowed_now": False,
                "curfew_active": True,
                "release_at_utc": "2026-11-10T03:00:00+00:00",
                "release_at_gst": "2026-11-10T07:00:00+04:00",
                "reason": "UAE_SCHOOL_CURFEW_2000_0700_GST",
            },
        ):
            result = build_readiness(
                {"action_id": "ACT-7", "action": "SEND_PARENT_NOTIFICATION",
                 "payload": {"to": "parent@example.test",
                             "priority": "ROUTINE"}},
                adapter, FakeOutbox(),
            )
        # G1: the curfew is advisory — execution queues the approved row for
        # 07:00 GST instead of refusing it, so preflight stays ready.
        self.assertTrue(result["ready"])
        self.assertTrue(result["would_defer"])
        self.assertEqual(result["release_at"], "2026-11-10T03:00:00+00:00")
        codes = [c["code"] for c in result["checks"]]
        self.assertIn("CURFEW_WOULD_DEFER", codes)
        deferral = next(c for c in result["checks"]
                        if c["code"] == "CURFEW_WOULD_DEFER")
        self.assertIn("07:00", deferral["detail"])

    def test_urgent_notification_bypasses_the_curfew(self):
        adapter = FakeAdapter(result={"checks": [], "context": {}})
        with patch(
            "approval_preflight.curfew_guard.evaluate_curfew_window",
            return_value={"allowed_now": True, "curfew_active": True,
                          "bypassed_curfew": True, "release_at_gst": None,
                          "reason": "OPEN_WINDOW_OR_URGENT"},
        ):
            result = build_readiness(
                {"action_id": "ACT-8", "action": "SEND_PARENT_NOTIFICATION",
                 "payload": {"to": "parent@example.test",
                             "priority": "URGENT_COMPLIANCE"}},
                adapter, FakeOutbox(),
            )
        self.assertTrue(result["ready"])

    def test_legacy_notification_without_priority_is_unchanged(self):
        adapter = FakeAdapter(result={"checks": [], "context": {}})
        with patch(
            "approval_preflight.curfew_guard.evaluate_curfew_window",
            side_effect=AssertionError("legacy payload must not consult curfew"),
        ):
            result = build_readiness(
                {"action_id": "ACT-9", "action": "SEND_PARENT_NOTIFICATION",
                 "payload": {"to": "parent@example.test"}},
                adapter, FakeOutbox(),
            )
        self.assertTrue(result["ready"])

    def test_previous_failed_outbox_blocks_retry(self):
        adapter = FakeAdapter()
        outbox = FakeOutbox({
            "id": 111, "status": "FAILED", "attempts": 3,
            "last_error": "no Gibbon person matches recipient email(s)",
            "dead_letter": True,
        })
        result = build_readiness({"action_id": "ACT-6", "action": "SEND_PARENT_NOTIFICATION",
                                  "payload": {}}, adapter, outbox)
        self.assertFalse(result["ready"])
        self.assertIn("PRIOR_OUTBOX_FAILED", [c["code"] for c in result["blockers"]])
        self.assertEqual(result["outbox"]["id"], 111)


if __name__ == "__main__":
    unittest.main(verbosity=2)
