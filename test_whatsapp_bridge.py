"""Epic 1 — WhatsApp bridge, PII guard, curfew, attendance policy and consent."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import date, datetime, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import attendance_policy
import curfew_guard
import llm_client
import main
import pii_guard
import security


def _new_school() -> str:
    return f"pytest_whatsapp_{uuid.uuid4().hex[:10]}"


def _seed_student(school_id: str, phone: str) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students (
                school_id, source_student_id, first_name, last_name, gender,
                date_of_birth, grade_level, curriculum_track, school_name,
                emirate, nationality, parent_full_name, parent_email,
                parent_phone, vaccination_status, enrollment_date
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING student_id
            """,
            (school_id, f"WA-{uuid.uuid4().hex[:8]}", "Omar", "Hassan", "M",
             date(2013, 2, 2), 6, "CBSE", "Pytest WhatsApp School", "Ajman",
             "UAE", "Parent Hassan", "parent@example.test", phone,
             "up_to_date", date(2022, 9, 1)),
        )
        return int(cur.fetchone()[0])


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM consent_tokens WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school():
    sid = _new_school()
    security.rate_limiter.reset()
    yield sid
    _cleanup(sid)


def test_pii_guard_redacts_phone_eid_email_and_third_party_name():
    result = pii_guard.strip_pii_for_broadcast(
        "Ahmed Al Ali is absent. Call +971 50 123 4567 or 00971-50-999-8888. "
        "EID 784-1990-1234567-1, email parent@example.com. Sara Other was also away.",
        allowed_student_names={"Ahmed Al Ali"},
        known_student_names={"Ahmed Al Ali", "Sara Other"},
        school_id="default",
        actor="pytest",
    )
    text = result["sanitized_text"]
    assert "Ahmed Al Ali" in text
    assert "Sara Other" not in text
    assert "[REDACTED_STUDENT_NAME]" in text
    assert "+971" not in text and "00971" not in text
    assert "[REDACTED_PHONE]" in text
    assert "784-1990-1234567-1" not in text
    assert "[REDACTED_EID]" in text
    assert "parent@example.com" not in text
    assert "[REDACTED_EMAIL]" in text
    assert result["redaction_count"] >= 5
    assert set(result["redacted_types"]) == {
        "email", "emirates_id", "phone", "student_name"
    }


def test_whatsapp_export_parser_masks_senders_and_pii():
    export = (
        "[01/09/2026, 08:15:32] Ahmed: Please call me on +971 50 123 4567\n"
        "[01/09/2026, 08:16:00] Fatima: Layla Al Noor is absent today\n"
        "continuing message from Fatima\n"
        "01/09/2026, 08:17 - System: messages and calls are end-to-end encrypted\n"
    )
    records = pii_guard.parse_whatsapp_group_export(export, "pytest_school")
    assert len(records) == 2
    assert records[0]["sender_hash"] != records[1]["sender_hash"]
    assert len(records[0]["sender_hash"]) == 64
    assert records[0]["timestamp_iso"].endswith("+04:00")
    assert "+971" not in records[0]["sanitized_text"]
    assert "[REDACTED_PHONE]" in records[0]["sanitized_text"]
    assert "continuing message" in records[1]["sanitized_text"]


def test_curfew_blocks_routine_messages_and_releases_at_0700_gst():
    blocked = curfew_guard.evaluate_curfew_window(
        datetime(2026, 9, 1, 17, 0, tzinfo=timezone.utc))  # 21:00 GST
    assert blocked["allowed_now"] is False
    assert blocked["reason"] == "UAE_SCHOOL_CURFEW_2000_0700_GST"
    assert blocked["release_at_utc"] == "2026-09-02T03:00:00+00:00"

    early = curfew_guard.evaluate_curfew_window(
        datetime(2026, 9, 1, 2, 0, tzinfo=timezone.utc))  # 06:00 GST
    assert early["allowed_now"] is False
    assert early["release_at_utc"] == "2026-09-01T03:00:00+00:00"

    open_window = curfew_guard.evaluate_curfew_window(
        datetime(2026, 9, 1, 15, 0, tzinfo=timezone.utc))  # 19:00 GST
    assert open_window["allowed_now"] is True

    urgent = curfew_guard.evaluate_curfew_window(
        datetime(2026, 9, 1, 17, 0, tzinfo=timezone.utc),
        priority="URGENT_COMPLIANCE")
    assert urgent["allowed_now"] is True
    assert urgent["bypassed_curfew"] is True


