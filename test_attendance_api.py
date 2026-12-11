"""Integration tests for the attendance outreach approval flow.

These exercise the real PostgreSQL path: scan -> stage -> preflight -> batch
approve -> ledger. The synthetic host adapter is the configured demo host, so
the outbound write is recorded rather than sent to a real parent.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch

import attendance_comms
import main
from alan import whatsapp as alan_whatsapp
from rbac_test_support import session_headers

_CURRENT_SCHOOL = ""


def _new_school() -> str:
    return f"pytest_attendance_{uuid.uuid4().hex[:10]}"


def _seed_student(school_id: str, *, email: str = "parent@example.test",
                  phone: str = "+971 50 987 6543",
                  family_id: str | None = None) -> int:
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
            (school_id, f"ATT-{uuid.uuid4().hex[:8]}", "Omar", "Hassan", "M",
             date(2013, 2, 2), 6, "CBSE", "Pytest Attendance School", "Ajman",
             "UAE", "Parent Hassan", email, phone, "up_to_date",
             date(2022, 9, 1)),
        )
        student_id = int(cur.fetchone()[0])
        if family_id:
            cur.execute(
                "UPDATE students SET family_id=%s WHERE student_id=%s",
                (family_id[:64], student_id),
            )
        return student_id


def _seed_absences(school_id: str, student_id: int,
                   dates: list[date]) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        for day in dates:
            cur.execute(
                """
                INSERT INTO attendance_logs (
                    school_id, student_id, attendance_date, status,
                    minutes_present, notes
                ) VALUES (%s,%s,%s,'absent',0,'pytest attendance')
                ON CONFLICT (student_id, attendance_date)
                DO UPDATE SET status='absent', minutes_present=0
                """,
                (school_id, student_id, day),
            )


def _grant_whatsapp_consent(school_id: str, student_id: int) -> None:
    """Minimal signed, unexpired WhatsApp consent for the delivery test."""
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO consent_tokens
                (token_hash, school_id, student_id, policy_slug, expires_at,
                 consumed_at, consent_given)
            VALUES (%s,%s,%s,%s,NOW() + INTERVAL '30 days',NOW(),TRUE)
            ON CONFLICT (token_hash) DO NOTHING
            """,
            (uuid.uuid4().hex, school_id, student_id,
             alan_whatsapp.CONSENT_POLICY_SLUG),
        )


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM school_calendar WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM attendance_outreach WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM consent_tokens WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM attendance_logs WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school(monkeypatch):
    global _CURRENT_SCHOOL
    sid = _new_school()
    monkeypatch.setenv("MSOE_PUBLIC_HOLIDAYS", "2026-09-08")
    monkeypatch.setenv("MSOE_ATTENDANCE_OUTREACH_ENABLED", "1")
    main.API_KEYS = {sid: "attendance-test-key"}
    _CURRENT_SCHOOL = sid
    try:
        yield sid
    finally:
        _CURRENT_SCHOOL = ""
        _cleanup(sid)


def _headers() -> dict[str, str]:
    if _CURRENT_SCHOOL:
        return session_headers("front_office", _CURRENT_SCHOOL,
                               person_id="pytest-attendance-front-office")
    return {"X-API-Key": "attendance-test-key"}


@pytest.fixture()
def daytime_curfew():
    """Open the preflight curfew window for a round-trip test.

    Staging still records the real curfew decision; only the preflight check,
    which re-reads the wall clock at execution time, is frozen open. Without
    this the suite passes before 20:00 GST and fails after it. The guard is
    unchanged and ``test_curfew_is_recorded_at_staging`` still asserts it.
    """
    allowed = {
        "allowed_now": True,
        "reason": None,
        "release_at_utc": None,
        "release_at_gst": None,
    }
    with patch(
        "approval_preflight.curfew_guard.evaluate_curfew_window",
        return_value=allowed,
    ):
        yield


def _stage_body(**overrides):
    body = {
        "since": "2026-08-15",
        "until": "2026-11-12",
        "channel": "email",
        "min_stage": "DAY_1_NOTICE",
    }
    body.update(overrides)
    return body


