"""Teacher Sector Step 3 — daily class update (backend, docs/sector-teacher.md §6).

DB-backed (PostgreSQL required, like the Step 0 suite). Synthetic data only.
Transports are faked; no network call and no real parent message is made.

Pins the frozen contract for ``POST /api/v1/grading/class-update/stage``:
one family-domain approval at stage time, zero sends, zero outbox rows;
execution only through the existing approved dispatch (per-recipient
outbox rows, replay-safe), with WhatsApp consent + curfew gates reused.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import curfew_guard
import main
from alan import curfew_release_worker as worker
from alan import whatsapp as alan_whatsapp
from rbac_test_support import session_headers


def _db_available() -> bool:
    try:
        import psycopg2
        from db_config import PG_CONFIG

        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=2)
        try:
            return True
        finally:
            conn.close()
    except Exception:
        return False


DB_AVAILABLE = _db_available()
requires_db = pytest.mark.skipif(
    not DB_AVAILABLE,
    reason=(
        "PostgreSQL is not reachable; the Step 3 suite needs the database. "
        "This is an environment failure, not a mocked pass."
    ),
)

PEOPLE = {
    "principal": "P-PRIN",
    "front_office": "P-FO",
    "vp": "P-VP",
    "teacher3": "P-T3",
    "teacher_none": "P-TNONE",
    "dept": "P-DEPT",
    "teacher_dept_row": "P-TDEP",
}

#: 12:00 GST — outside the curfew window, stable all day.
OPEN_WINDOW = datetime(2026, 11, 21, 8, 0, tzinfo=timezone.utc)
#: 21:00 GST — inside the curfew window; next release is 07:00 GST.
NIGHT_WINDOW = datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc)
RELEASE_AT = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)

STAGE_PATH = "/api/v1/grading/class-update/stage"
STAGE_ACTION = "POST /api/v1/grading/class-update/stage"


def _student(main_mod, school: str, source_id: str, first: str, last: str,
             grade: int, email: str, phone: str) -> int:
    with main_mod.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students
                (school_id, source_student_id, first_name, last_name, gender,
                 grade_level, curriculum_track, school_name, emirate,
                 nationality, parent_full_name, parent_email, parent_phone,
                 vaccination_status, enrollment_date, is_active)
            VALUES (%s,%s,%s,%s,'F',%s,'British','Test School','Dubai',
                    'UAE','Parent Test',%s,%s,'up_to_date','2026-08-25',TRUE)
            RETURNING student_id
            """,
            (school, source_id, first, last, grade, email, phone),
        )
        return int(cur.fetchone()[0])


def _grant_consent(school_id: str, student_id: int,
                   slug: str = alan_whatsapp.CONSENT_POLICY_SLUG) -> None:
    expires = datetime.now(timezone.utc) + timedelta(days=30)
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


@pytest.fixture()
def seeded():
    import security

    main._ensure_teacher_class_schema()
    main._ensure_rbac_schema()
    security.rate_limiter.reset()
    try:
        from auth_gibbon import reset_replay_cache
        reset_replay_cache()
    except Exception:
        pass

    school = f"pytest_classupd_{uuid.uuid4().hex[:10]}"
    students = {
        # Grade 3 siblings sharing one guardian contact (one recipient).
        "g3a": _student(main, school, "CU-G3A", "Amiratest", "Zaytoun", 3,
                        "fam1@example.test", "+971500000001"),
        "g3b": _student(main, school, "CU-G3B", "Omartest", "Zaytoun", 3,
                        "fam1@example.test", "+971500000001"),
        "g3c": _student(main, school, "CU-G3C", "Lailatest", "Haddad", 3,
                        "fam2@example.test", "+971500000002"),
        # Grade 3 with no usable guardian contact on either channel.
        "g3d": _student(main, school, "CU-G3D", "Nourtest", "Mansour", 3,
                        "not-an-email", "123"),
        # Grade 4: outside the Grade-3 teacher's scope.
        "g4": _student(main, school, "CU-G4", "Karimtest", "Aziz", 4,
                       "fam3@example.test", "+971500000003"),
    }
    data = {"school": school, "students": students}
    try:
        yield main, data
    finally:
        with main.get_pg_cursor() as (cur, _conn):
            for key in (school,):
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (key,))
                cur.execute(
                    "DELETE FROM action_outbox WHERE action_id IN "
                    "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
                    (key,))
                cur.execute(
                    "DELETE FROM approval_actions WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM teacher_class_assignments WHERE school_id=%s",
                    (key,))
                cur.execute(
                    "DELETE FROM consent_tokens WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM students WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM role_assignments WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s", (key,))


