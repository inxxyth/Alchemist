"""Teacher Sector Step 2a — Mark Book import + grid (backend).

DB-backed (PostgreSQL required, like the Step 0 / grading suites).
Synthetic data only.  Pins the frozen Step 2a contract
(docs/sector-teacher.md §5.1–§5.3):

* preview parses .xlsx/.csv statelessly, heuristics find the name/ID/mark
  columns, bad base64 and oversize files are typed 422s;
* confirm ingests draft submissions for matched in-scope students only —
  unmatched, out-of-scope and non-numeric cells are reported, never guessed;
* a re-confirm updates draft scores without duplicating submissions;
* a saved mapping is recalled on re-preview of the same headers
  (teacher-local);
* the grid carries missing_mark / outlier checks that a per-teacher
  dismissal actually suppresses;
* cell edits update drafts and refuse published submissions;
* a teacher with no assignments sees an empty grid and imports nothing.
"""

from __future__ import annotations

import base64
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
        "PostgreSQL is not reachable; the Mark Book suites need the "
        "database. This is an environment failure, not a mocked pass."
    ),
)

PEOPLE = {
    "principal": "P-MB-PRIN",
    "teacher3": "P-MB-T3",
    "teacher_none": "P-MB-TNONE",
}

HEADERS = ["Student Name", "Student ID", "Maths", "English"]


def _student(main, school: str, source_id: str, first: str, grade: int) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            """
            INSERT INTO students
                (school_id, source_student_id, first_name, last_name, gender,
                 grade_level, curriculum_track, school_name, emirate,
                 nationality, parent_full_name, parent_email, parent_phone,
                 vaccination_status, enrollment_date, is_active)
            VALUES (%s,%s,%s,'MBTest','F',%s,'British','Test School','Dubai',
                    'UAE','Parent MB','mb@example.test','+971500000077',
                    'up_to_date','2026-08-25',TRUE)
            RETURNING student_id
            """,
            (school, source_id, first, grade),
        )
        return int(cur.fetchone()[0])


@pytest.fixture()
def markbook():
    import main
    import security

    grading_engine.ensure_schema(force=True)
    main._ensure_teacher_class_schema()
    main._ensure_markbook_schema()
    main._ensure_rbac_schema()
    security.rate_limiter.reset()
    try:
        from auth_gibbon import reset_replay_cache
        reset_replay_cache()
    except Exception:
        pass

    school = f"pytest_markbook_{uuid.uuid4().hex[:10]}"
    students = {}
    for index, first in enumerate(
            ("Amira", "Bilal", "Chen", "Dina", "Elias", "Farah"), start=1):
        students[first] = _student(main, school, f"MB-G3-{index}", first, 3)
    students["Gita"] = _student(main, school, "MB-G4-1", "Gita", 4)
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


def _assign_grade3(client: TestClient, seeded: dict) -> None:
    principal = _headers(seeded, "principal", PEOPLE["principal"])
    response = client.post(
        "/api/v1/grading/teacher-assignments",
        json={"person_id": PEOPLE["teacher3"], "class_ref": "3",
              "scope_kind": "class"},
        headers=principal)
    assert response.status_code == 200, response.text


def _xlsx_b64(rows: list[list]) -> str:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _csv_b64(rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return base64.b64encode(buffer.getvalue().encode("utf-8")).decode("ascii")


def _preview(client, headers_auth, filename: str, payload: str):
    return client.post(
        "/api/v1/grading/markbook/import/preview",
        json={"filename": filename, "file_base64": payload},
        headers=headers_auth)


def _confirm(client, headers_auth, rows, *, mapping=None, save_mapping=False,
             headers=None, assessment_titles=None):
    return client.post(
        "/api/v1/grading/markbook/import/confirm",
        json={
            "filename": "marks.xlsx",
            "headers": HEADERS if headers is None else headers,
            "mapping": mapping or {
                "name_column": 0, "id_column": 1, "mark_column_ids": [2, 3]},
            "rows": rows,
            "save_mapping": save_mapping,
            "assessment_titles": assessment_titles or {},
        },
        headers=headers_auth)


def _grid(client, headers_auth, grade: str = "3"):
    return client.get("/api/v1/grading/markbook/grid",
                      params={"grade_level": grade}, headers=headers_auth)


def _row(name: str, student_id, maths: str, english: str) -> dict:
    return {"student_name": name, "student_id": student_id,
            "marks": {"2": maths, "3": english}}


def _submission_count(main, school: str) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM grading_submissions WHERE school_id=%s",
            (school,))
        return int(cur.fetchone()[0])


