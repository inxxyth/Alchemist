"""ALAN-1 Day 15 — WhatsApp Business in Alan.

The gate this file pins:

* a verified inbound message is stored **once**, PII-scrubbed, and a Meta
  redelivery returns the same row with no duplicate summary;
* the template draft writes **zero** approval rows and **zero** outbox rows;
* staging creates exactly **one** ``PENDING_HUMAN_APPROVAL``
  ``SEND_PARENT_NOTIFICATION`` with ``channel=whatsapp`` and the approved
  ``provider_template``, and zero outbox rows;
* approval execution creates one outbox row and calls the existing
  ``messaging.deliver_whatsapp`` transport (mocked — no network);
* missing consent and the 20:00–07:00 GST curfew block a routine send, and only
  an audited ``URGENT_COMPLIANCE`` bypasses the curfew;
* receipts move ``SENT → DELIVERED → READ`` monotonically; a receipt whose
  provider message id belongs to another school is refused;
* no read endpoint sends; tenant isolation holds; ``MSOE_LLM_EXTERNAL=off``.

Every student, phone and message here is synthetic.
"""

from __future__ import annotations

import hashlib
import hmac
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

API_KEY = "day15-whatsapp-key"
WEBHOOK_SECRET = "day15-webhook-secret"
_CURRENT_SCHOOL = ""

#: 12:00 GST — outside the curfew window.
OPEN_WINDOW = datetime(2026, 11, 21, 8, 0, tzinfo=timezone.utc)
#: 22:00 GST — inside the curfew window.
CURFEW_WINDOW = datetime(2026, 11, 21, 18, 0, tzinfo=timezone.utc)


def _new_school() -> str:
    return f"day15_wa_{uuid.uuid4().hex[:10]}"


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
            (school_id, f"WA15-{uuid.uuid4().hex[:8]}", "Synthetic",
             "Student", "M", date(2013, 2, 2), 6, "CBSE",
             "Day15 WhatsApp School", "Ajman", "UAE", "Synthetic Parent",
             email, phone, "up_to_date", date(2022, 9, 1)),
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
                ) VALUES (%s,%s,%s,'absent',0,'day15 whatsapp')
                ON CONFLICT (student_id, attendance_date)
                DO UPDATE SET status='absent', minutes_present=0
                """,
                (school_id, student_id, day),
            )


def _grant_consent(school_id: str, student_id: int, *,
                   slug: str = alan_whatsapp.CONSENT_POLICY_SLUG,
                   given: bool = True,
                   expired: bool = False,
                   consumed: bool = True) -> None:
    expires = (datetime.now(timezone.utc)
               - timedelta(days=1) if expired
               else datetime.now(timezone.utc) + timedelta(days=30))
    consumed_at = datetime.now(timezone.utc) if consumed else None
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO consent_tokens
                (token_hash, school_id, student_id, policy_slug, expires_at,
                 consumed_at, consent_given)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (token_hash) DO NOTHING
            """,
            (hashlib.sha256(uuid.uuid4().bytes).hexdigest(), school_id,
             student_id, slug, expires, consumed_at, given),
        )


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM school_calendar WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM attendance_outreach WHERE school_id=%s",
                    (school_id,))
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,),
        )
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM connector_events WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM consent_tokens WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM attendance_logs WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM audit_log WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school(monkeypatch):
    sid = _new_school()
    monkeypatch.setenv("MSOE_PUBLIC_HOLIDAYS", "2026-09-08")
    monkeypatch.setenv("MSOE_ATTENDANCE_OUTREACH_ENABLED", "1")
    monkeypatch.setenv("MSOE_WHATSAPP_TOKEN", "day15-token")
    monkeypatch.setenv("MSOE_WHATSAPP_PHONE_NUMBER_ID", "123456")
    monkeypatch.setenv("MSOE_WHATSAPP_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.delenv("MSOE_WHATSAPP_APP_SECRET", raising=False)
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


def _client() -> TestClient:
    return TestClient(main.app)


def _headers() -> dict[str, str]:
    if _CURRENT_SCHOOL:
        return session_headers("principal", _CURRENT_SCHOOL,
                               person_id="pytest-whatsapp-principal")
    return {"X-API-Key": API_KEY}


@pytest.fixture()
def open_curfew():
    """Freeze the *clock* open for a round-trip test.

    The rule itself is unchanged: only the observation time is pinned to
    12:00 GST, so the suite cannot pass before 20:00 GST and fail after it.
    """
    real = curfew_guard.evaluate_curfew_window

    def frozen(now_utc=None, **kwargs):
        return real(OPEN_WINDOW, **kwargs)

    with patch.object(curfew_guard, "evaluate_curfew_window", frozen):
        yield real(OPEN_WINDOW, priority="ROUTINE")


@pytest.fixture()
def closed_curfew():
    """Freeze the clock at 22:00 GST — inside the real curfew window."""
    real = curfew_guard.evaluate_curfew_window

    def frozen(now_utc=None, **kwargs):
        return real(CURFEW_WINDOW, **kwargs)

    with patch.object(curfew_guard, "evaluate_curfew_window", frozen):
        yield real(CURFEW_WINDOW, priority="ROUTINE")


# ---------------------------------------------------------------------------
# Helpers around the database
# ---------------------------------------------------------------------------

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


def _count_events(school_id: str) -> int:
    return _count(
        "SELECT COUNT(*) FROM connector_events WHERE school_id=%s "
        "AND connector='whatsapp' AND direction='inbound'",
        (school_id,),
    )


def _latest_approval(school_id: str) -> dict:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT action_id, action, status, payload FROM approval_actions "
            "WHERE school_id=%s AND action='SEND_PARENT_NOTIFICATION' "
            "ORDER BY created_at DESC LIMIT 1",
            (school_id,),
        )
        row = cur.fetchone()
        if row is None:
            return {}
        return {"action_id": row[0], "action": row[1], "status": row[2],
                "payload": row[3]}