@pytest.fixture()
def open_curfew():
    real = curfew_guard.evaluate_curfew_window

    def frozen(now_utc=None, **kwargs):
        return real(OPEN_WINDOW, **kwargs)

    with patch.object(curfew_guard, "evaluate_curfew_window", frozen):
        yield


def _night_curfew():
    real = curfew_guard.evaluate_curfew_window

    def frozen(now_utc=None, **kwargs):
        return real(NIGHT_WINDOW, **kwargs)

    return patch.object(curfew_guard, "evaluate_curfew_window", frozen)


def _client(main_mod) -> TestClient:
    return TestClient(main_mod.app, raise_server_exceptions=False)


def _headers(seeded_data: dict, role: str, person: str) -> dict[str, str]:
    return session_headers(role, seeded_data["school"], person_id=person)


def _assign(client, seeded_data, person, class_ref, scope_kind="class"):
    headers = _headers(seeded_data, "principal", PEOPLE["principal"])
    response = client.post(
        "/api/v1/grading/teacher-assignments",
        json={"person_id": person, "class_ref": class_ref,
              "scope_kind": scope_kind},
        headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["assignment"]


def _stage(client, headers, **body):
    payload = {"grade_level": "3", "channel": "email",
               "bullets": ["Homework: pages 10 to 12.",
                           "School trip permission slips are due on Friday."]}
    payload.update(body)
    return client.post(STAGE_PATH, json=payload, headers=headers)


def _execute(client, headers, action_id: str, **body):
    payload = {"decision": "approve", "reviewer": "checker", **body}
    return client.post(f"/api/v1/approvals/{action_id}/execute",
                       json=payload, headers=headers)


def _count(main_mod, sql: str, params: tuple) -> int:
    with main_mod.get_pg_cursor() as (cur, _conn):
        cur.execute(sql, params)
        return int(cur.fetchone()[0])


def _approval_count(main_mod, school: str) -> int:
    return _count(main_mod,
                  "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s",
                  (school,))


def _outbox_count(main_mod, school: str) -> int:
    return _count(main_mod,
                  "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
                  "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
                  (school,))


def _audits(main_mod, school: str, action: str) -> list[tuple[str, dict]]:
    with main_mod.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE school_id=%s AND action=%s ORDER BY id",
            (school, action))
        return [(str(r[0]), dict(r[1] or {})) for r in cur.fetchall()]


def _fake_email(calls: list):
    def fake(payload, **kwargs):
        calls.append({"payload": dict(payload),
                      "approval_id": kwargs.get("approval_id")})
        return {"table": "syntheticMessage", "id": f"SYN-{len(calls)}",
                "channel": "email", "simulated": False, "idempotent": False}
    return fake


def _fake_whatsapp(calls: list):
    def fake(payload, **kwargs):
        calls.append({"payload": dict(payload),
                      "approval_id": kwargs.get("approval_id")})
        return {"table": "whatsappCloud", "channel": "whatsapp",
                "message_id": f"wamid.CU.{len(calls)}",
                "template": None, "provider_response": {},
                "truncated": False, "idempotent": False}
    return fake


def _explode(*args, **kwargs):  # pragma: no cover - must never run
    raise AssertionError("the wrong transport must never be called")


# ---------------------------------------------------------------------------
# Stage: happy path, name scan, limits, scope
# ---------------------------------------------------------------------------