def _mapping_count(main, school: str) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM markbook_mappings WHERE school_id=%s",
            (school,))
        return int(cur.fetchone()[0])


@requires_db
def test_preview_xlsx_heuristics_row_errors_and_csv_variant(markbook):
    main, seeded = markbook
    client = _client(main)
    teacher = _teacher(seeded)

    payload = _xlsx_b64([
        HEADERS,
        ["Amira MBTest", "MB-G3-1", 80, 90],
        ["", "MB-X", 50, 60],
        ["Bilal MBTest", "MB-G3-2", 70, 85],
    ])
    response = _preview(client, teacher, "marks.xlsx", payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "OK"
    assert body["headers"] == HEADERS
    assert body["suggested_mapping"] == {
        "name_column": 0, "id_column": 1, "mark_column_ids": [2, 3]}
    assert body["mapping_applied"] is False
    assert [row["student_name"] for row in body["rows"]] == [
        "Amira MBTest", "Bilal MBTest"]
    assert body["rows"][0]["row_index"] == 0
    assert body["rows"][0]["student_id"] == "MB-G3-1"
    assert body["rows"][0]["marks"] == {"2": "80", "3": "90"}
    assert len(body["errors"]) == 1
    assert body["errors"][0]["row_index"] == 1
    assert "no student name" in body["errors"][0]["message"]
    # Preview is stateless: nothing stored.
    assert _mapping_count(main, seeded["school"]) == 0

    csv_response = _preview(
        client, teacher, "marks.csv",
        _csv_b64([HEADERS, ["Chen MBTest", "MB-G3-3", "66", "77"]]))
    assert csv_response.status_code == 200, csv_response.text
    csv_body = csv_response.json()
    assert csv_body["suggested_mapping"]["mark_column_ids"] == [2, 3]
    assert csv_body["rows"][0]["student_name"] == "Chen MBTest"
    assert csv_body["rows"][0]["marks"] == {"2": "66", "3": "77"}


@requires_db
def test_preview_bad_base64_and_oversize_refused(markbook):
    main, seeded = markbook
    client = _client(main)
    teacher = _teacher(seeded)

    bad = _preview(client, teacher, "marks.xlsx", "!!!not-base64!!!")
    assert bad.status_code == 422, bad.text
    assert bad.json()["detail"]["code"]

    oversize = base64.b64encode(b"x" * (5 * 1024 * 1024 + 1)).decode("ascii")
    huge = _preview(client, teacher, "marks.xlsx", oversize)
    assert huge.status_code == 422, huge.text
    assert huge.json()["detail"]["code"] == "MARKBOOK_FILE_TOO_LARGE"


@requires_db
def test_confirm_creates_and_reports_skips(markbook):
    main, seeded = markbook
    client = _client(main)
    _assign_grade3(client, seeded)
    teacher = _teacher(seeded)

    response = _confirm(client, teacher, [
        _row("Amira MBTest", "MB-G3-1", "80", "90"),
        _row("Bilal MBTest", "MB-G3-2", "70", "absent"),
        _row("Gita MBTest", "MB-G4-1", "80", "90"),
        _row("Ghost MBTest", "MB-NONE", "50", "50"),
    ])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_submissions"] == 3
    assert body["created_answers"] == 3
    assert body["mapping_saved"] is False
    assert body["unmatched"] == ["Ghost MBTest"]
    skipped_by_name = {entry["student_name"]: entry["reason"]
                       for entry in body["skipped"]}
    assert "English" in skipped_by_name["Bilal MBTest"]
    assert "not a number" in skipped_by_name["Bilal MBTest"]
    assert "outside the classes assigned" in skipped_by_name["Gita MBTest"]
    assert _submission_count(main, seeded["school"]) == 3

    grid = _grid(client, teacher)
    assert grid.status_code == 200, grid.text
    grid_body = grid.json()
    titles = {a["title"]: a["assessment_id"]
              for a in grid_body["assessments"]}
    assert set(titles) == {"Maths", "English"}
    students = {s["name"]: s for s in grid_body["students"]}
    amira_maths = students["Amira MBTest"]["cells"][str(titles["Maths"])]
    assert amira_maths["score"] == 80
    assert amira_maths["submission_id"] is not None
    assert amira_maths["answer_id"] is not None
    bilal_english = students["Bilal MBTest"]["cells"][str(titles["English"])]
    assert bilal_english["score"] is None
    assert bilal_english["submission_id"] is None


@requires_db
def test_reconfirm_updates_draft_scores_without_duplicating(markbook):
    main, seeded = markbook
    client = _client(main)
    _assign_grade3(client, seeded)
    teacher = _teacher(seeded)

    first = _confirm(client, teacher, [
        _row("Amira MBTest", "MB-G3-1", "80", "90")])
    assert first.status_code == 200, first.text
    assert first.json()["created_submissions"] == 2
    assert _submission_count(main, seeded["school"]) == 2

    second = _confirm(client, teacher, [
        _row("Amira MBTest", "MB-G3-1", "91", "88")])
    assert second.status_code == 200, second.text
    assert second.json()["created_submissions"] == 0
    assert second.json()["created_answers"] == 0
    assert _submission_count(main, seeded["school"]) == 2

    grid_body = _grid(client, teacher).json()
    titles = {a["title"]: a["assessment_id"]
              for a in grid_body["assessments"]}
    students = {s["name"]: s for s in grid_body["students"]}
    cells = students["Amira MBTest"]["cells"]
    assert cells[str(titles["Maths"])]["score"] == 91
    assert cells[str(titles["English"])]["score"] == 88


@requires_db
def test_mapping_saved_then_repreview_applies_it(markbook):
    main, seeded = markbook
    client = _client(main)
    _assign_grade3(client, seeded)
    teacher = _teacher(seeded)

    response = _confirm(
        client, teacher, [_row("Amira MBTest", "MB-G3-1", "80", "90")],
        mapping={"name_column": 0, "id_column": 1, "mark_column_ids": [2]},
        save_mapping=True)
    assert response.status_code == 200, response.text
    assert response.json()["mapping_saved"] is True
    assert _mapping_count(main, seeded["school"]) == 1

    payload = _xlsx_b64([
        HEADERS,
        ["Amira MBTest", "MB-G3-1", 80, 90],
    ])
    again = _preview(client, teacher, "marks.xlsx", payload)
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["mapping_applied"] is True
    assert body["suggested_mapping"] == {
        "name_column": 0, "id_column": 1, "mark_column_ids": [2]}

    # Mappings are teacher-local: another teacher gets fresh heuristics.
    other = _preview(
        client, _teacher(seeded, PEOPLE["teacher_none"]),
        "marks.xlsx", payload)
    assert other.json()["mapping_applied"] is False
    assert other.json()["suggested_mapping"]["mark_column_ids"] == [2, 3]


@requires_db
def test_grid_missing_and_outlier_checks_and_dismissal(markbook):
    main, seeded = markbook
    client = _client(main)
    _assign_grade3(client, seeded)
    teacher = _teacher(seeded)

    names = ["Amira", "Bilal", "Chen", "Dina", "Elias", "Farah"]
    maths = ["80", "81", "82", "83", "84", "0"]
    rows = [
        _row(f"{name} MBTest", f"MB-G3-{index}", maths[index - 1],
             "" if name == "Bilal" else "90")
        for index, name in enumerate(names, start=1)
    ]
    confirmed = _confirm(client, teacher, rows)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["created_submissions"] == 11

    grid_body = _grid(client, teacher).json()
    titles = {a["title"]: a["assessment_id"]
              for a in grid_body["assessments"]}
    students = {s["name"]: s for s in grid_body["students"]}
    checks = grid_body["checks"]
    missing = [c for c in checks
               if c["code"] == "missing_mark"
               and c["student_id"] == students["Bilal MBTest"]["student_id"]
               and c["assessment_id"] == titles["English"]]
    assert len(missing) == 1, checks
    assert "Bilal MBTest" in missing[0]["message"]
    outliers = [c for c in checks if c["code"] == "outlier"]
    assert [c["student_id"] for c in outliers] == [
        students["Farah MBTest"]["student_id"]], checks
    assert "Farah MBTest" in outliers[0]["message"]

    dismissed = client.post(
        "/api/v1/grading/markbook/checks/dismiss",
        json={"code": "missing_mark",
              "student_id": students["Bilal MBTest"]["student_id"],
              "assessment_id": titles["English"]},
        headers=teacher)
    assert dismissed.status_code == 200, dismissed.text
    after = _grid(client, teacher).json()["checks"]
    assert [c for c in after
            if c["code"] == "missing_mark"
            and c["student_id"] == students["Bilal MBTest"]["student_id"]
            and c["assessment_id"] == titles["English"]] == []
    assert any(c["code"] == "outlier" for c in after)

    dismissed_outlier = client.post(
        "/api/v1/grading/markbook/checks/dismiss",
        json={"code": "outlier",
              "student_id": students["Farah MBTest"]["student_id"],
              "assessment_id": titles["Maths"]},
        headers=teacher)
    assert dismissed_outlier.status_code == 200, dismissed_outlier.text
    final = _grid(client, teacher).json()["checks"]
    assert [c for c in final if c["code"] == "outlier"] == []


@requires_db
def test_cell_edit_updates_draft_and_refuses_published(markbook):
    main, seeded = markbook
    client = _client(main)
    _assign_grade3(client, seeded)
    teacher = _teacher(seeded)

    confirmed = _confirm(client, teacher, [
        _row("Amira MBTest", "MB-G3-1", "80", "90")])
    assert confirmed.status_code == 200, confirmed.text
    grid_body = _grid(client, teacher).json()
    titles = {a["title"]: a["assessment_id"]
              for a in grid_body["assessments"]}
    students = {s["name"]: s for s in grid_body["students"]}
    cell = students["Amira MBTest"]["cells"][str(titles["Maths"])]

    edited = client.put(
        "/api/v1/grading/markbook/cell",
        json={"submission_id": cell["submission_id"],
              "answer_id": cell["answer_id"], "score": 88},
        headers=teacher)
    assert edited.status_code == 200, edited.text
    assert edited.json()["score"] == 88
    grid_after = _grid(client, teacher).json()
    maths_id = str(titles["Maths"])
    after_cell = {s["name"]: s for s in grid_after["students"]}[
        "Amira MBTest"]["cells"][maths_id]
    assert after_cell["score"] == 88

    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE grading_submissions SET status='PUBLISHED' "
            "WHERE submission_id=%s", (cell["submission_id"],))
    refused = client.put(
        "/api/v1/grading/markbook/cell",
        json={"submission_id": cell["submission_id"],
              "answer_id": cell["answer_id"], "score": 55},
        headers=teacher)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "SUBMISSION_LOCKED"
    grid_final = _grid(client, teacher).json()
    final_cell = {s["name"]: s for s in grid_final["students"]}[
        "Amira MBTest"]["cells"][maths_id]
    assert final_cell["score"] == 88
    assert final_cell["status"] == "PUBLISHED"


