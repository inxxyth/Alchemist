"""Attendance outreach: scan, render, stage and preflight (no database).

These tests pin the parts that must stay deterministic even when PostgreSQL is
unavailable: the effective-absence ladder, recipient refusal, escalation
monotonicity, the curated message copy, PII scrubbing, the curfew decision and
the approval payload contract.
"""

from __future__ import annotations

import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import attendance_comms
import attendance_policy
import messaging
from approval_preflight import build_readiness

SCHOOL = "attendance-test-school"


def _student(**overrides):
    row = {
        "student_id": 42,
        "school_id": SCHOOL,
        "first_name": "Omar",
        "last_name": "Hassan",
        "grade_level": 6,
        "school_name": "Pytest Attendance School",
        "parent_full_name": "Parent Hassan",
        "parent_email": "parent@example.test",
        "parent_phone": "+971 50 987 6543",
        "preferred_language": "en",
        "family_id": SCHOOL + ":971509876543",
        "sen_exempt": False,
        "absent_dates": [date(2026, 9, 4), date(2026, 9, 7),
                         date(2026, 9, 10)],
        "late_dates": [],
    }
    row.update(overrides)
    return row


def _scan(rows, *, ledger=None, channel="email", language=None,
          public_holidays=None, include_sen_support=True, now_utc=None):
    with patch("attendance_comms._scan_rows", return_value=rows), \
         patch("attendance_comms._ledger_rows", return_value=ledger or []), \
         patch("attendance_comms.pii_guard.load_known_student_names",
               return_value={"Omar Hassan", "Sara Other"}):
        return attendance_comms.scan_attendance_issues(
            SCHOOL, since=date(2026, 8, 15), until=date(2026, 11, 12),
            channel=channel, language=language,
            public_holidays=public_holidays,
            include_sen_support=include_sen_support,
            now_utc=now_utc,
        )


