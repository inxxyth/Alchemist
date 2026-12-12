"""Teacher Sector Spec Step 0 — class scoping, maker≠checker, expiry.

DB-backed (PostgreSQL required, like the grading/RBAC suites).  Synthetic
data only.  Pins docs/sector-teacher.md §3.1–§3.5:

* a teacher sees only submissions for assigned grades (fail-closed);
* a dept_head's department row widens within the department, and the
  dept_scope marker alone grants nothing;
* maker≠checker on grading publish execute (single and batch);
* 7-day lazy expiry on grading publish proposals;
* the principal/front-office assignment endpoint (tenant from session);
* teacher pending-queue pinning (grading visible, clinic filtered out,
  other-class publish proposals filtered out).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import grading_engine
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
        "PostgreSQL is not reachable; the Step 0 suites need the database. "
        "This is an environment failure, not a mocked pass."
    ),
)

PEOPLE = {
    "principal": "P-PRIN",
    "front_office": "P-FO",
    "teacher3": "P-T3",
    "teacher_none": "P-TNONE",
    "dept": "P-DEPT",
    "dept_none": "P-DEPT2",
    "teacher_dept_row": "P-TDEP",
}


def _student(main, school: str, source_id: str, grade: int) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students
                (school_id, source_student_id, first_name, last_name, gender,
                 grade_level, curriculum_track, school_name, emirate,
                 nationality, parent_full_name, parent_email, parent_phone,
                 vaccination_status, enrollment_date, is_active)
            VALUES (%s,%s,%s,'Step0','F',%s,'British','Test School','Dubai',
                    'UAE','Parent Step0','step0@example.test','+971500000099',
                    'up_to_date','2026-08-25',TRUE)
            RETURNING student_id
            """,
            (school, source_id, "Synthetic", grade),
        )
        return int(cur.fetchone()[0])


def _assessment(school: str, grade: int) -> dict:
    return grading_engine.create_assessment(
        school, created_by="seed", title=f"Maths Grade {grade}",
        subject="Maths", grade_level=grade, curriculum_track="British",
        questions=[{
            "question_no": 1, "question_type": "mcq",
            "prompt": "2 + 2 = ?", "max_marks": 1,
            "answer_key": {"options": ["3", "4", "5"], "correct": "4"},
        }],
        status="ACTIVE",
    )


def _ready_submission(school: str, assessment: dict, student_id: int) -> int:
    submission = grading_engine.ingest_submission(
        school, assessment["assessment_id"], student_id=student_id,
        answers=[{"question_no": 1, "response_text": "4"}],
    )
    graded = grading_engine.grade_submission(
        school, submission["submission_id"], actor="seed")
    assert graded["status"] in {"READY", "DRAFT"}, graded
    return int(submission["submission_id"])


@pytest.fixture()
def step0():
    import main
    import security

    grading_engine.ensure_schema(force=True)
    main._ensure_teacher_class_schema()
    main._ensure_rbac_schema()
    security.rate_limiter.reset()
    try:
        from auth_gibbon import reset_replay_cache
        reset_replay_cache()
    except Exception:
        pass

    school = f"pytest_step0_{uuid.uuid4().hex[:10]}"
    other_school = f"pytest_step0_other_{uuid.uuid4().hex[:6]}"
    students = {
        "g3a": _student(main, school, "STEP0-G3A", 3),
        "g3b": _student(main, school, "STEP0-G3B", 3),
        "g3c": _student(main, school, "STEP0-G3C", 3),
        "g3d": _student(main, school, "STEP0-G3D", 3),
        "g4": _student(main, school, "STEP0-G4", 4),
        "g5": _student(main, school, "STEP0-G5", 5),
    }
    assessments = {grade: _assessment(school, grade) for grade in (3, 4, 5)}
    submissions = {
        "g3a": _ready_submission(school, assessments[3], students["g3a"]),
        "g3b": _ready_submission(school, assessments[3], students["g3b"]),
        "g3c": _ready_submission(school, assessments[3], students["g3c"]),
        "g3d": _ready_submission(school, assessments[3], students["g3d"]),
        "g4": _ready_submission(school, assessments[4], students["g4"]),
        "g5": _ready_submission(school, assessments[5], students["g5"]),
    }
    seeded = {
        "school": school,
        "other_school": other_school,
        "students": students,
        "assessments": assessments,
        "submissions": submissions,
    }
    try:
        yield main, seeded
    finally:
        with main.get_pg_cursor() as (cur, _conn):
            for key in (school, other_school):
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (key,))
                cur.execute(
                    "DELETE FROM approval_actions WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM teacher_class_assignments WHERE school_id=%s",
                    (key,))
                for table in ("grading_reviews", "grading_runs",
                              "grading_answers", "grading_submissions",
                              "grading_questions", "grading_assessments"):
                    cur.execute(
                        f"DELETE FROM {table} WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM grade_submissions WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM students WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM role_assignments WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s", (key,))


