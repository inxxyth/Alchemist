"""Teacher Sector Step 2b — sampled bulk moderation + batch publish + export.

DB-backed (PostgreSQL required, like the Step 0 / Step 2a suites).
Synthetic data only.  Pins docs/sector-teacher.md §5.5–§5.6:

* batch creation samples flagged outliers + extremes first, then a seeded
  random fill to >=20% (min 5) per assessment, deterministically;
* the maker cannot review their own sample and only
  dept_head/principal/headmaster/admin may review at all; confirm and
  adjust record per-row decisions (adjust rewrites the draft score);
* publish-request is blocked until the sample is complete, then stages
  every eligible submission with ``payload.batch_id`` so execute-batch
  runs it — with Step 0 maker≠checker refusing the creating teacher;
* export contains published rows in scope only, as CSV and XLSX.
"""

from __future__ import annotations

import csv
import io
import os
import uuid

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
        "PostgreSQL is not reachable; the moderation suites need the "
        "database. This is an environment failure, not a mocked pass."
    ),
)

PEOPLE = {
    "principal": "P-MOD-PRIN",
    "teacher3": "P-MOD-T3",
    "teacher_other": "P-MOD-TOTHER",
    "dept": "P-MOD-DEPT",
}

HEADERS = ["Student Name", "Student ID", "Maths"]
# 50..58 plus a 0: the 0 is a >2SD outlier and the bottom extreme; 58/57/56
# are the top extremes and 50/51 the remaining bottom extremes.
GRADE3_MARKS = [50, 51, 52, 53, 54, 55, 56, 57, 58, 0]
GRADE3_NAMES = [f"Stu{index:02d}" for index in range(1, 11)]