def test_scan_stage_and_batch_approve_round_trip(school, daytime_curfew):
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [
        date(2026, 9, 4), date(2026, 9, 7), date(2026, 9, 10),
    ])
    client = TestClient(main.app)

    scan = client.get(
        "/api/v1/attendance/issues",
        params={"since": "2026-08-15", "until": "2026-11-12"},
        headers=_headers(),
    )
    assert scan.status_code == 200, scan.text
    body = scan.json()
    assert body["count"] == 1
    issue = body["issues"][0]
    assert issue["student_id"] == student_id
    assert issue["effective_days"] == 5.0
    assert issue["raw_days"] == 3
    assert issue["stage"] == "DAY_3_FIRST_WARNING"
    assert issue["outreach_status"] == "ELIGIBLE"
    assert issue["recipient_present"] is True
    assert issue["absence_dates"] == [
        "2026-09-04", "2026-09-07", "2026-09-10",
    ]

    preview = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(dry_run=True), headers=_headers(),
    )
    assert preview.status_code == 202, preview.text
    assert preview.json()["status"] == "DRY_RUN"
    assert preview.json()["items"][0]["status"] == "ELIGIBLE"
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM attendance_outreach WHERE school_id=%s",
            (school,),
        )
        assert cur.fetchone()[0] == 0

    staged = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(batch_label="pytest morning run"),
        headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    staged_body = staged.json()
    assert staged_body["status"] == "STAGED"
    assert staged_body["counts"]["staged"] == 1
    batch_id = staged_body["batch_id"]
    approval_id = staged_body["items"][0]["approval_id"]
    assert approval_id.startswith("ACT-")
    assert staged_body["items"][0]["subject"].startswith("[Attendance]")
    assert "Day 3 first written warning" in staged_body["items"][0]["body"]

    pending = client.get(
        "/api/v1/approvals/pending",
        params={"outreach_kind": "ATTENDANCE_ESCALATION"},
        headers=_headers(),
    )
    assert pending.status_code == 200, pending.text
    rows = pending.json()["pending_actions"]
    assert len(rows) == 1
    assert rows[0]["action_id"] == approval_id
    assert rows[0]["action"] == "SEND_PARENT_NOTIFICATION"
    assert rows[0]["category"] == "ATTENDANCE"
    payload = rows[0]["payload"]
    assert payload["outreach_kind"] == "ATTENDANCE_ESCALATION"
    assert payload["batch_id"] == batch_id
    assert payload["student_id"] == student_id
    assert payload["escalation_stage"] == "DAY_3_FIRST_WARNING"
    assert payload["absence_dates"] == [
        "2026-09-04", "2026-09-07", "2026-09-10",
    ]

    detail = client.get(
        f"/api/v1/approvals/{approval_id}", headers=_headers())
    assert detail.status_code == 200, detail.text
    readiness = detail.json()["readiness"]
    assert readiness["ready"] is True, readiness["blockers"]
    assert readiness["context"]["attendance_notice"]["stage"] == \
        "DAY_3_FIRST_WARNING"

    executed = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "principal", "note": "pytest run"},
        headers=_headers(),
    )
    assert executed.status_code == 200, executed.text
    executed_body = executed.json()
    assert executed_body["counts"]["executed"] == 1, executed_body
    assert executed_body["items"][0]["action_id"] == approval_id

    ledger = client.get(
        "/api/v1/attendance/outreach", params={"batch_id": batch_id},
        headers=_headers(),
    )
    assert ledger.status_code == 200, ledger.text
    assert ledger.json()["count"] == 1
    row = ledger.json()["items"][0]
    assert row["status"] == "SENT"
    assert row["approval_id"] == approval_id
    assert row["outbox_id"] is not None

    again = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(), headers=_headers(),
    )
    assert again.status_code == 202, again.text
    assert again.json()["status"] in {"NO_STAGE", "STAGED"}
    assert again.json()["counts"]["staged"] == 0


def test_stage_refuses_student_without_recipient(school):
    student_id = _seed_student(school, email="")
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    client = TestClient(main.app)

    staged = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(), headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    body = staged.json()
    assert body["status"] == "NO_STAGE"
    assert body["counts"]["refused"] == 1
    assert body["items"][0]["reason_code"] == "NO_EMAIL_RECIPIENT"
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s",
            (school,),
        )
        assert cur.fetchone()[0] == 0


def test_curfew_is_recorded_at_staging(school):
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    client = TestClient(main.app)

    staged = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(now_utc="2026-11-12T17:00:00+00:00"),
        headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    item = staged.json()["items"][0]
    assert item["allowed_now"] is False
    assert item["release_at_utc"] == "2026-11-13T03:00:00+00:00"

    pending = client.get(
        "/api/v1/approvals/pending",
        params={"outreach_kind": "ATTENDANCE_ESCALATION"},
        headers=_headers(),
    )
    payload = pending.json()["pending_actions"][0]["payload"]
    assert payload["allowed_now"] is False
    assert payload["curfew_reason"] == "UAE_SCHOOL_CURFEW_2000_0700_GST"