class AttendanceScanTest(unittest.TestCase):
    def test_friday_and_holiday_adjacent_dates_double_count(self):
        result = _scan([_student()], public_holidays={date(2026, 9, 8)})
        self.assertEqual(result["count"], 1)
        issue = result["issues"][0]
        # 2026-09-04 is a Friday; 2026-09-07 is adjacent to the 09-08 holiday.
        self.assertEqual(issue["effective_days"], 5.0)
        self.assertEqual(issue["raw_days"], 3)
        self.assertEqual(set(issue["double_counted_dates"]),
                         {"2026-09-04", "2026-09-07"})
        self.assertEqual(issue["stage"], attendance_policy.STAGE_DAY_3)

    def test_stage_ladder_and_sen_support_review(self):
        one = _scan([_student(absent_dates=[date(2026, 9, 14)])])
        self.assertEqual(one["issues"][0]["stage"],
                         attendance_policy.STAGE_DAY_1)
        sen = _scan([_student(sen_exempt=True)])
        self.assertEqual(sen["issues"][0]["stage"],
                         attendance_policy.STAGE_SEN_SUPPORT_REVIEW)
        hidden = _scan([_student(sen_exempt=True)], include_sen_support=False)
        self.assertEqual(hidden["count"], 0)

    def test_missing_email_and_whatsapp_recipients_are_refused(self):
        email = _scan([_student(parent_email="")])
        self.assertEqual(email["issues"][0]["outreach_status"],
                         "RECIPIENT_MISSING")
        self.assertEqual(email["issues"][0]["reason_code"],
                         "NO_EMAIL_RECIPIENT")
        phone = _scan([_student(parent_phone="")], channel="whatsapp")
        self.assertEqual(phone["issues"][0]["reason_code"],
                         "NO_WHATSAPP_RECIPIENT")

    def test_same_evidence_is_a_duplicate(self):
        row = _student(absent_dates=[date(2026, 9, 14)])
        key = attendance_comms._outreach_key(
            SCHOOL, 42, attendance_policy.STAGE_DAY_1,
            ["2026-09-14"], "email", "en")
        ledger = [{
            "student_id": 42, "outreach_key": key,
            "escalation_stage": attendance_policy.STAGE_DAY_1,
            "absence_dates": ["2026-09-14"], "status": "SENT",
            "approval_id": "ACT-00009", "created_at": datetime.now(timezone.utc),
        }]
        result = _scan([row], ledger=ledger)
        self.assertEqual(result["issues"][0]["outreach_status"], "DUPLICATE")
        self.assertEqual(result["issues"][0]["existing_approval_id"], "ACT-00009")

    def test_lower_stage_after_higher_stage_is_a_regression(self):
        row = _student(absent_dates=[date(2026, 9, 14)])
        ledger = [{
            "student_id": 42, "outreach_key": "old-key",
            "escalation_stage": attendance_policy.STAGE_DAY_6,
            "absence_dates": ["2026-09-01"], "status": "SENT",
            "approval_id": "ACT-00006", "created_at": datetime.now(timezone.utc),
        }]
        result = _scan([row], ledger=ledger)
        self.assertEqual(result["issues"][0]["outreach_status"],
                         "STAGE_REGRESSION")

    def test_lateness_pattern_is_a_separate_notice_family(self):
        row = _student(
            absent_dates=[],
            late_dates=[date(2026, 9, 14), date(2026, 9, 15),
                        date(2026, 9, 16)],
        )
        result = _scan([row])
        self.assertEqual(result["count"], 1)
        issue = result["issues"][0]
        self.assertEqual(issue["issue_type"], "LATENESS")
        self.assertEqual(issue["stage"], attendance_comms.STAGE_LATE_PATTERN)
        self.assertEqual(issue["late_count"], 3)
        self.assertEqual(issue["outreach_status"], "ELIGIBLE")

    def test_lateness_below_threshold_is_not_an_issue(self):
        row = _student(
            absent_dates=[],
            late_dates=[date(2026, 9, 14), date(2026, 9, 15)],
        )
        result = _scan([row])
        self.assertEqual(result["count"], 0)

    def test_unknown_channel_is_refused_rather_than_silently_emailed(self):
        with self.assertRaises(ValueError):
            _scan([_student()], channel="both")

    def test_same_stage_with_new_dates_inside_cooldown(self):
        row = _student(absent_dates=[date(2026, 9, 14), date(2026, 9, 15)])
        ledger = [{
            "student_id": 42, "outreach_key": "old-key",
            "escalation_stage": attendance_comms.attendance_policy.STAGE_DAY_1,
            "absence_dates": ["2026-09-14"], "status": "SENT",
            "approval_id": "ACT-00001",
            "created_at": datetime.now(timezone.utc) - timedelta(hours=2),
        }]
        result = _scan([row], ledger=ledger)
        self.assertEqual(result["issues"][0]["outreach_status"], "COOLDOWN")
        self.assertIsNotNone(result["issues"][0]["cooldown_until"])


