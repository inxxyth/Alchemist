"""P0 regressions for the attendance/WhatsApp approval path.

P0-1: the generic attendance staging route must stamp a WhatsApp consent
policy slug into the staged payload, or refuse before staging anything.
P0-2: a ``SEND_PARENT_NOTIFICATION`` staged with ``channel=whatsapp`` must
dispatch through the WhatsApp transport, never silently as email.

Every school, student, phone and message here is synthetic.  Transports are
faked; no network call and no real parent message is made.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import audit_log
import curfew_guard
import main
from alan import whatsapp as alan_whatsapp
from rbac_test_support import session_headers

API_KEY = "p0-attendance-whatsapp-key"
_CURRENT_SCHOOL = ""

#: 12:00 GST — outside the curfew window, stable all day.
OPEN_WINDOW = datetime(2026, 11, 21, 8, 0, tzinfo=timezone.utc)
STAGE_ACTION = "attendance.outreach.stage"


def _new_school() -> str:
    return f"p0_attendance_{uuid.uuid4().hex[:10]}"


def _seed_student(school_id: str, *,
                  phone: str = "+971 50 111 2233",
                  email: str = "parent@example.test") -> int:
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
            (school_id, f"P0-{uuid.uuid4().hex[:8]}", "Synthetic", "Student",
             "M", date(2013, 2, 2), 6, "CBSE", "P0 Attendance School",
             "Ajman", "UAE", "Synthetic Parent", email, phone, "up_to_date",
             date(2022, 9, 1)),
        )
        return int(cur.fetchone()[0])


def _seed_absences(school_id: str, student_id: int,
                   days: list[date]) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        for day in days:
            cur.execute(
                """
                INSERT INTO attendance_logs (
                    school_id, student_id, attendance_date, status,
                    minutes_present, notes
                ) VALUES (%s,%s,%s,'absent',0,'p0 attendance')
                ON CONFLICT (student_id, attendance_date)
                DO UPDATE SET status='absent', minutes_present=0
                """,
                (school_id, student_id, day),
            )


def _grant_consent(school_id: str, student_id: int, *,
                   slug: str = alan_whatsapp.CONSENT_POLICY_SLUG,
                   expired: bool = False) -> None:
    expires = (datetime.now(timezone.utc) - timedelta(days=1)
               if expired else datetime.now(timezone.utc) + timedelta(days=30))
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO consent_tokens
                (token_hash, school_id, student_id, policy_slug, expires_at,
                 consumed_at, consent_given)
            VALUES (%s,%s,%s,%s,%s,NOW(),TRUE)
            ON CONFLICT (token_hash) DO NOTHING
            """,
            (uuid.uuid4().hex, school_id, student_id, slug, expires),
        )


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM school_calendar WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM attendance_outreach WHERE school_id=%s",
                    (school_id,))
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,),
        )
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM consent_tokens WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM attendance_logs WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM audit_log WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school(monkeypatch):
    sid = _new_school()
    monkeypatch.setenv("MSOE_PUBLIC_HOLIDAYS", "2026-09-08")
    monkeypatch.setenv("MSOE_ATTENDANCE_OUTREACH_ENABLED", "1")
    monkeypatch.setenv("MSOE_WHATSAPP_TOKEN", "p0-token")
    monkeypatch.setenv("MSOE_WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.delenv("MSOE_WHATSAPP_CONSENT_POLICY_SLUG", raising=False)
    monkeypatch.delenv("MSOE_WHATSAPP_TEMPLATES_FILE", raising=False)
    monkeypatch.setenv("MSOE_WHATSAPP_TEMPLATES_JSON", json.dumps({
        "templates": [{
            "school_id": sid,
            "stage": "DAY_1_NOTICE",
            "kind": "attendance",
            "language": "en",
            "name": "attendance_day1notice_v1",
            "status": "APPROVED",
            "variables": ["student_ref", "stage", "effective_days", "date"],
        }],
    }))
    previous = dict(main.API_KEYS)
    main.API_KEYS = {sid: API_KEY}
    global _CURRENT_SCHOOL
    _CURRENT_SCHOOL = sid
    try:
        yield sid
    finally:
        _CURRENT_SCHOOL = ""
        main.API_KEYS = previous
        _cleanup(sid)


@pytest.fixture()
def open_curfew():
    """Freeze the clock (not the rule) at 12:00 GST for round-trip tests."""
    real = curfew_guard.evaluate_curfew_window

    def frozen(now_utc=None, **kwargs):
        return real(OPEN_WINDOW, **kwargs)

    with patch.object(curfew_guard, "evaluate_curfew_window", frozen):
        yield


def _client() -> TestClient:
    return TestClient(main.app)


def _headers() -> dict[str, str]:
    if _CURRENT_SCHOOL:
        return session_headers("principal", _CURRENT_SCHOOL,
                               person_id="pytest-p0-principal")
    return {"X-API-Key": API_KEY}


def _stage_body(**overrides) -> dict:
    body = {
        "since": "2026-08-15",
        "until": "2026-11-12",
        "channel": "email",
        "min_stage": "DAY_1_NOTICE",
    }
    body.update(overrides)
    return body


def _count(sql: str, params: tuple) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(sql, params)
        return int(cur.fetchone()[0])


def _count_approvals(school_id: str, channel: str | None = None) -> int:
    sql = ("SELECT COUNT(*) FROM approval_actions WHERE school_id=%s "
           "AND action='SEND_PARENT_NOTIFICATION'")
    params: tuple = (school_id,)
    if channel:
        sql += " AND lower(payload->>'channel')=%s"
        params = (school_id, channel)
    return _count(sql, params)


def _count_outbox(school_id: str) -> int:
    return _count(
        "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
        "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
        (school_id,),
    )


def _latest_approval(school_id: str) -> dict:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT action_id, status, payload FROM approval_actions "
            "WHERE school_id=%s AND action='SEND_PARENT_NOTIFICATION' "
            "ORDER BY created_at DESC LIMIT 1",
            (school_id,),
        )
        row = cur.fetchone()
        if row is None:
            return {}
        return {"action_id": row[0], "status": row[1], "payload": row[2]}