def _client(main) -> TestClient:
    return TestClient(main.app, raise_server_exceptions=False)


def _headers(seeded: dict, role: str, person: str) -> dict[str, str]:
    return session_headers(role, seeded["school"], person_id=person)


def _assign(client: TestClient, headers: dict[str, str], person: str,
            class_ref: str, scope_kind: str = "class", **extra) -> dict:
    body = {"person_id": person, "class_ref": class_ref,
            "scope_kind": scope_kind, **extra}
    return client.post("/api/v1/grading/teacher-assignments",
                       json=body, headers=headers)


def _principal_assign(client, seeded, person, class_ref, scope_kind="class"):
    headers = _headers(seeded, "principal", PEOPLE["principal"])
    response = _assign(client, headers, person, class_ref, scope_kind)
    assert response.status_code == 200, response.text
    return response.json()["assignment"]


def _submission_ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [int(row["submission_id"])
            for row in response.json()["submissions"]]


def _list_submissions(client, headers, seeded, grade: int):
    assessment_id = seeded["assessments"][grade]["assessment_id"]
    return client.get(
        f"/api/v1/grading/assessments/{assessment_id}/submissions",
        headers=headers)


def _detail(client, headers, submission_id: int):
    return client.get(f"/api/v1/grading/submissions/{submission_id}",
                      headers=headers)


def _stage_publish(client, headers, submission_id: int) -> str:
    response = client.post(
        f"/api/v1/grading/submissions/{submission_id}/publish",
        json={}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PENDING_APPROVAL", body
    return str(body["approval_id"])


def _execute(client, headers, action_id: str, **body):
    payload = {"decision": "approve", "reviewer": "checker", **body}
    return client.post(f"/api/v1/approvals/{action_id}/execute",
                       json=payload, headers=headers)


def _audits(main, school: str, action: str) -> list[tuple[str, dict]]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE school_id=%s AND action=%s ORDER BY id",
            (school, action),
        )
        return [(str(row[0]), dict(row[1] or {})) for row in cur.fetchall()]


def _published_rows(main, school: str, submission_id: int) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM grade_submissions WHERE school_id=%s "
            "AND grading_submission_id=%s", (school, submission_id))
        return int(cur.fetchone()[0])


def _set_expires(main, action_id: str, when: datetime) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE approval_actions SET expires_at=%s WHERE action_id=%s",
            (when, action_id))


def _set_batch(main, action_id: str, batch_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE approval_actions SET payload = payload || %s::jsonb "
            "WHERE action_id=%s",
            (json.dumps({"batch_id": batch_id}), action_id))


@requires_db
def test_teacher_sees_only_assigned_grade_list_detail_review_publish(step0):
    main, seeded = step0
    client = _client(main)
    _principal_assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    principal = _headers(seeded, "principal", PEOPLE["principal"])
    sub3 = seeded["submissions"]["g3a"]
    sub4 = seeded["submissions"]["g4"]

    assert set(_submission_ids(
        _list_submissions(client, teacher, seeded, 3))) == {
            seeded["submissions"][key] for key in ("g3a", "g3b", "g3c", "g3d")}
    assert _submission_ids(_list_submissions(client, teacher, seeded, 4)) == []

    assert _detail(client, teacher, sub3).status_code == 200
    denied_detail = _detail(client, teacher, sub4)
    assert denied_detail.status_code == 404, denied_detail.text
    assert denied_detail.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"
    # No student name/detail leaks in the refusal body.
    assert "Synthetic" not in denied_detail.text

    answer3 = _detail(client, teacher, sub3).json()["submission"]["answers"][0]
    reviewed = client.post(
        f"/api/v1/grading/submissions/{sub3}/review",
        json={"answer_id": answer3["answer_id"], "decision": "ACCEPT",
              "reason": ""},
        headers=teacher)
    assert reviewed.status_code == 200, reviewed.text

    principal_sub4 = _detail(client, principal, sub4).json()["submission"]
    answer4 = principal_sub4["answers"][0]
    denied_review = client.post(
        f"/api/v1/grading/submissions/{sub4}/review",
        json={"answer_id": answer4["answer_id"], "decision": "ACCEPT",
              "reason": ""},
        headers=teacher)
    assert denied_review.status_code == 403, denied_review.text
    assert denied_review.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"

    denied_publish = client.post(
        f"/api/v1/grading/submissions/{sub4}/publish",
        json={}, headers=teacher)
    assert denied_publish.status_code == 403, denied_publish.text
    assert denied_publish.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"
    assert _published_rows(main, seeded["school"], sub4) == 0

    rows = _audits(main, seeded["school"], "CLASS_SCOPE_DENIED")
    assert rows and all(outcome == "DENIED" for outcome, _ in rows)

    # Assessment catalogue is grade-filtered for the scoped caller.
    assessments = client.get("/api/v1/grading/assessments", headers=teacher)
    listed_grades = {int(row["grade_level"])
                     for row in assessments.json()["assessments"]}
    assert listed_grades == {3}

    assert _detail(client, principal, sub4).status_code == 200