def test_attendance_double_counting_and_staged_escalation():
    # 2026-09-04 is a Friday; 2026-09-08 is a public holiday.
    effective = attendance_policy.compute_effective_absence_days(
        [date(2026, 9, 4), date(2026, 9, 7), date(2026, 9, 7),
         date(2026, 9, 10)],
        public_holidays={date(2026, 9, 8)},
    )
    assert date(2026, 9, 4).weekday() == 4
    assert effective["raw_days"] == 3
    assert effective["duplicate_dates_ignored"] == 1
    assert effective["effective_days"] == 5.0
    assert set(effective["double_counted_dates"]) == {"2026-09-04", "2026-09-07"}

    stages = {
        0.5: "NONE",
        1: "DAY_1_NOTICE",
        3: "DAY_3_FIRST_WARNING",
        6: "DAY_6_SECOND_WARNING_COUNSELOR",
        10: "DAY_10_FINAL_WARNING_GUARDIAN_PLEDGE",
        15: "DAY_15_REGULATOR_REFERRAL_ESIS",
    }
    for days, expected in stages.items():
        assert attendance_policy.resolve_escalation_stage(days)["stage"] == expected

    sen = attendance_policy.resolve_escalation_stage(20, is_sen_exempt=True)
    assert sen["stage"] == "STAGE_SEN_SUPPORT_REVIEW"
    assert sen["sen_cap_applied"] is True
    assert sen["regulator_referral"] is False


def test_excuse_window_and_document_validation():
    late = attendance_policy.validate_excuse_submission(
        date(2026, 9, 1), date(2026, 9, 5), max_window_days=3)
    assert late["accepted"] is False
    assert late["reason"] == "EXCUSE_WINDOW_EXCEEDED"

    unsafe = attendance_policy.validate_excuse_submission(
        date(2026, 9, 1), date(2026, 9, 2), document_mime="text/html")
    assert unsafe["accepted"] is False
    assert unsafe["reason"] == "UNSAFE_DOCUMENT_FORMAT"

    accepted = attendance_policy.validate_excuse_submission(
        date(2026, 9, 1), date(2026, 9, 3), document_mime="application/pdf")
    assert accepted["accepted"] is True
    assert accepted["document_valid"] is True
    assert accepted["days_after_absence"] == 2

    no_doc = attendance_policy.validate_excuse_submission(
        date(2026, 9, 1), date(2026, 9, 2))
    assert no_doc["accepted"] is True
    assert no_doc["requires_document_followup"] is True