def _audit_outcomes(school_id: str, action: str) -> list[str]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome FROM audit_log WHERE school_id=%s AND action=%s "
            "ORDER BY occurred_at DESC",
            (school_id, action),
        )
        return [str(row[0]) for row in cur.fetchall()]


def _signed(payload: dict, secret: str = WEBHOOK_SECRET) -> tuple[bytes, dict]:
    raw = json.dumps(payload).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return raw, {"X-Hub-Signature-256": f"sha256={digest}",
                 "Content-Type": "application/json"}


def _meta_payload(message_id: str, text: str) -> dict:
    """The official Cloud API inbound shape (not the legacy relay shape)."""
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "waba-synthetic",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "messages": [{
                        "id": message_id,
                        "from": "971501112233",
                        "timestamp": "1763701200",
                        "type": "text",
                        "text": {"body": text},
                    }],
                },
            }],
        }],
    }


def _stage(school_id: str, student_id: int, **kwargs):
    return alan_whatsapp.stage(
        school_id,
        approval_store=main.approval_store,
        actor="day15-test",
        student_ids=[student_id],
        now_utc=kwargs.pop("now_utc", OPEN_WINDOW),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1. Inbound
# ---------------------------------------------------------------------------

def test_verified_inbound_is_stored_once_and_pii_scrubbed(school) -> None:
    raw, _ = _signed(_meta_payload(
        "wamid.DAY15.A",
        "My son is absent today. Call me on +971 50 111 2233 or "
        "parent@example.test",
    ))
    digest = hmac.new(WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()

    first = alan_whatsapp.record_inbound(
        school, body=raw, signature=f"sha256={digest}",
        intent="ABSENCE_NOTICE",
    )
    assert first["status"] == "RECORDED"
    assert first["deduplicated"] is False
    assert first["event"]["pii_scrubbed"] is True
    # The scrubbed summary never carries the phone number or the address.
    assert "+971" not in first["event"]["summary"]
    assert "971501112233" not in first["event"]["summary"]
    assert "parent@example.test" not in first["event"]["summary"]
    assert _count_events(school) == 1

    # A Meta redelivery returns the same row and creates no duplicate summary.
    second = alan_whatsapp.record_inbound(
        school, body=raw, signature=f"sha256={digest}",
        intent="ABSENCE_NOTICE",
    )
    assert second["status"] == "DUPLICATE"
    assert second["deduplicated"] is True
    assert second["event"]["event_id"] == first["event"]["event_id"]
    assert _count_events(school) == 1


def test_unsigned_or_badly_signed_inbound_is_refused(school) -> None:
    raw, _ = _signed(_meta_payload("wamid.DAY15.B", "Synthetic question"))
    for signature in ("", "sha256=deadbeef"):
        with pytest.raises(alan_whatsapp.WhatsAppError) as excinfo:
            alan_whatsapp.record_inbound(
                school, body=raw, signature=signature, intent="GENERAL")
        assert excinfo.value.code == "INBOUND_REFUSED"
    assert _count_events(school) == 0


def test_inbound_summary_counts_by_intent_without_pii(school) -> None:
    for message_id, intent, text in (
        ("wamid.DAY15.C1", "ABSENCE_NOTICE",
         "Absent today, phone +971 50 111 2233"),
        ("wamid.DAY15.C2", "ABSENCE_NOTICE", "Absent again"),
        ("wamid.DAY15.C3", "GENERAL_QUERY", "What time is pickup?"),
    ):
        raw, _ = _signed(_meta_payload(message_id, text))
        digest = hmac.new(WEBHOOK_SECRET.encode(), raw,
                          hashlib.sha256).hexdigest()
        alan_whatsapp.record_inbound(
            school, body=raw, signature=f"sha256={digest}", intent=intent)

    response = _client().get("/api/v1/plugin/whatsapp/inbound", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    by_intent = {row["intent"]: row["count"] for row in body["by_intent"]}
    assert by_intent == {"ABSENCE_NOTICE": 2, "GENERAL_QUERY": 1}
    assert body["by_status"] == [{"status": "SCRUBBED", "count": 3}]
    assert len(body["latest"]) == 3
    serialized = json.dumps(body)
    assert "+971" not in serialized
    assert "parent@example.test" not in serialized
    assert body["alan_can_write"] is False


def test_the_existing_relay_webhook_still_works(school) -> None:
    """The pre-existing webhook shape is untouched and never 500s on us."""
    raw, headers = _signed({"school_id": school, "text": "Synthetic absence"})
    response = _client().post(
        "/api/v1/comms/whatsapp/webhook", content=raw, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] in {"CLASSIFIED", "NO_STUDENT_MATCH"}
    assert body["inbound_event"]["status"] == "NOT_NORMALISED"


# ---------------------------------------------------------------------------
# 2. Template draft — zero writes
# ---------------------------------------------------------------------------

def test_preview_writes_no_approval_and_no_outbox(school, open_curfew) -> None:
    # The preview reads the wall clock for the curfew; freeze the clock (not the
    # rule) so this passes before and after 20:00 GST.
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)

    response = _client().get(
        "/api/v1/plugin/whatsapp/preview",
        params={"student_id": student_id}, headers=_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PREVIEW"
    assert body["template"]["name"].startswith("attendance_")
    assert body["template"]["language"] == "en"
    assert len(body["template"]["variables"]) == 4
    assert body["recipient"]["present"] is True
    assert body["recipient"]["masked"].endswith("233")
    assert body["recipient"]["masked"].startswith("\u2022")
    assert body["consent"]["granted"] is True
    assert body["curfew"]["allowed_now"] is True
    assert body["writes"] == {"approvals": 0, "outbox": 0}
    assert body["alan_can_write"] is False
    assert body["sendable"] is True

    # Zero writes, proven against the tables rather than the payload's word.
    assert _count_approvals(school) == 0
    assert _count_outbox(school) == 0


def test_preview_reports_missing_consent_without_writing(school) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])

    body = alan_whatsapp.preview(
        school, student_id=student_id,
        approval_store=main.approval_store, now_utc=OPEN_WINDOW,
    )
    assert body["status"] == "PREVIEW"
    assert body["consent"]["granted"] is False
    assert "CONSENT_MISSING" in body["blockers"]
    assert body["sendable"] is False
    assert _count_approvals(school) == 0
    assert _count_outbox(school) == 0


# ---------------------------------------------------------------------------
# 3. Staging — one approval, zero outbox rows
# ---------------------------------------------------------------------------

def test_stage_creates_one_whatsapp_approval_and_zero_outbox(school) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)

    result = _stage(school, student_id)
    assert result["status"] == "STAGED", result
    assert len(result["staged"]) == 1
    assert result["writes"] == {"approvals": 1, "outbox": 0}
    assert result["channel"] == "whatsapp"

    assert _count_approvals(school, channel="whatsapp") == 1
    assert _count_outbox(school) == 0

    record = _latest_approval(school)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    payload = record["payload"]
    assert payload["channel"] == "whatsapp"
    assert payload["consent_policy_slug"] == alan_whatsapp.CONSENT_POLICY_SLUG
    assert payload["provider_template"]["name"].startswith("attendance_")
    assert payload["provider_template"]["language"] == "en"
    assert len(payload["provider_template"]["variables"]) == 4