@requires_db
def test_teacher_without_assignment_fails_closed(step0):
    main, seeded = step0
    client = _client(main)
    # The school has adopted assignments (another teacher has a row), so a
    # teacher with no row of their own must see an empty class (§3.1).
    _principal_assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher_none"])

    assert _submission_ids(_list_submissions(client, teacher, seeded, 3)) == []
    denied = _detail(client, teacher, seeded["submissions"]["g3a"])
    assert denied.status_code == 404, denied.text
    assert denied.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"
    denied_publish = client.post(
        f"/api/v1/grading/submissions/{seeded['submissions']['g3a']}/publish",
        json={}, headers=teacher)
    assert denied_publish.status_code == 403, denied_publish.text
    queue = client.get("/api/v1/grading/queue?status=READY", headers=teacher)
    assert queue.status_code == 200, queue.text
    assert queue.json()["queue"] == []


@requires_db
def test_dept_head_department_scope_and_marker_alone_grants_nothing(step0):
    main, seeded = step0
    client = _client(main)
    _principal_assign(client, seeded, PEOPLE["dept"], "3,4", "department")
    _principal_assign(client, seeded, PEOPLE["teacher_dept_row"], "3,4",
                      "department")
    dept = _headers(seeded, "dept_head", PEOPLE["dept"])
    dept_none = _headers(seeded, "dept_head", PEOPLE["dept_none"])
    teacher_dept_row = _headers(seeded, "teacher", PEOPLE["teacher_dept_row"])

    for grade in (3, 4):
        ids = _submission_ids(_list_submissions(client, dept, seeded, grade))
        assert ids, f"dept head should see grade {grade}"
    assert _submission_ids(_list_submissions(client, dept, seeded, 5)) == []
    assert _detail(client, dept, seeded["submissions"]["g5"]).status_code == 404

    # Marker alone grants nothing (no assignment row).
    assert _submission_ids(
        _list_submissions(client, dept_none, seeded, 3)) == []
    assert _detail(client, dept_none,
                   seeded["submissions"]["g3a"]).status_code == 404
    # A department row on a plain teacher session is inactive without the
    # dept_scope marker.
    assert _submission_ids(
        _list_submissions(client, teacher_dept_row, seeded, 3)) == []


@requires_db
def test_self_publish_maker_checker_single_batch_and_other_approver(step0):
    main, seeded = step0
    client = _client(main)
    _principal_assign(client, seeded, PEOPLE["teacher3"], "3")
    _principal_assign(client, seeded, PEOPLE["dept"], "3,4", "department")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    dept = _headers(seeded, "dept_head", PEOPLE["dept"])
    principal = _headers(seeded, "principal", PEOPLE["principal"])
    school = seeded["school"]

    # Single: the staging teacher cannot execute their own publish.
    sub_a = seeded["submissions"]["g3a"]
    action_a = _stage_publish(client, teacher, sub_a)
    record_a = main.approval_store.get(action_a)
    assert record_a["created_by"] == PEOPLE["teacher3"]
    assert record_a["expires_at"] is not None
    ttl = record_a["expires_at"] - record_a["created_at"]
    assert timedelta(days=6) < ttl < timedelta(days=8), ttl
    refused = _execute(client, teacher, action_a)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "MAKER_CHECKER_REFUSED"
    assert _published_rows(main, school, sub_a) == 0
    rows = _audits(main, school, "PUBLISH_GRADING_RESULT")
    assert any(outcome == "MAKER_CHECKER_REFUSED" for outcome, _ in rows)
    # A dept head (not the maker) approves successfully.
    approved = _execute(client, dept, action_a)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "EXECUTED"
    assert _published_rows(main, school, sub_a) == 1

    # Batch: the same guard fires per item on the batch path.
    sub_b = seeded["submissions"]["g3b"]
    action_b = _stage_publish(client, teacher, sub_b)
    batch_id = f"batch-{uuid.uuid4().hex[:8]}"
    _set_batch(main, action_b, batch_id)
    batch = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "maker"},
        headers=teacher)
    assert batch.status_code == 200, batch.text
    items = {item["action_id"]: item for item in batch.json()["items"]}
    assert items[action_b]["status"] == "BLOCKED"
    assert items[action_b]["detail"]["code"] == "MAKER_CHECKER_REFUSED"
    assert batch.json()["counts"]["blocked"] >= 1
    assert _published_rows(main, school, sub_b) == 0
    # Principal executing someone else's staged publish still works.
    batch_ok = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "principal"},
        headers=principal)
    assert batch_ok.status_code == 200, batch_ok.text
    assert _published_rows(main, school, sub_b) == 1