class AttendanceRenderTest(unittest.TestCase):
    def _issue(self, **overrides):
        issue = {
            "student_id": 42, "student_name": "Omar Hassan",
            "grade_level": 6, "school_name": "Pytest Attendance School",
            "parent_full_name": "Parent Hassan",
            "effective_days": 3.0, "raw_days": 3,
            "absence_dates": ["2026-09-04", "2026-09-07", "2026-09-10"],
            "double_counted_dates": ["2026-09-04", "2026-09-07"],
            "stage": attendance_policy.STAGE_DAY_3,
            "window": {"since": "2026-08-15", "until": "2026-11-12"},
        }
        issue.update(overrides)
        return issue

    def test_english_email_has_subject_stage_and_evidence(self):
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            notice = attendance_comms.render_attendance_notice(
                self._issue(), channel="email", language="en",
                school_id=SCHOOL, known_student_names={"Omar Hassan"})
        self.assertIn("First written warning", notice["subject"])
        self.assertIn("Day 3 first written warning", notice["body"])
        self.assertIn("04 Sep 2026", notice["body"])
        self.assertIn("2 date(s) are counted at double weight", notice["body"])
        self.assertEqual(notice["language"], "en")
        self.assertEqual(notice["direction"], "ltr")

    def test_arabic_notice_is_rtl_and_keeps_the_student_name(self):
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            notice = attendance_comms.render_attendance_notice(
                self._issue(), channel="whatsapp", language="ar",
                school_id=SCHOOL, known_student_names={"Omar Hassan"})
        self.assertEqual(notice["direction"], "rtl")
        self.assertIn("Omar Hassan", notice["body"])
        self.assertTrue(notice["body"].startswith("\u202B"))

    def test_third_party_child_is_masked(self):
        issue = self._issue()
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            notice = attendance_comms.render_attendance_notice(
                issue, channel="email", language="en", school_id=SCHOOL,
                known_student_names={"Omar Hassan", "Sara Other"})
        self.assertNotIn("Sara Other", notice["body"])

    def test_sen_copy_is_supportive_not_punitive(self):
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            notice = attendance_comms.render_attendance_notice(
                self._issue(stage=attendance_policy.STAGE_SEN_SUPPORT_REVIEW),
                channel="email", language="en", school_id=SCHOOL,
                known_student_names={"Omar Hassan"})
        self.assertIn("support review", notice["body"].lower())
        self.assertNotIn("expulsion", notice["body"].lower())

    def test_lateness_notice_uses_late_count_and_supportive_copy(self):
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            notice = attendance_comms.render_attendance_notice(
                self._issue(
                    stage=attendance_comms.STAGE_LATE_PATTERN,
                    issue_type="LATENESS", late_count=3,
                    effective_days=0.0, raw_days=0,
                    double_counted_dates=[],
                    absence_dates=["2026-09-14", "2026-09-15", "2026-09-16"],
                ),
                channel="email", language="en", school_id=SCHOOL,
                known_student_names={"Omar Hassan"})
        self.assertIn("Lateness pattern", notice["subject"])
        self.assertIn("3 late arrival(s)", notice["body"])
        self.assertIn("not a punitive escalation", notice["body"].lower())
        self.assertEqual(notice["provider_template"]["variables"][2], "3")

    def test_curfew_is_carried_into_the_notice(self):
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={
                       "allowed_now": False,
                       "release_at_utc": "2026-11-13T03:00:00+00:00",
                       "reason": "UAE_SCHOOL_CURFEW_2000_0700_GST",
                   }):
            notice = attendance_comms.render_attendance_notice(
                self._issue(), channel="email", language="en",
                school_id=SCHOOL, known_student_names={"Omar Hassan"})
        self.assertFalse(notice["allowed_now"])
        self.assertEqual(notice["release_at_utc"],
                         "2026-11-13T03:00:00+00:00")


class FamilyNoticeRenderTest(unittest.TestCase):
    def test_two_same_stage_siblings_render_one_consolidated_body(self):
        issues = [
            {
                "student_id": 42, "student_name": "Omar Hassan",
                "grade_level": 6, "school_name": "Pytest Attendance School",
                "parent_full_name": "Parent Hassan",
                "effective_days": 2.0, "raw_days": 2,
                "late_count": 0, "issue_type": "ABSENCE",
                "absence_dates": ["2026-09-14", "2026-09-15"],
                "stage": attendance_policy.STAGE_DAY_1,
                "window": {"since": "2026-08-15", "until": "2026-11-12"},
            },
            {
                "student_id": 57, "student_name": "Layla Hassan",
                "grade_level": 4, "school_name": "Pytest Attendance School",
                "parent_full_name": "Parent Hassan",
                "effective_days": 2.0, "raw_days": 2,
                "late_count": 0, "issue_type": "ABSENCE",
                "absence_dates": ["2026-09-14", "2026-09-15"],
                "stage": attendance_policy.STAGE_DAY_1,
                "window": {"since": "2026-08-15", "until": "2026-11-12"},
            },
        ]
        with patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            notice = attendance_comms.render_family_attendance_notice(
                issues, channel="email", language="en", school_id=SCHOOL,
                known_student_names={"Omar Hassan", "Layla Hassan"})
        self.assertIn("Family notice", notice["subject"])
        self.assertIn("Omar Hassan", notice["body"])
        self.assertIn("Layla Hassan", notice["body"])
        self.assertTrue(notice["consolidated"])
        self.assertEqual(notice["student_ids"], [42, 57])
        self.assertTrue(notice["provider_template"]["name"].startswith(
            "attendance_family_"))