def test_stage_refuses_without_consent_and_writes_nothing(school) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])

    with pytest.raises(alan_whatsapp.WhatsAppError) as excinfo:
        _stage(school, student_id)
    assert excinfo.value.code == "CONSENT_MISSING"
    assert _count_approvals(school) == 0
    assert _count_outbox(school) == 0
    assert "REFUSED" in _audit_outcomes(school, "comms.whatsapp.stage")


def test_an_expired_or_unsigned_consent_is_not_consent(school) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id, expired=True)
    assert alan_whatsapp.consent_state(school, student_id)["granted"] is False

    _grant_consent(school, student_id, given=False)  # declined
    assert alan_whatsapp.consent_state(school, student_id)["granted"] is False

    with pytest.raises(alan_whatsapp.WhatsAppError):
        _stage(school, student_id)
    assert _count_approvals(school) == 0


# ---------------------------------------------------------------------------
# 4. Approved send — one outbox row, the existing transport
# ---------------------------------------------------------------------------

def test_execution_creates_one_outbox_row_and_uses_the_transport(
        school, open_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)
    staged = _stage(school, student_id)
    action_id = staged["staged"][0]["approval_id"]
    assert _count_outbox(school) == 0

    sent: dict = {}

    def fake_deliver(payload, **kwargs):
        sent["payload"] = payload
        sent["approval_id"] = kwargs.get("approval_id")
        return {
            "table": "whatsappCloud",
            "channel": "whatsapp",
            "to": "971501112233",
            "message_id": "wamid.DAY15.SENT",
            "template": (payload.get("provider_template") or {}).get("name"),
            "provider_response": {},
            "truncated": False,
            "idempotent": False,
        }

    with patch.object(main.messaging, "deliver_whatsapp", fake_deliver):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(),
        )
    assert response.status_code == 200, response.text
    assert sent["approval_id"] == action_id
    assert sent["payload"]["provider_template"]["name"].startswith("attendance_")
    assert _count_outbox(school) == 1

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT status, provider_message_id FROM attendance_outreach "
            "WHERE school_id=%s", (school,))
        row = cur.fetchone()
    assert row[0] == "SENT"
    assert row[1] == "wamid.DAY15.SENT"