@requires_db
def test_dept_head_self_publish_refused_principal_works(step0):
    main, seeded = step0
    client = _client(main)
    _principal_assign(client, seeded, PEOPLE["dept"], "3,4", "department")
    dept = _headers(seeded, "dept_head", PEOPLE["dept"])
    principal = _headers(seeded, "principal", PEOPLE["principal"])
    sub4 = seeded["submissions"]["g4"]

    action_id = _stage_publish(client, dept, sub4)
    refused = _execute(client, dept, action_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "MAKER_CHECKER_REFUSED"
    assert _published_rows(main, seeded["school"], sub4) == 0
    approved = _execute(client, principal, action_id)
    assert approved.status_code == 200, approved.text
    assert _published_rows(main, seeded["school"], sub4) == 1


@requires_db
def test_expired_publish_proposal_lazy_expiry_and_force(step0):
    main, seeded = step0
    client = _client(main)
    _principal_assign(client, seeded, PEOPLE["teacher3"], "3")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    principal = _headers(seeded, "principal", PEOPLE["principal"])
    school = seeded["school"]
    now = datetime.now(timezone.utc)

    sub_a, sub_b, sub_c, sub_d = (seeded["submissions"][key]
                                  for key in ("g3a", "g3b", "g3c", "g3d"))
    action_a = _stage_publish(client, teacher, sub_a)
    action_b = _stage_publish(client, teacher, sub_b)
    action_c = _stage_publish(client, teacher, sub_c)
    _set_expires(main, action_a, now - timedelta(days=1))
    _set_expires(main, action_b, now + timedelta(days=2))

    pending = client.get("/api/v1/approvals/pending", headers=principal)
    assert pending.status_code == 200, pending.text
    listed = {item["action_id"]: item
              for item in pending.json()["pending_actions"]}
    assert action_a not in listed
    assert listed[action_b]["expiring_soon"] is True
    assert listed[action_b]["days_until_expiry"] == 2
    assert listed[action_c]["expiring_soon"] is False
    assert listed[action_c]["days_until_expiry"] == 7

    expired = main.approval_store.get(action_a)
    assert expired["status"] == "EXPIRED"
    rows = _audits(main, school, "approval.expired")
    assert any(detail.get("action_id") == action_a for _, detail in rows)
    # The submission is re-stageable again (existing resolved path).
    current = grading_engine.get_submission(school, sub_a)
    assert current["status"] == "READY"

    # force cannot resurrect an expired proposal.
    forced = _execute(client, principal, action_a, force=True)
    assert forced.status_code == 409, forced.text
    assert _published_rows(main, school, sub_a) == 0

    # Lazy expiry on execute itself (no pending-list call first).
    action_d = _stage_publish(client, teacher, sub_d)
    _set_expires(main, action_d, now - timedelta(hours=1))
    refused = _execute(client, principal, action_d)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "APPROVAL_EXPIRED"
    assert main.approval_store.get(action_d)["status"] == "EXPIRED"
    assert _published_rows(main, school, sub_d) == 0

    # Re-send = stage a fresh proposal; the fresh one executes normally.
    restaged = _stage_publish(client, teacher, sub_a)
    assert restaged != action_a
    fresh = _execute(client, principal, action_c)
    assert fresh.status_code == 200, fresh.text
    assert _published_rows(main, school, sub_c) == 1


@requires_db
def test_assignment_endpoint_roles_tenant_and_validation(step0):
    main, seeded = step0
    client = _client(main)
    school = seeded["school"]
    principal = _headers(seeded, "principal", PEOPLE["principal"])
    front_office = _headers(seeded, "front_office", PEOPLE["front_office"])
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])

    created = _assign(client, principal, PEOPLE["teacher3"], "3")
    assert created.status_code == 200, created.text
    assert created.json()["assignment"]["school_id"] == school
    # Upsert: the same assignment again stays one row.
    again = _assign(client, principal, PEOPLE["teacher3"], "3")
    assert again.status_code == 200, again.text
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM teacher_class_assignments "
            "WHERE school_id=%s AND person_id=%s", (school, PEOPLE["teacher3"]))
        assert int(cur.fetchone()[0]) == 1

    # Front office manages assignments too (§3.1 default).
    by_office = _assign(client, front_office, PEOPLE["teacher_none"], "4")
    assert by_office.status_code == 200, by_office.text

    # A teacher (and the service identity) cannot create assignments.
    denied = _assign(client, teacher, PEOPLE["teacher_none"], "4")
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "TEACHER_ASSIGNMENT_FORBIDDEN"
    service = session_headers("service", school, person_id="service")
    denied_service = _assign(client, service, PEOPLE["teacher_none"], "4")
    assert denied_service.status_code == 403, denied_service.text
    rows = _audits(main, school, "POST /api/v1/grading/teacher-assignments")
    assert any(outcome == "teacher_class_assignment_denied"
               for outcome, _ in rows)

    # Cross-school is impossible: tenant comes from the session only, even
    # if the body tries to name another school.
    cross = _assign(client, principal, "P-CROSS", "5",
                    school_id=seeded["other_school"])
    assert cross.status_code == 200, cross.text
    assert cross.json()["assignment"]["school_id"] == school
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM teacher_class_assignments "
            "WHERE school_id=%s", (seeded["other_school"],))
        assert int(cur.fetchone()[0]) == 0

    invalid = _assign(client, principal, PEOPLE["teacher3"], "Moon")
    assert invalid.status_code == 400, invalid.text
    assert invalid.json()["detail"]["code"] == "INVALID_CLASS_REF"
    bad_scope = _assign(client, principal, PEOPLE["teacher3"], "3", "school")
    assert bad_scope.status_code == 400, bad_scope.text

    listed = client.get("/api/v1/grading/teacher-assignments",
                        headers=principal)
    assert listed.status_code == 200, listed.text
    people_listed = {row["person_id"] for row in listed.json()["assignments"]}
    assert {PEOPLE["teacher3"], PEOPLE["teacher_none"], "P-CROSS"} <= people_listed
    own = client.get("/api/v1/grading/teacher-assignments", headers=teacher)
    assert own.status_code == 200, own.text
    assert {row["person_id"] for row in own.json()["assignments"]} == {
        PEOPLE["teacher3"]}
    nurse = _headers(seeded, "nurse", "P-NURSE")
    assert client.get("/api/v1/grading/teacher-assignments",
                      headers=nurse).status_code == 403