class FakeApprovalStore:
    def __init__(self):
        self.calls = []

    def stage(self, action, category, reason, payload, *,
              domain=None, created_by=None):
        self.calls.append({"action": action, "category": category,
                           "reason": reason, "payload": payload,
                           "domain": domain, "created_by": created_by})
        return "ACT-00123"


class AttendanceStageTest(unittest.TestCase):
    def _stage(self, rows, *, channel="email", dry_run=False, force=False,
               ledger=None):
        store = FakeApprovalStore()
        with patch("attendance_comms.ensure_attendance_schema", lambda *a, **k: None), \
             patch("attendance_comms._scan_rows", return_value=rows), \
             patch("attendance_comms._ledger_rows", return_value=ledger or []), \
             patch("attendance_comms._claim_ledger",
                   return_value=(True, {"outreach_id": 1})), \
             patch("attendance_comms._attach_approval", lambda *a, **k: None), \
             patch("attendance_comms.pii_guard.load_known_student_names",
                   return_value={"Omar Hassan"}), \
             patch("attendance_comms.messaging.channel_status",
                   return_value={"channel": channel, "configured": True,
                                 "detail": "ok"}), \
             patch("attendance_comms.audit_log.record", lambda *a, **k: True), \
             patch("attendance_comms.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_utc": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            result = attendance_comms.stage_attendance_outreach(
                SCHOOL, approval_store=store, channel=channel,
                dry_run=dry_run, force=force,
                since=date(2026, 8, 15), until=date(2026, 11, 12),
                public_holidays={date(2026, 9, 8)},
            )
        return result, store

    def test_staging_creates_a_pending_action_with_attendance_evidence(self):
        result, store = self._stage([_student()])
        self.assertEqual(result["status"], "STAGED")
        self.assertEqual(result["counts"]["staged"], 1)
        self.assertEqual(len(store.calls), 1)
        call = store.calls[0]
        self.assertEqual(call["action"], "SEND_PARENT_NOTIFICATION")
        self.assertEqual(call["category"], "ATTENDANCE")
        payload = call["payload"]
        self.assertEqual(payload["outreach_kind"], "ATTENDANCE_ESCALATION")
        self.assertEqual(payload["escalation_stage"], attendance_policy.STAGE_DAY_3)
        self.assertEqual(payload["student_id"], 42)
        self.assertEqual(payload["absence_dates"],
                         ["2026-09-04", "2026-09-07", "2026-09-10"])
        self.assertTrue(payload["outreach_key"])
        self.assertTrue(payload["batch_id"].startswith("ATTB-"))
        self.assertIn("Day 3 first written warning", call["reason"])

    def test_dry_run_renders_without_staging(self):
        result, store = self._stage([_student()], dry_run=True)
        self.assertEqual(result["status"], "DRY_RUN")
        self.assertEqual(store.calls, [])
        self.assertEqual(result["items"][0]["status"], "ELIGIBLE")
        self.assertIn("Day 3 first written warning", result["items"][0]["body"])

    def test_whatsapp_channel_is_carried_into_the_payload(self):
        result, store = self._stage([_student()], channel="whatsapp")
        self.assertEqual(result["status"], "STAGED")
        self.assertEqual(store.calls[0]["payload"]["channel"], "whatsapp")
        self.assertEqual(store.calls[0]["payload"]["to"], "+971 50 987 6543")

    def test_missing_recipient_refuses_without_staging(self):
        result, store = self._stage([_student(parent_email="")])
        self.assertEqual(result["status"], "NO_STAGE")
        self.assertEqual(result["counts"]["refused"], 1)
        self.assertEqual(store.calls, [])

    def test_duplicate_evidence_is_not_restaged(self):
        row = _student(absent_dates=[date(2026, 9, 14)])
        key = attendance_comms._outreach_key(
            SCHOOL, 42, attendance_policy.STAGE_DAY_1,
            ["2026-09-14"], "email", "en")
        ledger = [{
            "student_id": 42, "outreach_key": key,
            "escalation_stage": attendance_policy.STAGE_DAY_1,
            "absence_dates": ["2026-09-14"], "status": "SENT",
            "approval_id": "ACT-00009", "created_at": datetime.now(timezone.utc),
        }]
        result, store = self._stage([row], ledger=ledger)
        self.assertEqual(result["counts"]["duplicate"], 1)
        self.assertEqual(store.calls, [])


class FakeAdapter:
    def target(self, action):
        return "syntheticMessage"

    def preflight(self, action, payload):
        return {"checks": [], "context": {}}


class FakeOutbox:
    def get_by_key(self, key):
        return None


class AttendancePreflightTest(unittest.TestCase):
    def _payload(self, **overrides):
        payload = {
            "school_id": SCHOOL,
            "channel": "email",
            "to": "parent@example.test",
            "student_id": 42,
            "student_name": "Omar Hassan",
            "parent_full_name": "Parent Hassan",
            "outreach_kind": attendance_comms.OUTREACH_KIND,
            "escalation_stage": attendance_policy.STAGE_DAY_1,
            "effective_days": 1.0,
            "raw_days": 1,
            "absence_dates": ["2026-09-14"],
            "double_counted_dates": [],
            "attendance_window": {"since": "2026-08-15", "until": "2026-11-12"},
            "sen_exempt": False,
            "language": "en",
            "subject": "Attendance notice",
            "body": "Dear Parent, Omar was absent.",
            "priority": "ATTENDANCE_ALERT",
            "outreach_key": "key-1",
            "batch_id": "ATTB-20261112-ABCDEF",
            "provider_template": {"name": "attendance_day1notice_v1"},
        }
        payload.update(overrides)
        return payload

    def _readiness(self, payload):
        with patch("attendance_comms.lookup_outreach", return_value=None), \
             patch("attendance_comms.load_public_holidays", return_value=set()), \
             patch("approval_preflight.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_gst": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            return build_readiness(
                {"action_id": "ACT-1", "action": "SEND_PARENT_NOTIFICATION",
                 "payload": payload},
                FakeAdapter(), FakeOutbox(),
            )

    def test_ready_when_recipient_body_and_evidence_are_present(self):
        result = self._readiness(self._payload())
        self.assertTrue(result["ready"], result["blockers"])
        self.assertEqual(result["context"]["attendance_notice"]["stage"],
                         attendance_policy.STAGE_DAY_1)

    def test_missing_recipient_blocks(self):
        result = self._readiness(self._payload(to=""))
        self.assertFalse(result["ready"])
        self.assertIn("ATTENDANCE_RECIPIENT",
                      [c["code"] for c in result["blockers"]])

    def test_stale_evidence_blocks(self):
        # Three absences including a Friday double count resolve to Day 6, but
        # the staged notice claims Day 1.
        result = self._readiness(self._payload(
            absence_dates=["2026-09-04", "2026-09-07", "2026-09-10"],
            escalation_stage=attendance_policy.STAGE_DAY_1))
        self.assertFalse(result["ready"])
        self.assertIn("ATTENDANCE_STAGE_CURRENT",
                      [c["code"] for c in result["blockers"]])

    def test_sent_ledger_blocks_a_second_send(self):
        with patch("attendance_comms.lookup_outreach",
                   return_value={"outreach_id": 7, "status": "SENT"}):
            result = build_readiness(
                {"action_id": "ACT-1", "action": "SEND_PARENT_NOTIFICATION",
                 "payload": self._payload()},
                FakeAdapter(), FakeOutbox(),
            )
        self.assertFalse(result["ready"])
        self.assertIn("ATTENDANCE_NOT_ALREADY_SENT",
                      [c["code"] for c in result["blockers"]])

    def test_unconfigured_whatsapp_blocks(self):
        with patch("attendance_comms.lookup_outreach", return_value=None), \
             patch("attendance_comms.load_public_holidays", return_value=set()), \
             patch("approval_preflight.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_gst": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}), \
             patch("approval_preflight.messaging.channel_status",
                   return_value={"channel": "whatsapp", "configured": False,
                                 "detail": "no credentials"}):
            result = build_readiness(
                {"action_id": "ACT-1", "action": "SEND_PARENT_NOTIFICATION",
                 "payload": self._payload(channel="whatsapp",
                                          to="971501234567")},
                FakeAdapter(), FakeOutbox(),
            )
        self.assertFalse(result["ready"])
        self.assertIn("CHANNEL_CONFIGURED",
                      [c["code"] for c in result["blockers"]])


class WhatsAppTemplateTest(unittest.TestCase):
    def _template_payload(self):
        return {
            "to": "+971 50 987 6543",
            "provider_template": {
                "name": "attendance_day3_firstwrittenwarning_v1",
                "language": "en",
                "variables": ["Omar Hassan", "6", "3.0",
                              "04 Sep 2026, 07 Sep 2026, 10 Sep 2026"],
            },
        }

    def test_template_payload_names_the_template_and_variables(self):
        body = messaging.build_whatsapp_template_payload(self._template_payload())
        self.assertEqual(body["type"], "template")
        self.assertEqual(body["to"], "971509876543")
        self.assertEqual(body["template"]["name"],
                         "attendance_day3_firstwrittenwarning_v1")
        self.assertEqual(body["template"]["language"]["code"], "en")
        parameters = body["template"]["components"][0]["parameters"]
        self.assertEqual(parameters[0], {"type": "text", "text": "Omar Hassan"})
        self.assertEqual(len(parameters), 4)

    def test_delivery_in_template_mode_posts_a_template(self):
        class Response:
            def read(self):
                return b'{"messages":[{"id":"wamid.TEMPLATE"}]}'

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        seen = {}

        def opener(request, timeout=None):
            import json
            seen["body"] = json.loads(request.data.decode())
            return Response()

        env = {"MSOE_WHATSAPP_TOKEN": "tok",
               "MSOE_WHATSAPP_PHONE_NUMBER_ID": "123456"}
        with patch.dict(os.environ, env, clear=False):
            result = messaging.deliver_whatsapp(
                self._template_payload(), approval_id="ACT-TEST",
                opener=opener, mode="template")
        self.assertEqual(result["message_id"], "wamid.TEMPLATE")
        self.assertEqual(seen["body"]["type"], "template")
        self.assertEqual(result["template"],
                         "attendance_day3_firstwrittenwarning_v1")

    def test_auto_mode_keeps_text_when_no_template_is_staged(self):
        class Response:
            def read(self):
                return b'{"messages":[{"id":"wamid.TEXT"}]}'

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        seen = {}

        def opener(request, timeout=None):
            import json
            seen["body"] = json.loads(request.data.decode())
            return Response()

        env = {"MSOE_WHATSAPP_TOKEN": "tok",
               "MSOE_WHATSAPP_PHONE_NUMBER_ID": "123456"}
        with patch.dict(os.environ, env, clear=False):
            result = messaging.deliver_whatsapp(
                {"to": "+971501234567", "body": "hello"},
                approval_id="ACT-TEST", opener=opener)
        self.assertEqual(seen["body"]["type"], "text")
        self.assertEqual(result["message_id"], "wamid.TEXT")
        self.assertIsNone(result["template"])


class OutreachKeyTest(unittest.TestCase):
    def test_key_is_date_order_independent_but_channel_sensitive(self):
        a = attendance_comms._outreach_key(
            SCHOOL, 42, "DAY_1_NOTICE", ["2026-09-07", "2026-09-04"],
            "email", "en")
        b = attendance_comms._outreach_key(
            SCHOOL, 42, "DAY_1_NOTICE", ["2026-09-04", "2026-09-07"],
            "email", "en")
        c = attendance_comms._outreach_key(
            SCHOOL, 42, "DAY_1_NOTICE", ["2026-09-04", "2026-09-07"],
            "whatsapp", "en")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


if __name__ == "__main__":
    unittest.main()