def test_a_revoked_consent_blocks_execution_even_with_force(
        school, open_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)
    action_id = _stage(school, student_id)["staged"][0]["approval_id"]

    # Consent is withdrawn between staging and approval.
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("UPDATE consent_tokens SET expires_at = NOW() - INTERVAL '1 day' "
                    "WHERE school_id=%s", (school,))

    called = {"n": 0}

    def fake_deliver(payload, **kwargs):  # pragma: no cover - must not run
        called["n"] += 1
        raise AssertionError("a send must never happen without consent")

    with patch.object(main.messaging, "deliver_whatsapp", fake_deliver):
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
    assert "BLOCKED" in _audit_outcomes(school, "SEND_PARENT_NOTIFICATION")


# ---------------------------------------------------------------------------
# 5. Curfew
# ---------------------------------------------------------------------------

def test_the_curfew_holds_a_routine_send_and_only_urgent_bypasses(
        school, closed_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)

    # Staging records the real curfew decision, so the operator sees the hold.
    staged = alan_whatsapp.stage(
        school, approval_store=main.approval_store, actor="day15-test",
        student_ids=[student_id], priority="ROUTINE",
        now_utc=CURFEW_WINDOW,
    )
    item = staged["staged"][0]
    assert item["allowed_now"] is False
    assert item["release_at_utc"]

    sent: list = []

    def fake_deliver(payload, **kwargs):
        sent.append(payload)
        return {"table": "whatsappCloud", "channel": "whatsapp",
                "to": "971501112233", "message_id": "wamid.DAY15.URGENT",
                "template": None, "provider_response": {},
                "truncated": False, "idempotent": False}

    routine_id = item["approval_id"]
    with patch.object(main.messaging, "deliver_whatsapp", fake_deliver):
        blocked = _client().post(
            f"/api/v1/approvals/{routine_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(),
        )
        # G1: a routine approval inside the window is queued, not rejected.
        assert blocked.status_code == 202, blocked.text
        queued = blocked.json()
        assert queued["status"] == "PENDING_RELEASE"
        assert queued["deferred"] is True
        assert queued["release_at"]
        assert queued["executed_result"] is None
        assert main.approval_store.get(routine_id)["status"] == "PENDING_RELEASE"
        # `force` is a retry override, not a curfew override; the row stays
        # queued and nothing is dispatched.
        forced = _client().post(
            f"/api/v1/approvals/{routine_id}/execute",
            json={"decision": "approve", "reviewer": "principal",
                  "force": True},
            headers=_headers(),
        )
        assert forced.status_code == 202, forced.text
        assert forced.json()["status"] == "PENDING_RELEASE"
        assert forced.json()["deferred"] is True
        assert forced.json()["executed_result"] is None
    assert sent == []
    assert _count_outbox(school) == 0

    # An explicit URGENT_COMPLIANCE staging is the only bypass. A second
    # student keeps the ledger key distinct, so this is a real second notice
    # rather than a duplicate of the routine one above.
    urgent_student = _seed_student(school, phone="+971 50 444 5566",
                                   email="urgent@example.test")
    _seed_absences(school, urgent_student, [date(2026, 9, 21)])
    _grant_consent(school, urgent_student)
    urgent = alan_whatsapp.stage(
        school, approval_store=main.approval_store, actor="day15-test",
        student_ids=[urgent_student], priority="URGENT_COMPLIANCE",
        now_utc=CURFEW_WINDOW,
    )
    assert urgent["status"] == "STAGED", urgent
    urgent_id = urgent["staged"][0]["approval_id"]
    assert urgent["staged"][0]["allowed_now"] is True

    approved = {
        "allowed_now": True,
        "curfew_active": True,
        "release_at_utc": None,
        "release_at_gst": None,
        "reason": curfew_guard.OPEN_REASON,
        "local_time_gst": "2026-11-21T22:00:00+04:00",
        "priority": "URGENT_COMPLIANCE",
        "bypassed_curfew": True,
    }
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=approved):
        with patch.object(main.messaging, "deliver_whatsapp", fake_deliver):
            executed = _client().post(
                f"/api/v1/approvals/{urgent_id}/execute",
                json={"decision": "approve", "reviewer": "principal"},
                headers=_headers(),
            )
    assert executed.status_code == 200, executed.text
    assert len(sent) == 1
    assert "CURFEW_BYPASSED" in _audit_outcomes(school, "SEND_PARENT_NOTIFICATION")


