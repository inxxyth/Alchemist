"""Hermetic E2E: absence -> staged proposal -> approve -> exactly one send.

Covers docs/PROD-READINESS-PLAN.md section 2 I3 and section 3 G4:

* one unexcused absence is staged (never sent) as exactly one
  ``PENDING_HUMAN_APPROVAL`` attendance/WhatsApp proposal with zero outbox
  rows and zero provider calls;
* a human approve executes exactly once: one fake WhatsApp transport call
  and exactly one ``SUCCEEDED`` outbox row;
* re-clicking approve replays the stored result (still one send);
* two concurrent approve clicks, overlapped inside the fake transport,
  still produce exactly one send (the G3 atomic EXECUTING claim);
* the audit log carries both the approval decision and the side-effect
  event for each executed action.

No live Meta/Gmail: the WhatsApp transport is a counting fake patched onto
``main.messaging.deliver_whatsapp`` and the mail transport is armed to
explode, so any silent channel downgrade fails loudly. Postgres is the
local test database; every row is tenant-scoped to a throwaway school and
deleted by the fixture teardown.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import date, datetime, timezone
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

API_KEY = "absence-e2e-key"
ABSENCE_DATE = date(2026, 9, 14)
SINCE = "2026-08-15"
UNTIL = "2026-11-12"
#: 12:00 GST — outside the curfew window, stable all day.
OPEN_WINDOW = datetime(2026, 11, 21, 8, 0, tzinfo=timezone.utc)
FRONT_OFFICE = "pytest-absence-e2e-front-office"
PRINCIPAL = "pytest-absence-e2e-principal"


# ---------------------------------------------------------------------------
# Fixtures and seed helpers (mirroring test_attendance_api.py /
# test_attendance_p0.py)
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"absence_e2e_{uuid.uuid4().hex[:10]}"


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
            (school_id, f"E2E-{uuid.uuid4().hex[:8]}", "Synthetic", "Student",
             "M", date(2013, 2, 2), 6, "CBSE", "E2E Absence School",
             "Ajman", "UAE", "Synthetic Parent", email, phone, "up_to_date",
             date(2022, 9, 1)),
        )
        return int(cur.fetchone()[0])


def _seed_absence(school_id: str, student_id: int, day: date) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO attendance_logs (
                school_id, student_id, attendance_date, status,
                minutes_present, notes
            ) VALUES (%s,%s,%s,'absent',0,'e2e absence')
            ON CONFLICT (student_id, attendance_date)
            DO UPDATE SET status='absent', minutes_present=0
            """,
            (school_id, student_id, day),
        )


def _grant_whatsapp_consent(school_id: str, student_id: int) -> None:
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
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,))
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
    monkeypatch.setenv("MSOE_WHATSAPP_TOKEN", "e2e-token")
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
    try:
        yield sid
    finally:
        main.API_KEYS = previous
        _cleanup(sid)


@pytest.fixture()
def open_curfew():
    """Freeze the clock (not the rule) at 12:00 GST for the whole flow."""
    real = curfew_guard.evaluate_curfew_window

    def frozen(now_utc=None, **kwargs):
        return real(OPEN_WINDOW, **kwargs)

    with patch.object(curfew_guard, "evaluate_curfew_window", frozen):
        yield


# ---------------------------------------------------------------------------
# DB / audit helpers
# ---------------------------------------------------------------------------

def _approval_row(action_id: str) -> dict:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT action_id, school_id, action, category, domain, status, "
            "payload FROM approval_actions WHERE action_id=%s",
            (action_id,),
        )
        row = cur.fetchone()
        assert row is not None, f"approval {action_id} not found"
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _approvals_for_school(school_id: str) -> list[dict]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT action_id, school_id, action, category, domain, status, "
            "payload FROM approval_actions WHERE school_id=%s "
            "ORDER BY created_at, action_id",
            (school_id,),
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _outbox_rows(action_id: str) -> list[dict]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT id, action_id, target, status FROM action_outbox "
            "WHERE action_id=%s ORDER BY id",
            (action_id,),
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def _outreach_statuses(school_id: str) -> list[str]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT status FROM attendance_outreach WHERE school_id=%s "
            "ORDER BY outreach_id",
            (school_id,),
        )
        return [str(row[0]) for row in cur.fetchall()]