def _outbox_target(action_id: str) -> str | None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("SELECT target FROM action_outbox WHERE action_id=%s",
                    (action_id,))
        row = cur.fetchone()
        return str(row[0]) if row else None


def _audit_rows(school_id: str, action: str) -> list[dict]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log WHERE school_id=%s "
            "AND action=%s ORDER BY id DESC",
            (school_id, action),
        )
        return [{"outcome": row[0], "detail": row[1] or {}}
                for row in cur.fetchall()]


def _whatsapp_result(payload: dict, **kwargs) -> dict:
    return {
        "table": "whatsappCloud",
        "channel": "whatsapp",
        "to": "971501112233",
        "message_id": "wamid.P0.SENT",
        "template": (payload.get("provider_template") or {}).get("name"),
        "provider_response": {},
        "truncated": False,
        "idempotent": False,
    }


def _explode(*args, **kwargs):  # pragma: no cover - must never run
    raise AssertionError("the wrong transport must never be called")


# ---------------------------------------------------------------------------
# P0-1 — staging stamps consent or refuses
# ---------------------------------------------------------------------------

def test_stage_whatsapp_with_consent_slug_stamps_payload_and_executes_whatsapp(
        school, open_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)

    response = _client().post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(channel="whatsapp",
                         consent_policy_slug=alan_whatsapp.CONSENT_POLICY_SLUG),
        headers=_headers(),
    )
    assert response.status_code == 202, response.text
    assert response.json()["counts"]["staged"] == 1

    record = _latest_approval(school)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert record["payload"]["channel"] == "whatsapp"
    assert record["payload"]["consent_policy_slug"] == \
        alan_whatsapp.CONSENT_POLICY_SLUG
    assert _count_outbox(school) == 0

    sent: dict = {}

    def fake_deliver(payload, **kwargs):
        sent["payload"] = payload
        sent["approval_id"] = kwargs.get("approval_id")
        return _whatsapp_result(payload, **kwargs)

    with patch.object(main.messaging, "deliver_whatsapp", fake_deliver), \
            patch.object(main.mail_transport, "deliver", _explode):
        executed = _client().post(
            f"/api/v1/approvals/{record['action_id']}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(),
        )
    assert executed.status_code == 200, executed.text
    assert sent["approval_id"] == record["action_id"]
    assert sent["payload"]["channel"] == "whatsapp"
    assert _outbox_target(record["action_id"]) == "whatsappCloud"


def test_stage_whatsapp_without_a_resolvable_consent_policy_is_refused(
        school, monkeypatch) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)
    monkeypatch.setattr(alan_whatsapp, "CONSENT_POLICY_SLUG", "")
    monkeypatch.delenv("MSOE_WHATSAPP_CONSENT_POLICY_SLUG", raising=False)

    response = _client().post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(channel="whatsapp"), headers=_headers(),
    )
    assert 400 <= response.status_code < 500, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "WHATSAPP_CONSENT_POLICY_REQUIRED"
    assert detail["refusal_code"] == "CONSENT_POLICY_MISSING"
    assert "Nothing was staged" in detail["message"]
    assert _count_approvals(school) == 0
    assert _count_outbox(school) == 0
    rows = _audit_rows(school, STAGE_ACTION)
    assert rows and rows[0]["outcome"] == "REFUSED"
    assert rows[0]["detail"]["refusal_code"] == "WHATSAPP_CONSENT_POLICY_MISSING"
    assert rows[0]["detail"]["approvals_written"] == 0