def _student(main, school: str, source_id: str, first: str, grade: int) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students
                (school_id, source_student_id, first_name, last_name, gender,
                 grade_level, curriculum_track, school_name, emirate,
                 nationality, parent_full_name, parent_email, parent_phone,
                 vaccination_status, enrollment_date, is_active)
            VALUES (%s,%s,%s,'ModTest','F',%s,'British','Test School','Dubai',
                    'UAE','Parent Mod','mod@example.test','+971500000077',
                    'up_to_date','2026-08-25',TRUE)
            RETURNING student_id
            """,
            (school, source_id, first, grade),
        )
        return int(cur.fetchone()[0])


@pytest.fixture()
def moderation():
    import main
    import security

    grading_engine.ensure_schema(force=True)
    main._ensure_teacher_class_schema()
    main._ensure_markbook_schema()
    if hasattr(main, "_ensure_moderation_schema"):
        main._ensure_moderation_schema()
    main._ensure_rbac_schema()
    security.rate_limiter.reset()
    try:
        from auth_gibbon import reset_replay_cache
        reset_replay_cache()
    except Exception:
        pass

    school = f"pytest_mod_{uuid.uuid4().hex[:10]}"
    students = {}
    for index, name in enumerate(GRADE3_NAMES, start=1):
        students[name] = _student(
            main, school, f"MOD-G3-{index:02d}", name, 3)
    students["Gita"] = _student(main, school, "MOD-G4-1", "Gita", 4)
    seeded = {"school": school, "students": students}
    try:
        yield main, seeded
    finally:
        with main.get_pg_cursor() as (cur, _conn):
            for key in (school,):
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (key,))
                cur.execute(
                    "DELETE FROM approval_actions WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM moderation_reviews WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM moderation_batches WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM markbook_check_suppressions "
                    "WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM markbook_mappings WHERE school_id=%s", (key,))
                cur.execute(
                    "DELETE FROM teacher_class_assignments "
                    "WHERE school_id=%s", (key,))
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


def _teacher(seeded: dict, person: str = PEOPLE["teacher3"]) -> dict[str, str]:
    return _headers(seeded, "teacher", person)


def _dept(seeded: dict) -> dict[str, str]:
    return _headers(seeded, "dept_head", PEOPLE["dept"])


def _principal(seeded: dict) -> dict[str, str]:
    return _headers(seeded, "principal", PEOPLE["principal"])


def _assign(client: TestClient, seeded: dict, person: str, class_ref: str,
            scope_kind: str = "class") -> None:
    response = client.post(
        "/api/v1/grading/teacher-assignments",
        json={"person_id": person, "class_ref": class_ref,
              "scope_kind": scope_kind},
        headers=_principal(seeded))
    assert response.status_code == 200, response.text


def _assign_grade3(client: TestClient, seeded: dict) -> None:
    _assign(client, seeded, PEOPLE["teacher3"], "3")


def _assign_dept(client: TestClient, seeded: dict) -> None:
    _assign(client, seeded, PEOPLE["dept"], "3,4", "department")


def _row(name: str, source_id: str, mark) -> dict:
    return {"student_name": f"{name} ModTest", "student_id": source_id,
            "marks": {"2": str(mark)}}


def _confirm_maths(client, headers_auth, rows) -> dict:
    response = client.post(
        "/api/v1/grading/markbook/import/confirm",
        json={
            "filename": "marks.xlsx",
            "headers": HEADERS,
            "mapping": {"name_column": 0, "id_column": 1,
                        "mark_column_ids": [2]},
            "rows": rows,
            "save_mapping": False,
            "assessment_titles": {},
        },
        headers=headers_auth)
    assert response.status_code == 200, response.text
    return response.json()


def _seed_grade3_maths(client, seeded: dict) -> None:
    _assign_grade3(client, seeded)
    rows = [
        _row(name, f"MOD-G3-{index:02d}", mark)
        for index, (name, mark) in enumerate(
            zip(GRADE3_NAMES, GRADE3_MARKS), start=1)
    ]
    body = _confirm_maths(client, _teacher(seeded), rows)
    assert body["created_submissions"] == 10, body


def _grid(client, headers_auth, grade: str = "3") -> dict:
    response = client.get("/api/v1/grading/markbook/grid",
                          params={"grade_level": grade}, headers=headers_auth)
    assert response.status_code == 200, response.text
    return response.json()


def _maths_assessment_id(client, headers_auth, seeded: dict) -> int:
    grid = _grid(client, headers_auth)
    titles = {a["title"]: a["assessment_id"] for a in grid["assessments"]}
    return int(titles["Maths"])


def _cells_by_name(client, headers_auth, seeded: dict) -> dict[str, dict]:
    grid = _grid(client, headers_auth)
    assessment_id = str(_maths_assessment_id(client, headers_auth, seeded))
    return {
        student["name"]: student["cells"][assessment_id]
        for student in grid["students"]
    }


def _create_batch(client, headers_auth, assessment_id: int, *,
                  seed: str = "mod-seed-1") -> dict:
    response = client.post(
        "/api/v1/grading/markbook/moderation/batches",
        json={"grade_level": 3, "assessment_ids": [assessment_id],
              "seed": seed},
        headers=headers_auth)
    assert response.status_code == 200, response.text
    return response.json()


def _batch_detail(client, headers_auth, batch_id: str) -> dict:
    response = client.get(
        f"/api/v1/grading/markbook/moderation/batches/{batch_id}",
        headers=headers_auth)
    assert response.status_code == 200, response.text
    return response.json()


def _review(client, headers_auth, batch_id: str, answer_id: int, *,
            decision: str = "confirm", **extra):
    body = {"answer_id": answer_id, "decision": decision, **extra}
    return client.post(
        f"/api/v1/grading/markbook/moderation/batches/{batch_id}/reviews",
        json=body, headers=headers_auth)


def _confirm_all(client, headers_auth, batch_id: str) -> None:
    detail = _batch_detail(client, headers_auth, batch_id)
    for item in detail["items"]:
        if item.get("reviewer_id"):
            continue
        response = _review(client, headers_auth, batch_id,
                           item["answer_id"], decision="confirm")
        assert response.status_code == 200, response.text


def _audits(main, school: str, action: str) -> list[tuple[str, dict]]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT outcome, detail FROM audit_log "
            "WHERE school_id=%s AND action=%s ORDER BY id",
            (school, action))
        return [(str(row[0]), dict(row[1] or {})) for row in cur.fetchall()]


def _publish_one(main, client, seeded: dict, executor_headers,
                 submission_id: int, actor: str) -> None:
    staged = grading_engine.publish_submission(
        seeded["school"], submission_id, actor=actor,
        approval_store=main.approval_store)
    assert staged["status"] == "PENDING_APPROVAL", staged
    executed = client.post(
        f"/api/v1/approvals/{staged['approval_id']}/execute",
        json={"decision": "approve", "reviewer": "checker"},
        headers=executor_headers)
    assert executed.status_code == 200, executed.text


def test_sampling_helper_random_fill_priority_and_determinism():
    rows = [{
        "submission_id": 1000 + i, "answer_id": 2000 + i,
        "student_id": 3000 + i, "assessment_id": 7, "score": float(40 + i),
    } for i in range(40)]
    sample = grading_engine._moderation_compute_sample(rows, [7], "seed-1")
    # 40 eligible: target = max(ceil(20%)=8, 5) = 8; extremes give 6, the
    # seeded random fill adds exactly 2, none flagged (uniform spread).
    assert len(sample) == 8
    assert {item["reason"] for item in sample} == {"extreme", "random"}
    assert sum(1 for item in sample if item["reason"] == "random") == 2
    assert {item["score"] for item in sample
            if item["reason"] == "extreme"} == {
        40.0, 41.0, 42.0, 77.0, 78.0, 79.0}
    assert grading_engine._moderation_compute_sample(
        rows, [7], "seed-1") == sample

    outlier_rows = [{
        "submission_id": 1000 + i, "answer_id": 2000 + i,
        "student_id": 3000 + i, "assessment_id": 7, "score": float(value),
    } for i, value in enumerate([50, 51, 52, 53, 54, 55, 56, 57, 58, 0])]
    outlier_sample = grading_engine._moderation_compute_sample(
        outlier_rows, [7], "seed-1")
    by_score = {item["score"]: item for item in outlier_sample}
    # The 0 is both an outlier and the bottom extreme: flagged wins.
    assert by_score[0.0]["reason"] == "flagged"
    assert by_score[58.0]["reason"] == "extreme"
    assert len(outlier_sample) >= 5


@requires_db
def test_batch_creation_sample_flagged_extremes_and_deterministic_seed(moderation):
    main, seeded = moderation
    client = _client(main)
    _seed_grade3_maths(client, seeded)
    teacher = _teacher(seeded)
    assessment_id = _maths_assessment_id(client, teacher, seeded)
    cells = _cells_by_name(client, teacher, seeded)

    created = _create_batch(client, teacher, assessment_id)
    assert created["status"] == "COLLECTING"
    assert created["seed"] == "mod-seed-1"
    assert created["grade_level"] == 3
    assert created["total_submissions"] == 10
    assert created["reviewed_count"] == 0
    assert created["sample_size"] == len(created["sample"])
    # >=20% of 10 and >= min-5 rule; extremes are 6 distinct rows here.
    assert created["sample_size"] >= max(5, -(-10 // 5))
    answer_ids = [item["answer_id"] for item in created["sample"]]
    assert len(set(answer_ids)) == len(answer_ids)
    for item in created["sample"]:
        assert set(item) >= {
            "submission_id", "answer_id", "student_id", "assessment_id",
            "score", "reason"}
        assert item["assessment_id"] == assessment_id
        assert item["reason"] in {"flagged", "random", "extreme"}

    by_student = {item["student_id"]: item for item in created["sample"]}
    outlier = by_student[seeded["students"]["Stu10"]]
    assert outlier["answer_id"] == cells["Stu10 ModTest"]["answer_id"]
    assert outlier["reason"] == "flagged"
    assert by_student[seeded["students"]["Stu09"]]["reason"] == "extreme"
    assert by_student[seeded["students"]["Stu01"]]["reason"] == "extreme"
    assert by_student[seeded["students"]["Stu02"]]["reason"] == "extreme"

    # Deterministic re-create with the same seed: identical sample.
    again = _create_batch(client, teacher, assessment_id)
    assert again["batch_id"] != created["batch_id"]
    assert again["sample"] == created["sample"]

    listed = client.get(
        "/api/v1/grading/markbook/moderation/batches",
        params={"grade_level": "3"}, headers=teacher)
    assert listed.status_code == 200, listed.text
    listed_ids = {row["batch_id"] for row in listed.json()["batches"]}
    assert {created["batch_id"], again["batch_id"]} <= listed_ids

    detail = _batch_detail(client, teacher, created["batch_id"])
    assert detail["status"] == "COLLECTING"
    assert len(detail["items"]) == created["sample_size"]
    stored = [{
        "submission_id": item["submission_id"],
        "answer_id": item["answer_id"],
        "student_id": item["student_id"],
        "assessment_id": item["assessment_id"],
        "score": item["score"],
        "reason": item["reason"],
    } for item in detail["items"]]
    assert stored == created["sample"]
    assert detail["progress"]["reviewed_count"] == 0
    assert detail["progress"]["complete"] is False
    assert all(item["reviewer_id"] is None and item["decision"] is None
               for item in detail["items"])


@requires_db
def test_create_batch_out_of_scope_grade_refused(moderation):
    main, seeded = moderation
    client = _client(main)
    _assign_grade3(client, seeded)
    response = client.post(
        "/api/v1/grading/markbook/moderation/batches",
        json={"grade_level": 4, "assessment_ids": [999999]},
        headers=_teacher(seeded))
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "CLASS_SCOPE_DENIED"
    listed = client.get(
        "/api/v1/grading/markbook/moderation/batches",
        headers=_principal(seeded))
    assert listed.status_code == 200, listed.text
    assert listed.json()["batches"] == []


@requires_db
def test_maker_and_role_refusals_confirm_adjust_and_ready(moderation):
    main, seeded = moderation
    client = _client(main)
    _seed_grade3_maths(client, seeded)
    _assign(client, seeded, PEOPLE["teacher_other"], "3")
    _assign_dept(client, seeded)
    teacher = _teacher(seeded)
    dept = _dept(seeded)
    principal = _principal(seeded)
    assessment_id = _maths_assessment_id(client, teacher, seeded)
    cells = _cells_by_name(client, teacher, seeded)
    created = _create_batch(client, teacher, assessment_id)
    batch_id = created["batch_id"]
    school = seeded["school"]

    outlier_answer = cells["Stu10 ModTest"]["answer_id"]
    maker_attempt = _review(client, teacher, batch_id, outlier_answer)
    assert maker_attempt.status_code == 403, maker_attempt.text
    assert maker_attempt.json()["detail"]["code"] == "MODERATION_MAKER_REFUSED"
    refused = _audits(main, school, "MODERATION_REVIEW_REFUSED")
    assert any(detail.get("batch_id") == batch_id
               and detail.get("refusal_code") == "MODERATION_MAKER_REFUSED"
               for _outcome, detail in refused)

    other_teacher = _teacher(seeded, PEOPLE["teacher_other"])
    role_attempt = _review(client, other_teacher, batch_id, outlier_answer)
    assert role_attempt.status_code == 403, role_attempt.text
    assert role_attempt.json()["detail"]["code"] == \
        "MODERATION_REVIEWER_ROLE_REFUSED"

    confirmed = _review(client, dept, batch_id, outlier_answer,
                        decision="confirm", note="Checked the script.")
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["decision"] == "confirm"
    assert body["reviewer_id"] == PEOPLE["dept"]
    assert body["adjusted_score"] is None
    assert body["review_note"] == "Checked the script."
    assert body["reviewed_count"] == 1

    adjust_answer = cells["Stu01 ModTest"]["answer_id"]
    missing_score = _review(client, dept, batch_id, adjust_answer,
                            decision="adjust", note="no score supplied")
    assert missing_score.status_code == 422, missing_score.text
    assert missing_score.json()["detail"]["code"] == "SCORE_REQUIRED"

    adjusted = _review(client, dept, batch_id, adjust_answer,
                       decision="adjust", new_score=49,
                       note="Rechecked against the script.")
    assert adjusted.status_code == 200, adjusted.text
    adjusted_body = adjusted.json()
    assert adjusted_body["decision"] == "adjust"
    assert adjusted_body["adjusted_score"] == 49
    assert adjusted_body["score"] == 49
    assert adjusted_body["review_note"] == "Rechecked against the script."
    after_cells = _cells_by_name(client, teacher, seeded)
    assert after_cells["Stu01 ModTest"]["score"] == 49
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT decision, new_score FROM grading_reviews "
            "WHERE school_id=%s AND answer_id=%s "
            "ORDER BY review_id DESC LIMIT 1",
            (school, adjust_answer))
        decision_row, new_score_row = cur.fetchone()
    assert decision_row == "OVERRIDE"
    assert float(new_score_row) == 49

    principal_confirmed = _review(
        client, principal, batch_id, cells["Stu02 ModTest"]["answer_id"])
    assert principal_confirmed.status_code == 200, principal_confirmed.text

    duplicate = _review(client, dept, batch_id, adjust_answer)
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["code"] == \
        "MODERATION_ALREADY_REVIEWED"

    _confirm_all(client, dept, batch_id)
    detail = _batch_detail(client, dept, batch_id)
    assert detail["status"] == "READY"
    assert detail["progress"]["complete"] is True
    assert detail["progress"]["reviewed_count"] == detail["sample_size"]
    ready_rows = _audits(main, school, "MODERATION_BATCH_READY")
    assert any(detail_row.get("batch_id") == batch_id
               for _outcome, detail_row in ready_rows)


@requires_db
def test_publish_request_gate_batch_staging_and_maker_checker_execute(moderation):
    main, seeded = moderation
    client = _client(main)
    _seed_grade3_maths(client, seeded)
    _assign_dept(client, seeded)
    teacher = _teacher(seeded)
    dept = _dept(seeded)
    assessment_id = _maths_assessment_id(client, teacher, seeded)
    created = _create_batch(client, teacher, assessment_id)
    batch_id = created["batch_id"]
    school = seeded["school"]

    early = client.post(
        f"/api/v1/grading/markbook/moderation/batches/{batch_id}/publish-request",
        json={}, headers=teacher)
    assert early.status_code == 409, early.text
    assert early.json()["detail"]["code"] == "MODERATION_SAMPLE_INCOMPLETE"

    _confirm_all(client, dept, batch_id)

    wrong_caller = client.post(
        f"/api/v1/grading/markbook/moderation/batches/{batch_id}/publish-request",
        json={}, headers=dept)
    assert wrong_caller.status_code == 403, wrong_caller.text
    assert wrong_caller.json()["detail"]["code"] == \
        "MODERATION_PUBLISH_FORBIDDEN"

    requested = client.post(
        f"/api/v1/grading/markbook/moderation/batches/{batch_id}/publish-request",
        json={}, headers=teacher)
    assert requested.status_code == 200, requested.text
    body = requested.json()
    assert body["status"] == "PUBLISH_REQUESTED"
    assert body["count"] == 10
    assert len(body["approval_ids"]) == 10
    for action_id in body["approval_ids"]:
        record = main.approval_store.get(action_id)
        assert record["action"] == "PUBLISH_GRADING_RESULT"
        assert record["created_by"] == PEOPLE["teacher3"]
        assert str(record["payload"].get("batch_id")) == batch_id

    maker_batch = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "maker"},
        headers=teacher)
    assert maker_batch.status_code == 200, maker_batch.text
    assert maker_batch.json()["counts"]["blocked"] == 10
    assert maker_batch.json()["counts"]["executed"] == 0
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM grade_submissions WHERE school_id=%s",
            (school,))
        assert int(cur.fetchone()[0]) == 0

    dept_batch = client.post(
        "/api/v1/approvals/execute-batch",
        json={"batch_id": batch_id, "decision": "approve",
              "reviewer": "dept_head"},
        headers=dept)
    assert dept_batch.status_code == 200, dept_batch.text
    assert dept_batch.json()["counts"]["executed"] == 10, dept_batch.text
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM grading_submissions "
            "WHERE school_id=%s AND status='PUBLISHED'", (school,))
        assert int(cur.fetchone()[0]) == 10


@requires_db
def test_export_csv_xlsx_published_only_in_scope(moderation):
    main, seeded = moderation
    client = _client(main)
    _seed_grade3_maths(client, seeded)
    _assign_dept(client, seeded)
    teacher = _teacher(seeded)
    dept = _dept(seeded)
    principal = _principal(seeded)

    # One published-shaped grade 4 submission (via principal import),
    # published like the grade 3 ones below.
    _confirm_maths(client, principal, [_row("Gita", "MOD-G4-1", 88)])
    cells3 = _cells_by_name(client, teacher, seeded)
    grid4 = _grid(client, principal, grade="4")
    maths4 = str([a for a in grid4["assessments"]
                  if a["title"] == "Maths"][0]["assessment_id"])
    gita_cell = {s["name"]: s for s in grid4["students"]}["Gita ModTest"][
        "cells"][maths4]

    _publish_one(main, client, seeded, dept,
                 cells3["Stu01 ModTest"]["submission_id"], PEOPLE["teacher3"])
    _publish_one(main, client, seeded, dept,
                 cells3["Stu09 ModTest"]["submission_id"], PEOPLE["teacher3"])
    _publish_one(main, client, seeded, dept,
                 gita_cell["submission_id"], PEOPLE["principal"])

    fields = ["student_id", "student_name", "assessment_title", "score",
              "max_marks", "status"]

    csv_response = client.get(
        "/api/v1/grading/markbook/export",
        params={"grade_level": "3", "format": "csv"}, headers=teacher)
    assert csv_response.status_code == 200, csv_response.text
    disposition = csv_response.headers.get("content-disposition", "")
    assert disposition.startswith("attachment")
    assert 'filename="markbook-3.csv"' in disposition
    parsed = list(csv.DictReader(io.StringIO(csv_response.text)))
    assert list(parsed[0].keys()) == fields if parsed else True
    assert csv_response.text.splitlines()[0] == ",".join(fields)
    assert {int(row["student_id"]) for row in parsed} == {
        seeded["students"]["Stu01"], seeded["students"]["Stu09"]}
    assert {row["status"] for row in parsed} == {"PUBLISHED"}
    scores = {row["student_name"]: row["score"] for row in parsed}
    assert scores == {"Stu01 ModTest": "50", "Stu09 ModTest": "58"}
    assert all(row["assessment_title"] == "Maths" for row in parsed)

    # The grade 3 teacher gets no grade 4 rows (fail-closed empty file).
    other_grade = client.get(
        "/api/v1/grading/markbook/export",
        params={"grade_level": "4", "format": "csv"}, headers=teacher)
    assert other_grade.status_code == 200, other_grade.text
    assert list(csv.DictReader(io.StringIO(other_grade.text))) == []

    principal_csv = client.get(
        "/api/v1/grading/markbook/export",
        params={"grade_level": "Grade 4", "format": "csv"}, headers=principal)
    assert principal_csv.status_code == 200, principal_csv.text
    principal_rows = list(csv.DictReader(io.StringIO(principal_csv.text)))
    assert [row["student_name"] for row in principal_rows] == ["Gita ModTest"]
    assert principal_rows[0]["score"] == "88"

    xlsx_response = client.get(
        "/api/v1/grading/markbook/export",
        params={"grade_level": "3", "format": "xlsx"}, headers=teacher)
    assert xlsx_response.status_code == 200, xlsx_response.text
    xlsx_disposition = xlsx_response.headers.get("content-disposition", "")
    assert 'filename="markbook-3.xlsx"' in xlsx_disposition
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(xlsx_response.content))
    sheet = workbook.active
    sheet_rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    assert list(sheet_rows[0]) == fields
    assert len(sheet_rows) == 3
    assert {int(row[0]) for row in sheet_rows[1:]} == {
        seeded["students"]["Stu01"], seeded["students"]["Stu09"]}
    assert {row[1] for row in sheet_rows[1:]} == {
        "Stu01 ModTest", "Stu09 ModTest"}

    invalid = client.get(
        "/api/v1/grading/markbook/export",
        params={"grade_level": "3", "format": "json"}, headers=teacher)
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["detail"]["code"] == "INVALID_EXPORT_FORMAT"