@requires_db
def test_stage_email_happy_path_one_pending_zero_sends(seeded):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])

    email_calls: list = []
    wa_calls: list = []
    with patch.object(main_mod.mail_transport, "deliver", _fake_email(email_calls)), \
            patch.object(main_mod.messaging, "deliver_whatsapp", _fake_whatsapp(wa_calls)):
        staged = _stage(client, teacher, bullets=[
            "  Homework: pages 10 to 12.  ",
            "School trip permission slips are due on Friday.",
        ])
    assert staged.status_code == 200, staged.text
    body = staged.json()
    assert body["status"] == "OK", body
    assert body["domain"] == "family", body
    assert body["channel"] == "email", body
    # Two guardian contacts (siblings share one); three students reachable.
    assert body["recipient_count"] == 2, body
    assert body["student_count"] == 3, body
    assert body["message"] == "waiting for approval — nothing sent yet", body

    record = main_mod.approval_store.get(str(body["approval_id"]))
    assert record["status"] == "PENDING_HUMAN_APPROVAL", record
    assert record["action"] == "SEND_CAMPAIGN", record
    assert record["domain"] == "family", record
    assert record["created_by"] == PEOPLE["teacher3"], record
    payload = record["payload"]
    assert payload["kind"] == "daily_class_update", payload
    assert payload["grade_level"] == "3", payload
    assert payload["channel"] == "email", payload
    assert payload["priority"] == "ROUTINE", payload
    assert payload["bullets"] == [
        "Homework: pages 10 to 12.",
        "School trip permission slips are due on Friday.",
    ], payload
    assert "Homework: pages 10 to 12." in payload["body"], payload
    assert len(payload["recipients"]) == 2, payload
    assert payload["recipient_count"] == 2, payload
    assert "consent_policy_slug" not in payload, payload

    assert _approval_count(main_mod, school) == 1
    assert _outbox_count(main_mod, school) == 0
    assert email_calls == [] and wa_calls == []


@requires_db
def test_bullet_naming_a_scoped_student_is_refused(seeded):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])

    for bullet in ("Please congratulate Amiratest on the reading award.",
                   "Well done Omartest Zaytoun this week."):
        refused = _stage(client, teacher, bullets=[bullet])
        assert refused.status_code == 400, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "DAILY_UPDATE_STUDENT_NAMED", detail
        assert "nothing was staged" in detail["detail"].lower(), detail
        # The refusal never echoes the student's name back.
        assert "Amiratest" not in refused.text
        assert "Omartest" not in refused.text
    assert _approval_count(main_mod, school) == 0
    assert _outbox_count(main_mod, school) == 0
    rows = _audits(main_mod, school, STAGE_ACTION)
    assert any(outcome == "REFUSED" for outcome, _ in rows)

    # A name from another grade is outside this update's scoped scan.
    ok = _stage(client, teacher,
                bullets=["Karimtest joins us for assembly on Thursday."])
    assert ok.status_code == 200, ok.text
    assert _approval_count(main_mod, school) == 1


@requires_db
def test_bullet_limits(seeded):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])

    bad_bullets = [
        [],                                            # too few
        ["Item %d." % i for i in range(11)],           # too many
        ["   "],                                       # empty after trim
        ["x" * 281],                                   # too long
    ]
    for bullets in bad_bullets:
        refused = _stage(client, teacher, bullets=bullets)
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"]["code"] == \
            "DAILY_UPDATE_BULLETS_INVALID", refused.text
    assert _approval_count(main_mod, school) == 0
    assert _outbox_count(main_mod, school) == 0

    at_limit = _stage(client, teacher, bullets=["x" * 280])
    assert at_limit.status_code == 200, at_limit.text


@requires_db
def test_out_of_scope_grade_and_unassigned_teacher_refused(seeded):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    _assign(client, data, PEOPLE["dept"], "3,4", "department")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])
    teacher_none = _headers(data, "teacher", PEOPLE["teacher_none"])
    principal = _headers(data, "principal", PEOPLE["principal"])

    wrong_grade = _stage(client, teacher, grade_level="4")
    assert wrong_grade.status_code == 403, wrong_grade.text
    assert wrong_grade.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"

    unassigned = _stage(client, teacher_none)
    assert unassigned.status_code == 403, unassigned.text
    assert unassigned.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"

    # A department row without the dept_head session marker grants nothing.
    _assign(client, data, PEOPLE["teacher_dept_row"], "3,4", "department")
    plain = _headers(data, "teacher", PEOPLE["teacher_dept_row"])
    assert _stage(client, plain).status_code == 403

    # Dept head with the department row may stage for Grade 4.
    dept = _headers(data, "dept_head", PEOPLE["dept"])
    dept_ok = _stage(client, dept, grade_level="4")
    assert dept_ok.status_code == 200, dept_ok.text
    assert dept_ok.json()["recipient_count"] == 1
    assert dept_ok.json()["student_count"] == 1

    # Unrestricted caller, grade with no students: typed empty refusal.
    empty = _stage(client, principal, grade_level="9")
    assert empty.status_code == 409, empty.text
    assert empty.json()["detail"]["code"] == "DAILY_UPDATE_NO_RECIPIENTS"

    # Only the dept-head Grade-4 staging created an approval.
    assert _approval_count(main_mod, school) == 1
    assert _outbox_count(main_mod, school) == 0