def test_execute_refuses_a_staged_whatsapp_action_after_consent_is_revoked(
        school, open_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)
    staged = _client().post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(channel="whatsapp",
                         consent_policy_slug=alan_whatsapp.CONSENT_POLICY_SLUG),
        headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    action_id = staged.json()["items"][0]["approval_id"]

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE consent_tokens SET expires_at = NOW() - INTERVAL '1 day' "
            "WHERE school_id=%s", (school,))

    called = {"n": 0}

    def fake_deliver(payload, **kwargs):  # pragma: no cover - must not run
        called["n"] += 1
        raise AssertionError("a send must never happen without consent")

    with patch.object(main.messaging, "deliver_whatsapp", fake_deliver), \
            patch.object(main.mail_transport, "deliver", _explode):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal",
                  "force": True},
            headers=_headers(),
        )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "WHATSAPP_CONSENT_REQUIRED"
    assert called["n"] == 0
    assert _count_outbox(school) == 0
    outcomes = [row["outcome"]
                for row in _audit_rows(school, "SEND_PARENT_NOTIFICATION")]
    assert "BLOCKED" in outcomes


# ---------------------------------------------------------------------------
# P0-2 — the staged channel wins
# ---------------------------------------------------------------------------

def test_generic_parent_notification_with_whatsapp_channel_does_not_become_email(
        school, open_curfew) -> None:
    student_id = _seed_student(school)
    action_id = main.approval_store.stage(
        "SEND_PARENT_NOTIFICATION", "FAMILY",
        "P0 generic WhatsApp intent; no attendance outreach_kind.",
        {
            "school_id": school,
            "channel": "whatsapp",
            "to": "971501112233",
            "student_id": student_id,
            "subject": "Synthetic P0 generic notice",
            "body": "Synthetic P0 generic notice body.",
        },
    )

    sent: list[dict] = []

    def fake_whatsapp(payload, **kwargs):
        sent.append(payload)
        return _whatsapp_result(payload, **kwargs)

    with patch.object(main.messaging, "deliver_whatsapp", fake_whatsapp), \
            patch.object(main.mail_transport, "deliver", _explode):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(),
        )
    assert response.status_code == 200, response.text
    assert len(sent) == 1
    assert sent[0]["channel"] == "whatsapp"
    assert _outbox_target(action_id) == "whatsappCloud"


def test_dispatch_refuses_an_unknown_channel_and_audits(school) -> None:
    action_id = f"ACT-P0-{uuid.uuid4().hex[:6].upper()}"
    record = {
        "action_id": action_id,
        "action": "SEND_PARENT_NOTIFICATION",
        "school_id": school,
        "payload": {
            "school_id": school,
            "channel": "sms",
            "to": "971501112233",
            "body": "Synthetic ambiguous channel.",
        },
    }
    with patch.object(main.messaging, "deliver_whatsapp", _explode), \
            patch.object(main.mail_transport, "deliver", _explode):
        result = main._dispatch_side_effect(record, action_id)

    assert result["refused"] is True
    assert result["failed"] is True
    assert result["refusal_code"] == "NOTIFICATION_CHANNEL_REFUSED"
    rows = _audit_rows(school, "SEND_PARENT_NOTIFICATION")
    assert rows and rows[0]["outcome"] == "REFUSED"
    assert rows[0]["detail"]["refusal_code"] == "NOTIFICATION_CHANNEL_REFUSED"
    assert rows[0]["detail"]["channel"] == "sms"
    assert _count_outbox(school) == 0


# ---------------------------------------------------------------------------
# Regression — email staging/dispatch is unchanged
# ---------------------------------------------------------------------------

def test_email_staging_and_dispatch_remain_the_mail_path(
        school, open_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])

    staged = _client().post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(channel="email"), headers=_headers(),
    )
    assert staged.status_code == 202, staged.text
    assert staged.json()["counts"]["staged"] == 1
    record = _latest_approval(school)
    assert record["payload"]["channel"] == "email"
    assert "consent_policy_slug" not in record["payload"]

    sent: dict = {}

    def fake_mail(payload, **kwargs):
        sent["payload"] = payload
        sent["approval_id"] = kwargs.get("approval_id")
        return {"table": "syntheticMessage", "status": "Sent",
                "message_id": "msg.P0.EMAIL"}

    with patch.object(main.mail_transport, "deliver", fake_mail), \
            patch.object(main.messaging, "deliver_whatsapp", _explode):
        response = _client().post(
            f"/api/v1/approvals/{record['action_id']}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(),
        )
    assert response.status_code == 200, response.text
    assert sent["approval_id"] == record["action_id"]
    assert sent["payload"]["channel"] == "email"
    target = _outbox_target(record["action_id"])
    assert target and "whatsapp" not in target.lower()