# ---------------------------------------------------------------------------
# 6. Receipts
# ---------------------------------------------------------------------------

def _send_one(school: str, open_curfew) -> str:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)
    action_id = _stage(school, student_id)["staged"][0]["approval_id"]
    with patch.object(main.messaging, "deliver_whatsapp", lambda p, **k: {
            "table": "whatsappCloud", "channel": "whatsapp",
            "to": "971501112233", "message_id": "wamid.DAY15.R1",
            "template": None, "provider_response": {},
            "truncated": False, "idempotent": False}):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(),
        )
    assert response.status_code == 200, response.text
    return student_id


def test_receipts_move_monotonically_and_counts_match_the_ledger(
        school, open_curfew) -> None:
    _send_one(school, open_curfew)

    def receipt(status: str) -> dict:
        raw, headers = _signed({"school_id": school,
                                "message_id": "wamid.DAY15.R1",
                                "status": status})
        response = _client().post(
            "/api/v1/comms/whatsapp/status", content=raw, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    for status in ("sent", "delivered", "read"):
        receipt(status)
        with main.get_pg_cursor() as (cur, _conn):
            cur.execute(
                "SELECT status FROM attendance_outreach WHERE school_id=%s",
                (school,))
            assert cur.fetchone()[0] == status.upper()

    # A late "delivered" must not erase the later "read".
    receipt("delivered")
    summary = alan_whatsapp.receipt_summary(school)
    assert summary["counts"]["READ"] == 1
    assert summary["counts"]["DELIVERED"] == 0
    assert summary["total"] == 1
    assert summary["last_receipt_as_of"] is not None

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM attendance_outreach WHERE school_id=%s",
            (school,))
        assert summary["total"] == int(cur.fetchone()[0])