# ---------------------------------------------------------------------------
# WhatsApp: consent slug, execute exactly once, replay no-op
# ---------------------------------------------------------------------------

@requires_db
def test_whatsapp_without_resolvable_consent_slug_refused(seeded, monkeypatch):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])
    monkeypatch.setattr(main_mod.alan_whatsapp, "CONSENT_POLICY_SLUG", "")
    monkeypatch.delenv("MSOE_WHATSAPP_CONSENT_POLICY_SLUG", raising=False)

    refused = _stage(client, teacher, channel="whatsapp")
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "WHATSAPP_CONSENT_POLICY_REQUIRED", detail
    assert detail["refusal_code"] == "CONSENT_POLICY_MISSING", detail
    assert _approval_count(main_mod, school) == 0
    assert _outbox_count(main_mod, school) == 0
    rows = _audits(main_mod, school, STAGE_ACTION)
    assert any(outcome == "REFUSED" for outcome, _ in rows)


@requires_db
def test_whatsapp_execute_per_recipient_once_then_replay_noop(seeded, open_curfew):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])
    front_office = _headers(data, "front_office", PEOPLE["front_office"])
    for key in ("g3a", "g3b", "g3c"):
        _grant_consent(school, data["students"][key])

    staged = _stage(
        client, teacher, channel="whatsapp",
        consent_policy_slug=alan_whatsapp.CONSENT_POLICY_SLUG)
    assert staged.status_code == 200, staged.text
    body = staged.json()
    assert body["channel"] == "whatsapp", body
    assert body["recipient_count"] == 2 and body["student_count"] == 3, body
    action_id = str(body["approval_id"])

    record = main_mod.approval_store.get(action_id)
    payload = record["payload"]
    assert payload["consent_policy_slug"] == \
        alan_whatsapp.CONSENT_POLICY_SLUG, payload
    # No registry template is staged for a daily update: the template
    # registry has no daily-update stage/body variable, so the send uses
    # the existing plain-text WhatsApp path (as SEND_FAMILY_DIGEST does).
    assert "provider_template" not in payload, payload
    assert _outbox_count(main_mod, school) == 0

    wa_calls: list = []
    with patch.object(main_mod.messaging, "deliver_whatsapp",
                      _fake_whatsapp(wa_calls)), \
            patch.object(main_mod.mail_transport, "deliver", _explode):
        executed = _execute(client, front_office, action_id)
    assert executed.status_code == 200, executed.text
    result = executed.json()["executed_result"]
    assert result["sent"] == 2 and result["failed_count"] == 0, result
    assert result["recipient_count"] == 2, result
    assert len(wa_calls) == 2, wa_calls
    # One call per guardian phone, each bound to this approval.
    tos = {str(c["payload"]["to"]) for c in wa_calls}
    assert tos == {"+971500000001", "+971500000002"}, tos
    assert all(str(c["approval_id"]).startswith(action_id) for c in wa_calls)
    assert all("Homework: pages 10 to 12." in c["payload"]["body"]
               for c in wa_calls)
    assert _outbox_count(main_mod, school) == 2
    targets = _count(main_mod,
                     "SELECT COUNT(*) FROM action_outbox WHERE action_id=%s "
                     "AND target='whatsappCloud' AND status='SUCCEEDED'",
                     (action_id,))
    assert targets == 2

    # Replay: stored result, no second provider call.
    with patch.object(main_mod.messaging, "deliver_whatsapp",
                      _fake_whatsapp(wa_calls)), \
            patch.object(main_mod.mail_transport, "deliver", _explode):
        replayed = _execute(client, front_office, action_id)
    assert replayed.status_code == 200, replayed.text
    assert len(wa_calls) == 2, wa_calls
    assert _outbox_count(main_mod, school) == 2


# ---------------------------------------------------------------------------
# Execute gates: family scope, maker-checker decision, curfew
# ---------------------------------------------------------------------------