def test_webhook_requires_valid_hmac(school, monkeypatch):
    monkeypatch.setenv("MSOE_WHATSAPP_WEBHOOK_SECRET", "wa-test-secret")
    main.API_KEYS = {school: "wa-test-key"}
    client = TestClient(main.app)
    raw = json.dumps({"school_id": school, "from": "+971501234567",
                      "text": "My child is sick"}).encode()
    response = client.post(
        "/api/v1/comms/whatsapp/webhook", content=raw,
        headers={"Content-Type": "application/json",
                 "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert response.status_code == 401


def test_webhook_classifies_absence_and_stages_excuse(school, monkeypatch):
    phone = "+971 50 987 6543"
    student_id = _seed_student(school, phone)
    secret = "wa-test-secret"
    monkeypatch.setenv("MSOE_WHATSAPP_WEBHOOK_SECRET", secret)
    main.API_KEYS = {school: "wa-test-key"}
    client = TestClient(main.app)
    today = date.today().isoformat()
    raw = json.dumps({
        "school_id": school,
        "from": phone,
        "text": f"My son Omar has a fever and is absent today {today}",
        "absence_date": today,
        "document_mime": "application/pdf",
    }).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/v1/comms/whatsapp/webhook", content=raw,
        headers={"Content-Type": "application/json",
                 "X-Hub-Signature-256": f"sha256={signature}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["classification"]["intent"] == "ABSENCE_NOTICE"
    assert body["student_matched"] is True
    assert body["student"]["student_id"] == student_id
    assert body["excuse_validation"]["accepted"] is True
    assert body["action"]["action"] == "UPDATE_ATTENDANCE_EXCUSED"
    assert body["action"]["action_id"].startswith("ACT-")

    stored = main.approval_store.get(body["action"]["action_id"])
    assert stored["payload"]["status"] == "excused"
    assert stored["payload"]["source"] == "whatsapp_webhook"


def test_group_archive_endpoint_masks_phone_numbers(school):
    main.API_KEYS = {school: "wa-test-key"}
    client = TestClient(main.app)
    phone = "+971 50 987 6543"
    _seed_student(school, phone)
    export = (
        "[01/09/2026, 08:15:32] Teacher: Please call +971 50 987 6543\n"
        "[01/09/2026, 08:16:00] Teacher: Class starts at 7:30 AM\n"
    )
    response = client.post(
        "/api/v1/comms/whatsapp/archive-group",
        json={"school_id": school, "export_text": export,
              "group_label": "Grade 6A official"},
        headers={"X-API-Key": "wa-test-key"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["record_count"] == 2
    blob = json.dumps(body)
    assert phone not in blob
    assert "987 6543" not in blob
    assert "[REDACTED_PHONE]" in blob
    assert all(len(record["sender_hash"]) == 64 for record in body["records"])


def test_consent_token_is_single_use(school):
    _seed_student(school, "+971 50 111 2222")
    main.API_KEYS = {school: "wa-test-key"}
    client = TestClient(main.app)
    issued = client.post(
        "/api/v1/consent/issue",
        json={"school_id": school, "policy_slug": "inclusion-assessment",
              "ttl_hours": 24},
        headers={"X-API-Key": "wa-test-key"},
    )
    assert issued.status_code == 200, issued.text
    token = issued.json()["token"]
    # The signed link is parent-facing: the token is the capability, so no
    # school API key is required to consume it.
    first = client.post(
        f"/api/v1/consent/{token}/sign",
        json={"consent_given": True, "signer_name": "Parent Hassan"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "SIGNED"
    second = client.post(
        f"/api/v1/consent/{token}/sign",
        json={"consent_given": True, "signer_name": "Parent Hassan"},
    )
    assert second.status_code == 409


def test_classifier_fallback_is_available_when_external_off(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    llm_client.reset_llm()
    result = llm_client.classify_parent_message("غياب بسبب المرض، عذر طبي")
    assert result["intent"] == "ABSENCE_NOTICE"
    assert result["language"] == "ar"
    llm_client.reset_llm()


def test_pii_name_fallback_when_no_roster_is_available():
    result = pii_guard.strip_pii_for_broadcast(
        "Ahmed Al Ali and Bob Jones are absent. Best Regards, Grade 5",
        allowed_student_names={"Ahmed Al Ali"},
        known_student_names=set(),  # simulated DB outage / new campus
        school_id="no_roster_school",
        actor="pytest",
    )
    assert "Ahmed Al Ali" in result["sanitized_text"]
    assert "Bob Jones" not in result["sanitized_text"]
    assert "Best Regards" in result["sanitized_text"]
    assert "Grade 5" in result["sanitized_text"]
    assert result["redaction_count"] == 1