def test_batch_scope_and_cross_school_isolation(school):
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    client = TestClient(main.app)
    staged = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(), headers=_headers(),
    ).json()
    batch_id = staged["batch_id"]

    other = _new_school()
    main.API_KEYS[other] = "attendance-other-key"
    try:
        wrong = client.get(
            "/api/v1/attendance/issues",
            params={"school_id": other},
            headers=_headers(),
        )
        assert wrong.status_code == 403

        wrong_batch = client.post(
            "/api/v1/approvals/execute-batch",
            json={"batch_id": batch_id, "decision": "approve",
                  "reviewer": "principal"},
            headers=session_headers("front_office", other,
                                    person_id="pytest-attendance-other"),
        )
        assert wrong_batch.status_code == 404
    finally:
        main.API_KEYS.pop(other, None)


def _signed(body: dict, secret: str) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": f"sha256={signature}",
    }


def test_school_calendar_changes_effective_days(school, monkeypatch):
    monkeypatch.setenv("MSOE_PUBLIC_HOLIDAYS", "")
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 7), date(2026, 9, 10)])
    client = TestClient(main.app)

    baseline = client.get(
        "/api/v1/attendance/issues",
        params={"since": "2026-08-15", "until": "2026-11-12"},
        headers=_headers(),
    ).json()
    assert baseline["issues"][0]["effective_days"] == 2.0
    assert baseline["issues"][0]["stage"] == "DAY_1_NOTICE"

    added = client.post(
        "/api/v1/attendance/calendar",
        json={"action": "ADD", "dates": ["2026-09-08"],
              "kind": "PUBLIC_HOLIDAY", "label": "Pytest holiday"},
        headers=_headers(),
    )
    assert added.status_code == 200, added.text
    assert added.json()["updated"] == 1

    listed = client.get(
        "/api/v1/attendance/calendar",
        params={"since": "2026-09-01", "until": "2026-09-30"},
        headers=_headers(),
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["count"] == 1
    assert listed.json()["entries"][0]["calendar_date"] == "2026-09-08"

    changed = client.get(
        "/api/v1/attendance/issues",
        params={"since": "2026-08-15", "until": "2026-11-12"},
        headers=_headers(),
    ).json()
    assert changed["issues"][0]["effective_days"] == 3.0
    assert changed["issues"][0]["stage"] == "DAY_3_FIRST_WARNING"

    removed = client.post(
        "/api/v1/attendance/calendar",
        json={"action": "REMOVE", "dates": ["2026-09-08"],
              "kind": "PUBLIC_HOLIDAY"},
        headers=_headers(),
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] == 1

    restored = client.get(
        "/api/v1/attendance/issues",
        params={"since": "2026-08-15", "until": "2026-11-12"},
        headers=_headers(),
    ).json()
    assert restored["issues"][0]["effective_days"] == 2.0


def test_whatsapp_template_delivery_and_receipts(school, monkeypatch, daytime_curfew):
    student_id = _seed_student(school, phone="+971 50 987 6543")
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_whatsapp_consent(school, student_id)
    monkeypatch.setenv("MSOE_WHATSAPP_TOKEN", "test-token")
    monkeypatch.setenv("MSOE_WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setenv("MSOE_WHATSAPP_WEBHOOK_SECRET", "wa-receipt-secret")
    sent: dict = {}

    def fake_deliver(payload, **kwargs):
        sent["payload"] = payload
        return {
            "table": "whatsappCloud",
            "channel": "whatsapp",
            "to": "971509876543",
            "message_id": "wamid.PYTEST",
            "template": (payload.get("provider_template") or {}).get("name"),
            "provider_response": {},
            "truncated": False,
            "idempotent": False,
        }

    monkeypatch.setattr(main.messaging, "deliver_whatsapp", fake_deliver)
    client = TestClient(main.app)

    staged = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(channel="whatsapp",
                         consent_policy_slug=alan_whatsapp.CONSENT_POLICY_SLUG),
        headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    batch_id = staged.json()["batch_id"]
    assert staged.json()["items"][0]["allowed_now"] is True
    assert sent.get("payload") is None  # staging never sends

    executed = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "principal"},
        headers=_headers(),
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["counts"]["executed"] == 1
    assert sent["payload"]["provider_template"]["name"].startswith("attendance_")

    ledger = client.get(
        "/api/v1/attendance/outreach", params={"batch_id": batch_id},
        headers=_headers(),
    ).json()["items"][0]
    assert ledger["status"] == "SENT"
    assert ledger["provider_message_id"] == "wamid.PYTEST"

    raw, headers = _signed(
        {"school_id": school, "message_id": "wamid.PYTEST",
         "status": "delivered"},
        "wa-receipt-secret",
    )
    delivered = client.post(
        "/api/v1/comms/whatsapp/status", content=raw, headers=headers)
    assert delivered.status_code == 200, delivered.text
    assert delivered.json()["receipt"]["updated"] == 1

    delivered_ledger = client.get(
        "/api/v1/attendance/outreach", params={"batch_id": batch_id},
        headers=_headers(),
    ).json()["items"][0]
    assert delivered_ledger["status"] == "DELIVERED"
    assert delivered_ledger["delivered_at"] is not None

    raw, headers = _signed(
        {"school_id": school, "message_id": "wamid.PYTEST", "status": "read"},
        "wa-receipt-secret",
    )
    read = client.post(
        "/api/v1/comms/whatsapp/status", content=raw, headers=headers)
    assert read.status_code == 200, read.text
    read_ledger = client.get(
        "/api/v1/attendance/outreach", params={"batch_id": batch_id},
        headers=_headers(),
    ).json()["items"][0]
    assert read_ledger["status"] == "READ"
    assert read_ledger["read_at"] is not None

    raw, headers = _signed(
        {"school_id": school, "message_id": "wamid.PYTEST",
         "status": "delivered"},
        "wa-receipt-secret",
    )
    stale = client.post(
        "/api/v1/comms/whatsapp/status", content=raw, headers=headers)
    assert stale.status_code == 200, stale.text
    assert stale.json()["receipt"]["updated"] == 0
    assert stale.json()["receipt"]["reason"] == "TERMINAL"


def test_same_stage_siblings_are_consolidated_into_one_notice(school, daytime_curfew):
    family_id = f"{school}:family-a"
    first = _seed_student(school, family_id=family_id)
    second = _seed_student(school, family_id=family_id)
    _seed_absences(school, first, [date(2026, 9, 14)])
    _seed_absences(school, second, [date(2026, 9, 14)])
    client = TestClient(main.app)

    staged = client.post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(consolidate_family=True), headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    body = staged.json()
    assert body["counts"]["staged"] == 1
    item = body["items"][0]
    assert item["consolidated"] is True
    assert sorted(item["student_ids"]) == sorted([first, second])
    assert len(item["outreach_keys"]) == 2

    pending = client.get(
        "/api/v1/approvals/pending",
        params={"outreach_kind": "ATTENDANCE_ESCALATION",
                "batch_id": body["batch_id"]},
        headers=_headers(),
    ).json()["pending_actions"]
    assert len(pending) == 1
    payload = pending[0]["payload"]
    assert payload["consolidated"] is True
    assert sorted(payload["student_ids"]) == sorted([first, second])
    assert len(payload["students"]) == 2
    assert len(payload["outreach_keys"]) == 2
    assert "Family notice" in payload["subject"]

    detail = client.get(
        f"/api/v1/approvals/{pending[0]['action_id']}", headers=_headers())
    assert detail.status_code == 200, detail.text
    assert detail.json()["readiness"]["ready"] is True
    assert len(detail.json()["readiness"]["context"]["attendance_notice"]["students"]) == 2

    executed = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": body["batch_id"], "decision": "approve",
              "reviewer": "principal"},
        headers=_headers(),
    )
    assert executed.status_code == 200, executed.text
    assert executed.json()["counts"]["executed"] == 1

    rows = client.get(
        "/api/v1/attendance/outreach", params={"batch_id": body["batch_id"]},
        headers=_headers(),
    ).json()["items"]
    assert len(rows) == 2
    assert {row["status"] for row in rows} == {"SENT"}
    assert {row["approval_id"] for row in rows} == {pending[0]["action_id"]}

    # One provider message backs both sibling ledger rows; a receipt updates both.
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE attendance_outreach SET provider_message_id='wamid.FAMILY' "
            "WHERE batch_id=%s",
            (body["batch_id"],),
        )
    receipt = attendance_comms.record_delivery_receipt(
        school, "wamid.FAMILY", "delivered")
    assert receipt["updated"] == 2
    delivered_rows = client.get(
        "/api/v1/attendance/outreach", params={"batch_id": body["batch_id"]},
        headers=_headers(),
    ).json()["items"]
    assert {row["status"] for row in delivered_rows} == {"DELIVERED"}


def test_whatsapp_status_rejects_bad_signature(school, monkeypatch):
    monkeypatch.setenv("MSOE_WHATSAPP_WEBHOOK_SECRET", "wa-receipt-secret")
    client = TestClient(main.app)
    raw = json.dumps({"school_id": school, "message_id": "wamid.X",
                      "status": "read"}).encode()
    response = client.post(
        "/api/v1/comms/whatsapp/status", content=raw,
        headers={"Content-Type": "application/json",
                 "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert response.status_code == 401


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