@requires_db
def test_teacher_creator_scope_refused_front_office_vp_and_principal_work(
        seeded, open_curfew):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])
    front_office = _headers(data, "front_office", PEOPLE["front_office"])
    vp = _headers(data, "vice_principal", PEOPLE["vp"])
    principal = _headers(data, "principal", PEOPLE["principal"])

    staged = _stage(client, teacher)
    assert staged.status_code == 200, staged.text
    action_id = str(staged.json()["approval_id"])

    email_calls: list = []
    with patch.object(main_mod.mail_transport, "deliver",
                      _fake_email(email_calls)), \
            patch.object(main_mod.messaging, "deliver_whatsapp", _explode):
        # The staging teacher holds no family:approve scope.
        refused = _execute(client, teacher, action_id)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"]["code"] == "SCOPE_DENIED"
        assert email_calls == []
        assert main_mod.approval_store.get(action_id)["status"] == \
            "PENDING_HUMAN_APPROVAL"
        assert _outbox_count(main_mod, school) == 0

        approved = _execute(client, front_office, action_id)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "EXECUTED"
    assert len(email_calls) == 2, email_calls
    assert {c["payload"]["to"] for c in email_calls} == \
        {"fam1@example.test", "fam2@example.test"}

    # A VP can stage and a front-office approver can execute it.
    vp_staged = _stage(client, vp)
    assert vp_staged.status_code == 200, vp_staged.text
    vp_action = str(vp_staged.json()["approval_id"])
    email_calls = []
    with patch.object(main_mod.mail_transport, "deliver",
                      _fake_email(email_calls)):
        vp_executed = _execute(client, front_office, vp_action)
    assert vp_executed.status_code == 200, vp_executed.text
    assert len(email_calls) == 2

    # Maker≠checker is grading-publish-only in the pilot (spec §10:
    # generalising it beyond grading publish is explicitly out). A
    # principal who staged a daily update may execute it; the family
    # scope gate above is what blocks the teacher-creator.
    principal_staged = _stage(client, principal)
    assert principal_staged.status_code == 200, principal_staged.text
    principal_action = str(principal_staged.json()["approval_id"])
    assert main_mod.approval_store.get(principal_action)["created_by"] == \
        PEOPLE["principal"]
    email_calls = []
    with patch.object(main_mod.mail_transport, "deliver",
                      _fake_email(email_calls)):
        own = _execute(client, principal, principal_action)
    assert own.status_code == 200, own.text
    assert len(email_calls) == 2


@requires_db
def test_curfew_night_freeze_defers_then_worker_releases(seeded):
    main_mod, data = seeded
    client = _client(main_mod)
    school = data["school"]
    _assign(client, data, PEOPLE["teacher3"], "3")
    teacher = _headers(data, "teacher", PEOPLE["teacher3"])
    front_office = _headers(data, "front_office", PEOPLE["front_office"])

    staged = _stage(client, teacher)
    assert staged.status_code == 200, staged.text
    action_id = str(staged.json()["approval_id"])

    email_calls: list = []
    with _night_curfew(), \
            patch.object(main_mod.mail_transport, "deliver",
                         _fake_email(email_calls)), \
            patch.object(main_mod.messaging, "deliver_whatsapp", _explode):
        deferred = _execute(client, front_office, action_id)
    assert deferred.status_code == 202, deferred.text
    body = deferred.json()
    assert body["status"] == "PENDING_RELEASE", body
    assert body["deferred"] is True, body
    assert body["release_at"] == RELEASE_AT.isoformat(), body
    assert "nothing has been sent" in body["message"].lower(), body
    record = main_mod.approval_store.get(action_id)
    assert record["status"] == "PENDING_RELEASE", record
    assert email_calls == []
    assert _outbox_count(main_mod, school) == 0

    # The existing curfew worker releases it at 07:00 GST, once.
    with patch.object(main_mod.mail_transport, "deliver",
                      _fake_email(email_calls)):
        summary = worker.release_due(now=RELEASE_AT)
    assert summary["released"] == 1, summary
    assert len(email_calls) == 2, email_calls
    assert {c["payload"]["to"] for c in email_calls} == \
        {"fam1@example.test", "fam2@example.test"}
    assert main_mod.approval_store.get(action_id)["status"] == "EXECUTED"
    assert _outbox_count(main_mod, school) == 2