def _assert_audit_trail(school_id: str, action_id: str) -> None:
    rows = audit_log.query(school_id, limit=500)
    approvals = [
        row for row in rows
        if row.get("event_type") == audit_log.EVENT_APPROVAL
        and row.get("action") == "SEND_PARENT_NOTIFICATION"
        and row.get("outcome") == "APPROVED"
        and (row.get("detail") or {}).get("action_id") == action_id
    ]
    side_effects = [
        row for row in rows
        if row.get("event_type") == audit_log.EVENT_SIDE_EFFECT
        and row.get("action") == "SEND_PARENT_NOTIFICATION"
        and row.get("outcome") == "EXECUTED"
        and (row.get("detail") or {}).get("action_id") == action_id
    ]
    assert approvals, f"no approval audit event for {action_id}"
    assert side_effects, f"no side-effect audit event for {action_id}"


# ---------------------------------------------------------------------------
# Fake WhatsApp transport
# ---------------------------------------------------------------------------

class FakeWhatsAppTransport:
    """Counting ``deliver_whatsapp`` fake with an in-flight gate.

    When ``blocking`` is on, a call signals ``entered`` and waits on
    ``release`` — the synchronisation barrier inside the transport that
    lets the test land a second approve click while the first dispatch is
    genuinely in flight (same entered/release pattern as
    test_execute_idempotency.py).
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.blocking = False
        self.entered = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, payload, **kwargs):
        with self._lock:
            self.calls.append({"payload": payload, "kwargs": dict(kwargs)})
            call_no = len(self.calls)
        if self.blocking:
            self.entered.set()
            assert self.release.wait(timeout=30), "test never released transport"
        return {
            "table": "whatsappCloud",
            "channel": "whatsapp",
            "to": "971501112233",
            "message_id": f"wamid.E2E.{call_no}",
            "template": (payload.get("provider_template") or {}).get("name"),
            "provider_response": {},
            "truncated": False,
            "idempotent": False,
        }

    def calls_for(self, action_id: str) -> int:
        with self._lock:
            return sum(
                1 for call in self.calls
                if call["kwargs"].get("approval_id") == action_id)


def _explode(*args, **kwargs):  # pragma: no cover - must never run
    raise AssertionError("the mail transport must never be called")


def _stage_body(student_id: int, **overrides) -> dict:
    body = {
        "since": SINCE,
        "until": UNTIL,
        "channel": "whatsapp",
        "min_stage": "DAY_1_NOTICE",
        "student_ids": [student_id],
        "consent_policy_slug": alan_whatsapp.CONSENT_POLICY_SLUG,
        "now_utc": OPEN_WINDOW.isoformat(),
        "batch_label": "absence e2e",
    }
    body.update(overrides)
    return body


def _approve(action_id: str, school_id: str, role: str = "principal",
             person_id: str = PRINCIPAL):
    return TestClient(main.app).post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "approve", "reviewer": role},
        headers=session_headers(role, school_id, person_id=person_id),
    )


# ---------------------------------------------------------------------------
# The flow
# ---------------------------------------------------------------------------

def test_absence_to_approval_exactly_once_e2e(school, monkeypatch,
                                              open_curfew) -> None:
    transport = FakeWhatsAppTransport()
    monkeypatch.setattr(main.messaging, "deliver_whatsapp", transport)
    monkeypatch.setattr(main.mail_transport, "deliver", _explode)

    # -- 1+2. Seed one unexcused absence and stage it as front_office. ------
    student_id = _seed_student(school)
    _seed_absence(school, student_id, ABSENCE_DATE)
    _grant_whatsapp_consent(school, student_id)

    staged = TestClient(main.app).post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(student_id),
        headers=session_headers("front_office", school,
                                person_id=FRONT_OFFICE),
    )
    assert staged.status_code == 202, staged.text
    staged_body = staged.json()
    assert staged_body["counts"]["staged"] == 1, staged_body
    assert staged_body["items"][0]["allowed_now"] is True
    action_id = staged_body["items"][0]["approval_id"]
    assert action_id.startswith("ACT-")

    # -- 3. Staged, pending, attendance domain; nothing sent, no outbox. ----
    approvals = _approvals_for_school(school)
    assert len(approvals) == 1, approvals
    record = approvals[0]
    assert record["action_id"] == action_id
    assert record["status"] == "PENDING_HUMAN_APPROVAL", record
    assert record["domain"] == "attendance", record
    assert record["action"] == "SEND_PARENT_NOTIFICATION"
    assert record["payload"]["channel"] == "whatsapp"
    assert record["payload"]["consent_policy_slug"] == \
        alan_whatsapp.CONSENT_POLICY_SLUG
    assert record["payload"]["student_id"] == student_id
    assert _outbox_rows(action_id) == []
    assert transport.calls == []

    # -- 4. Human approve: exactly one provider send, one SUCCEEDED row. ----
    executed = _approve(action_id, school)
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "EXECUTED"
    assert executed.json()["resolution"] == "APPROVED"
    assert len(transport.calls) == 1
    assert transport.calls[0]["kwargs"]["approval_id"] == action_id
    assert transport.calls[0]["payload"]["channel"] == "whatsapp"
    assert _approval_row(action_id)["status"] == "EXECUTED"
    outbox = _outbox_rows(action_id)
    assert len(outbox) == 1, outbox
    assert outbox[0]["status"] == "SUCCEEDED"
    assert outbox[0]["target"] == "whatsappCloud"
    assert _outreach_statuses(school) == ["SENT"]

    # -- 7 (first action). Audit holds approval + side-effect events. -------
    _assert_audit_trail(school, action_id)

    # -- 5. Duplicate click replays the stored result; still one send. ------
    replay = _approve(action_id, school)
    assert replay.status_code == 200, replay.text
    assert replay.json()["status"] == "EXECUTED"
    assert replay.json()["executed_result"]["idempotent"] is True
    assert len(transport.calls) == 1
    assert len(_outbox_rows(action_id)) == 1

    # -- 6. Concurrent clicks on a fresh proposal: exactly one send. --------
    second_student = _seed_student(school)
    _seed_absence(school, second_student, ABSENCE_DATE)
    _grant_whatsapp_consent(school, second_student)

    staged2 = TestClient(main.app).post(
        "/api/v1/attendance/stage-outreach",
        json=_stage_body(second_student),
        headers=session_headers("front_office", school,
                                person_id=FRONT_OFFICE),
    )
    assert staged2.status_code == 202, staged2.text
    assert staged2.json()["counts"]["staged"] == 1, staged2.json()
    action2 = staged2.json()["items"][0]["approval_id"]
    assert action2 != action_id
    record2 = _approval_row(action2)
    assert record2["status"] == "PENDING_HUMAN_APPROVAL"
    assert record2["domain"] == "attendance"
    assert record2["payload"]["student_id"] == second_student
    calls_before = len(transport.calls)
    assert transport.calls_for(action2) == 0

    transport.blocking = True
    transport.entered.clear()
    transport.release.clear()
    # Align both clicks so they are genuinely concurrent; whichever wins
    # the EXECUTING claim blocks inside the fake transport while the loser
    # must be refused without a second dispatch.
    start_barrier = threading.Barrier(3)
    loser_done = threading.Event()
    boxes: list[dict] = [{}, {}]

    def worker(index: int) -> None:
        try:
            start_barrier.wait(timeout=30)
            boxes[index]["response"] = _approve(action2, school)
        except BaseException as exc:  # surfaced by asserts in main thread
            boxes[index]["error"] = exc
        finally:
            loser_done.set()

    threads = [
        threading.Thread(target=worker, args=(i,), daemon=True)
        for i in range(2)
    ]
    for thread in threads:
        thread.start()
    try:
        start_barrier.wait(timeout=30)
        assert transport.entered.wait(timeout=30), \
            "no approve reached the transport"
        # The claimant is parked in the transport, so the other click must
        # finish (409) before we release it.
        assert loser_done.wait(timeout=30), \
            "losing approve never finished while winner was in flight"
        in_flight = _approval_row(action2)
        assert in_flight["status"] == "EXECUTING", in_flight
        assert transport.calls_for(action2) == 1
    finally:
        transport.release.set()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads)
    assert all("error" not in box for box in boxes), \
        [box.get("error") for box in boxes]

    responses = [box["response"] for box in boxes]
    assert sorted(r.status_code for r in responses) == [200, 409], \
        [r.text for r in responses]
    winner = next(r for r in responses if r.status_code == 200)
    loser = next(r for r in responses if r.status_code == 409)
    assert winner.json()["status"] == "EXECUTED"
    assert loser.json()["detail"]["code"] == "EXECUTION_IN_PROGRESS", \
        loser.text

    assert len(transport.calls) == calls_before + 1
    assert transport.calls_for(action2) == 1
    assert _approval_row(action2)["status"] == "EXECUTED"
    outbox2 = _outbox_rows(action2)
    assert len(outbox2) == 1, outbox2
    assert outbox2[0]["status"] == "SUCCEEDED"
    assert _outreach_statuses(school) == ["SENT", "SENT"]

    # -- 7 (second action). Audit trail holds for the raced approval too. ---
    _assert_audit_trail(school, action2)