def test_a_cross_school_receipt_is_refused_and_audited(
        school, open_curfew, monkeypatch) -> None:
    _send_one(school, open_curfew)
    other = _new_school()
    monkeypatch.setitem(main.API_KEYS, other, "other-key")

    raw, headers = _signed({
        "school_id": other,
        "message_id": "wamid.DAY15.R1",
        "status": "delivered",
    })
    response = _client().post(
        "/api/v1/comms/whatsapp/status", content=raw, headers=headers)
    assert response.status_code == 403
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM audit_log WHERE action='comms.whatsapp.status' "
            "AND outcome='receipt_school_mismatch'")
        assert int(cur.fetchone()[0]) >= 1
    # The ledger row is unchanged.
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("SELECT status FROM attendance_outreach WHERE school_id=%s",
                    (school,))
        assert cur.fetchone()[0] == "SENT"


# ---------------------------------------------------------------------------
# 7. Read paths never send; tenant isolation; offline
# ---------------------------------------------------------------------------

def test_no_read_endpoint_sends(school, open_curfew) -> None:
    student_id = _seed_student(school)
    _seed_absences(school, student_id, [date(2026, 9, 14)])
    _grant_consent(school, student_id)

    def explode(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("a read endpoint must never send")

    with patch.object(main.messaging, "deliver_whatsapp", explode), \
            patch.object(main.HOST_ADAPTER, "write_message", explode):
        for path, params in (
            ("/api/v1/plugin/whatsapp", None),
            ("/api/v1/plugin/whatsapp/inbound", None),
            ("/api/v1/plugin/whatsapp/receipts", None),
            ("/api/v1/plugin/whatsapp/preview", {"student_id": student_id}),
            ("/api/v1/chat/overview", None),
        ):
            response = _client().get(path, params=params, headers=_headers())
            assert response.status_code == 200, (path, response.text)
    assert _count_outbox(school) == 0


def test_tenant_isolation(school) -> None:
    raw, _ = _signed(_meta_payload("wamid.DAY15.ISO", "Synthetic question"))
    digest = hmac.new(WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    alan_whatsapp.record_inbound(
        school, body=raw, signature=f"sha256={digest}", intent="GENERAL_QUERY")

    other = _new_school()
    assert alan_whatsapp.inbound_summary(other)["total"] == 0
    assert alan_whatsapp.receipt_summary(other)["total"] == 0
    assert alan_whatsapp.overview(other)["inbound"]["total"] == 0
    # A card for another tenant does not inherit this school's rows.
    assert alan_whatsapp.inbound_summary(school)["total"] == 1


def test_offline_mode_and_the_card_payload_carry_no_pii(school) -> None:
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    raw, _ = _signed(_meta_payload(
        "wamid.DAY15.OFF",
        "Absent. Reach me on +971 50 111 2233",
    ))
    digest = hmac.new(WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    alan_whatsapp.record_inbound(
        school, body=raw, signature=f"sha256={digest}", intent="ABSENCE_NOTICE")

    response = _client().get("/api/v1/plugin/whatsapp", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["alan_can_write"] is False
    assert body["official_api_only"] is True
    assert body["draft"]["nothing_sent"] is True
    assert body["inbound"]["total"] == 1
    serialized = json.dumps(body)
    assert "+971" not in serialized
    assert "parent@example.test" not in serialized
    assert "971501112233" not in serialized