@requires_db
def test_pending_queue_pinning_grading_visible_clinic_filtered(step0):
    main, seeded = step0
    client = _client(main)
    school = seeded["school"]
    _principal_assign(client, seeded, PEOPLE["teacher3"], "3")
    _principal_assign(client, seeded, PEOPLE["dept"], "3,4", "department")
    teacher = _headers(seeded, "teacher", PEOPLE["teacher3"])
    dept = _headers(seeded, "dept_head", PEOPLE["dept"])
    principal = _headers(seeded, "principal", PEOPLE["principal"])

    def stage_publish(submission_id: int) -> str:
        staged = grading_engine.publish_submission(
            school, submission_id, actor=PEOPLE["principal"],
            approval_store=main.approval_store)
        assert staged["status"] == "PENDING_APPROVAL"
        return str(staged["approval_id"])

    publish3 = stage_publish(seeded["submissions"]["g3a"])
    publish4 = stage_publish(seeded["submissions"]["g4"])
    clinic_id = main.approval_store.stage(
        "APPLY_CLINIC_ATTENDANCE_EFFECT", "WRITE", "clinic queue pin",
        {"school_id": school, "clinic_episode_id": 99})

    def listed_ids(headers) -> set[str]:
        body = client.get("/api/v1/approvals/pending", headers=headers)
        assert body.status_code == 200, body.text
        return {item["action_id"] for item in body.json()["pending_actions"]}

    # Teacher: grading domain visible, clinic filtered out (already pinned
    # by test_rbac_matrix) — and, extended here, only their class's publish.
    teacher_listed = listed_ids(teacher)
    assert publish3 in teacher_listed
    assert publish4 not in teacher_listed
    assert clinic_id not in teacher_listed
    # Dept head: both department publish proposals, still no clinic.
    dept_listed = listed_ids(dept)
    assert {publish3, publish4} <= dept_listed
    assert clinic_id not in dept_listed
    # Principal sees the whole queue.
    principal_listed = listed_ids(principal)
    assert {publish3, publish4, clinic_id} <= principal_listed