@requires_db
def test_confirm_matches_by_exact_name_when_no_id_column(markbook):
    main, seeded = markbook
    client = _client(main)
    _assign_grade3(client, seeded)
    teacher = _teacher(seeded)

    response = _confirm(
        client, teacher,
        [_row("amira mbtest", None, "81", "92"),
         _row("Nobody MBTest", None, "10", "10")],
        mapping={"name_column": 0, "id_column": None,
                 "mark_column_ids": [2, 3]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_submissions"] == 2
    assert body["unmatched"] == ["Nobody MBTest"]
    grid_body = _grid(client, teacher).json()
    titles = {a["title"]: a["assessment_id"]
              for a in grid_body["assessments"]}
    students = {s["name"]: s for s in grid_body["students"]}
    assert students["Amira MBTest"]["cells"][
        str(titles["Maths"])]["score"] == 81


@requires_db
def test_teacher_without_assignments_fails_closed(markbook):
    main, seeded = markbook
    client = _client(main)
    # The school has adopted assignments (another teacher holds grade 3);
    # a teacher with no row of their own still fails closed (§3.1).
    _assign_grade3(client, seeded)
    outsider = _teacher(seeded, PEOPLE["teacher_none"])

    grid = _grid(client, outsider)
    assert grid.status_code == 200, grid.text
    body = grid.json()
    assert body["students"] == []
    assert body["assessments"] == []
    assert body["checks"] == []

    confirmed = _confirm(client, outsider, [
        _row("Amira MBTest", "MB-G3-1", "80", "90")])
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()
    assert result["created_submissions"] == 0
    assert result["created_answers"] == 0
    assert result["unmatched"] == []
    assert [entry["student_name"] for entry in result["skipped"]] == [
        "Amira MBTest"]
    assert _submission_count(main, seeded["school"]) == 0
