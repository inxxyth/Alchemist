"""ALAN-1 Day 10 — Teacher Studio v1 (lesson deck, rubric, worksheet).

The invariants under test:

* the deck is 12–14 slides in ``PPT-TEMPLATE.md`` order, every content slide has
  at most five bullets of at most twelve words, the citations slide is present
  and every slide carries the Alan footer;
* the rubric DOCX/XLSX reopen with the supplied criteria and the total marks;
* the worksheet reopens with the supplied questions and a blank answer column;
* a missing rubric is ``RUBRIC_REQUIRED`` and a declared total that disagrees
  with the criteria sum is ``RUBRIC_MARKS_MISMATCH``;
* the render creates zero approval/outbox rows, is tenant-scoped and works with
  ``MSOE_LLM_EXTERNAL=off``;
* every number in the result matches the supplied plan.

Every title, subject, criterion and question here is synthetic.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pptx import Presentation

import audit_log
import auth_gibbon
import main
from alan import artifact_service, constants, teacher_studio
from alan.ddl import ALAN_DDL, PG_CONFIG

SCHOOL = f"pytest_ts_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_ts_other_{uuid.uuid4().hex[:6]}"

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env,
                      "day10-test-secret-0123456789")

DECK_TITLES = [
    "Synthetic forces lesson",
    "Objectives",
    "Prior knowledge",
    "Concept",
    "Worked example",
    "Guided practice",
    "Independent practice",
    "Differentiation",
    "Assessment",
    "Homework",
    "Policy / curriculum citations",
    "Closing",
]

RUBRIC_HEADERS = ["Criterion", "Max marks", "Dimension", "Keywords / evidence"]
WORKSHEET_HEADERS = ["#", "Question", "Marks", "Answer"]


def _plan() -> dict:
    """A synthetic, fully supplied plan.  No student or staff record."""
    return {
        "title": "Synthetic forces lesson",
        "subject": "Physics",
        "grade": "Grade 9",
        "curriculum_track": "British",
        "owner": "Synthetic Teacher",
        "objectives": [
            "Describe balanced and unbalanced forces",
            "Apply F = ma to simple problems",
        ],
        "prior_knowledge": [
            "Speed and distance",
            "Reading a force diagram",
        ],
        "concept": [
            "A net force changes motion",
            "Mass resists acceleration",
        ],
        "example": [
            "A 2 kg cart pushed with 4 N accelerates at 2 m/s2",
        ],
        "guided_practice": [
            "Label the forces on a falling ball",
            "Calculate net force on a box",
        ],
        "independent_practice": [
            "Solve three force problems",
            "Explain one real-world example",
        ],
        "differentiation": [
            "Support: force diagram template",
            "Stretch: two-body problem",
        ],
        "assessment": [
            "Define net force",
            "Calculate acceleration for 6 N on 3 kg",
        ],
        "homework": [
            "Complete the force worksheet",
            "Read the next section",
        ],
        "citations": ["Synthetic curriculum standard S-9.3"],
        "rubric": {
            "max_marks": 20,
            "criteria": [
                {"name": "Recall force terms", "max_marks": 5,
                 "keywords": ["force", "net"]},
                {"name": "Apply F = ma", "max_marks": 10,
                 "keywords": ["calculate", "acceleration"]},
                {"name": "Analyse a diagram", "max_marks": 5,
                 "keywords": ["analyse", "diagram"]},
            ],
        },
    }


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


def _count(sql: str, params: tuple = ()) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def schema():
    _apply_schema()
    yield
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute("DELETE FROM chat_artifacts WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s AND event_type=%s",
                    (school, constants.EVENT_ARTIFACT))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "ts-test-key", OTHER: "other-ts-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _session(client: TestClient, person_id: str, role: str) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": SCHOOL,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch",
                           json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _render(tmp_path: Path, plan: dict | None = None) -> dict:
    return teacher_studio.render_teacher_studio(
        SCHOOL, plan or _plan(), actor="pytest-teacher", out_root=tmp_path)


def _artifact(body: dict, kind: str, *, name_contains: str = "") -> dict:
    for item in body["artifacts"]:
        if item["kind"] == kind and name_contains in item["filename"]:
            return item
    raise AssertionError(f"no {kind} artifact containing {name_contains!r}")


def _slide_texts(path: str) -> list[list[str]]:
    presentation = Presentation(path)
    slides: list[list[str]] = []
    for slide in presentation.slides:
        slides.append([
            shape.text_frame.text
            for shape in slide.shapes if shape.has_text_frame
        ])
    return slides


def _table_with_headers(document: Document, headers: list[str]):
    for table in document.tables:
        if [cell.text for cell in table.rows[0].cells] == headers:
            return table
    raise AssertionError(f"no table with headers {headers!r}")


# ---------------------------------------------------------------------------
# Deck
# ---------------------------------------------------------------------------

def test_deck_follows_ppt_template_order_and_caps(tmp_path: Path):
    body = _render(tmp_path)
    assert body["status"] == "OK", body
    assert body["alan_can_write"] is False
    assert body["save_clicked"] is False
    assert body["slide_count"] == 12
    assert teacher_studio.DECK_MIN_SLIDES <= body["slide_count"] <= teacher_studio.DECK_MAX_SLIDES

    deck = _artifact(body, "PPTX")
    assert deck["slides"] == 12
    slides = _slide_texts(deck["reopened"]["path"])
    assert len(slides) == 12

    # Slide 1 is the lesson title; slides 2–12 follow the template order.
    assert slides[0][0] == DECK_TITLES[0]
    assert [slide[0] for slide in slides[1:]] == DECK_TITLES[1:]

    for index, slide in enumerate(slides, start=1):
        assert len(slide) >= 2, f"slide {index} has no body"
        bullets = [line for line in slide[1].split("\n") if line.strip()]
        assert len(bullets) <= teacher_studio.MAX_BULLETS, (index, bullets)
        for bullet in bullets:
            assert len(bullet.split()) <= teacher_studio.MAX_BULLET_WORDS, (
                index, bullet)
        footer = slide[2]
        assert "Generated by Alan" in footer
        assert body["run_id"] in footer
        assert f"{index}/12" in footer

    # The citations slide is present and carries the supplied citation.
    citations_slide = slides[10]
    assert citations_slide[0] == "Policy / curriculum citations"
    assert "Synthetic curriculum standard S-9.3" in citations_slide[1]

    assert deck["footer"].startswith("Generated by Alan")
    assert f"audit {body['audit_ids'][0]}" in deck["footer"]


def test_over_long_bullet_is_refused_not_truncated(tmp_path: Path):
    plan = _plan()
    plan["objectives"] = [
        "one two three four five six seven eight nine ten eleven twelve thirteen"
    ]
    with pytest.raises(teacher_studio.TeacherStudioError) as refused:
        _render(tmp_path, plan)
    assert refused.value.code == teacher_studio.CONTENT_LIMIT
    assert "13 words" in refused.value.message


# ---------------------------------------------------------------------------
# Rubric and worksheet
# ---------------------------------------------------------------------------

def test_rubric_docx_and_xlsx_reopen_with_totals(tmp_path: Path):
    body = _render(tmp_path)
    assert body["criteria_count"] == 3
    assert body["rubric_total"] == 20.0

    rubric_docx = _artifact(body, "DOCX", name_contains="rubric")
    document = Document(rubric_docx["reopened"]["path"])
    table = _table_with_headers(document, RUBRIC_HEADERS)
    rows = [[cell.text for cell in row.cells] for row in table.rows[1:]]
    assert [row[0] for row in rows] == [
        "Recall force terms", "Apply F = ma", "Analyse a diagram", "TOTAL"]
    assert [row[1] for row in rows] == ["5", "10", "5", "20"]
    assert rows[0][2] == "RECALL"
    assert rows[1][2] == "APPLY"
    assert rows[2][2] == "ANALYZE"
    assert "force" in rows[0][3]
    assert "Generated by Alan" in rubric_docx["footer"]
    assert f"audit {body['audit_ids'][0]}" in rubric_docx["footer"]

    rubric_xlsx = _artifact(body, "XLSX")
    workbook = load_workbook(rubric_xlsx["reopened"]["path"], read_only=True)
    try:
        assert workbook.sheetnames == ["Data", "Evidence"]
        data = list(workbook["Data"].iter_rows(values_only=True))
    finally:
        workbook.close()
    assert list(data[0]) == RUBRIC_HEADERS
    assert [row[0] for row in data[1:]] == [
        "Recall force terms", "Apply F = ma", "Analyse a diagram", "TOTAL"]
    assert [row[1] for row in data[1:]] == ["5", "10", "5", "20"]
    assert rubric_xlsx["sheets"] == 2


def test_worksheet_reopens_with_questions_and_answer_space(tmp_path: Path):
    body = _render(tmp_path)
    worksheet = _artifact(body, "DOCX", name_contains="worksheet")
    document = Document(worksheet["reopened"]["path"])
    table = _table_with_headers(document, WORKSHEET_HEADERS)
    rows = [[cell.text for cell in row.cells] for row in table.rows[1:]]
    assert len(rows) == 2
    assert rows[0][0] == "1"
    assert rows[0][1] == "Define net force"
    assert rows[0][3] == ""  # the blank answer column is the writing space
    assert rows[1][1] == "Calculate acceleration for 6 N on 3 kg"
    assert rows[1][3] == ""
    assert "Generated by Alan" in worksheet["footer"]


def test_missing_rubric_is_refused_and_audited(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    plan = _plan()
    plan.pop("rubric")
    response = client.post("/api/v1/chat/teacher-studio/render", json=plan,
                           headers={"X-API-Key": "ts-test-key"})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "RUBRIC_REQUIRED"
    failures = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='teacher_studio.render' "
        "AND outcome='FAILED' AND detail->>'code'='RUBRIC_REQUIRED'",
        (SCHOOL, constants.EVENT_ARTIFACT))
    assert failures >= 1


def test_mark_scheme_mismatch_is_refused(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    plan = _plan()
    plan["rubric"]["max_marks"] = 25
    response = client.post("/api/v1/chat/teacher-studio/render", json=plan,
                           headers={"X-API-Key": "ts-test-key"})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "RUBRIC_MARKS_MISMATCH"
    failures = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='teacher_studio.render' "
        "AND outcome='FAILED' AND detail->>'code'='RUBRIC_MARKS_MISMATCH'",
        (SCHOOL, constants.EVENT_ARTIFACT))
    assert failures >= 1


# ---------------------------------------------------------------------------
# Read-only, tenant and offline invariants
# ---------------------------------------------------------------------------

def test_render_creates_no_approval_or_outbox_rows(tmp_path: Path):
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    outbox_before = _count("SELECT COUNT(*) FROM action_outbox")
    _render(tmp_path)
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before
    assert _count("SELECT COUNT(*) FROM action_outbox") == outbox_before


def test_artifact_download_is_tenant_scoped_and_body_spoof_is_refused(
        client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    rendered = client.post("/api/v1/chat/teacher-studio/render", json=_plan(),
                           headers={"X-API-Key": "ts-test-key"})
    assert rendered.status_code == 200, rendered.text
    body = rendered.json()
    artifact = body["artifacts"][0]

    download = client.get(
        f"/api/v1/chat/artifacts/{artifact['artifact_id']}",
        headers={"X-API-Key": "ts-test-key"})
    assert download.status_code == 200, download.text
    assert len(download.content) == artifact["bytes"]

    cross = client.get(
        f"/api/v1/chat/artifacts/{artifact['artifact_id']}",
        headers={"X-API-Key": "other-ts-key"})
    assert cross.status_code == 404, cross.text

    spoofed = client.post(
        "/api/v1/chat/teacher-studio/render",
        json={**_plan(), "school_id": OTHER},
        headers={"X-API-Key": "ts-test-key"})
    assert spoofed.status_code == 403, spoofed.text


def test_teacher_can_render_and_artifact_list_is_chat_scoped(client, tmp_path,
                                                             monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    teacher = _session(client, "T-10", "teacher")
    rendered = client.post("/api/v1/chat/teacher-studio/render", json=_plan(),
                           headers=teacher)
    assert rendered.status_code == 200, rendered.text
    assert rendered.json()["alan_can_write"] is False

    listing = client.get("/api/v1/chat/artifacts", headers=teacher)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["school_id"] == SCHOOL
    assert body["count"] >= 4
    assert all(item["school_id"] == SCHOOL for item in body["artifacts"])


def test_api_assessment_is_the_worksheet_source(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    rendered = client.post("/api/v1/chat/teacher-studio/render", json=_plan(),
                           headers={"X-API-Key": "ts-test-key"})
    assert rendered.status_code == 200, rendered.text
    body = rendered.json()
    assert body["question_count"] == 2
    worksheet = _artifact(body, "DOCX", name_contains="worksheet")
    document = Document(worksheet["reopened"]["path"])
    table = _table_with_headers(document, WORKSHEET_HEADERS)
    rows = [[cell.text for cell in row.cells] for row in table.rows[1:]]
    assert [row[1] for row in rows] == _plan()["assessment"]


def test_offline_render_is_deterministic(tmp_path: Path):
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    first = teacher_studio.build_dataset(SCHOOL, _plan())
    second = teacher_studio.build_dataset(SCHOOL, _plan())
    assert first["evidence_hash"] == second["evidence_hash"]
    assert first["sections"] == second["sections"]
    assert first["criteria_count"] == second["criteria_count"]


def test_every_number_matches_the_input_plan(tmp_path: Path):
    body = _render(tmp_path)
    plan = _plan()
    assert body["slide_count"] == 12
    assert body["criteria_count"] == len(plan["rubric"]["criteria"])
    assert body["rubric_total"] == sum(
        criterion["max_marks"] for criterion in plan["rubric"]["criteria"])
    assert body["question_count"] == len(plan["assessment"])
    assert [item["kind"] for item in body["artifacts"]] == [
        "PPTX", "DOCX", "XLSX", "DOCX"]
    for item in body["artifacts"]:
        assert len(item["sha256"]) == 64
        assert item["bytes"] > 0
        assert item["reopened"]["bytes"] == item["bytes"]
        assert item["as_of"] == body["as_of"]
        assert item["citations"] == plan["citations"]
        assert item["download_path"].startswith("/api/v1/chat/artifacts/")

    rows = _count(
        "SELECT COUNT(*) FROM chat_artifacts WHERE school_id=%s "
        "AND run_id=%s AND status='READY'", (SCHOOL, body["run_id"]))
    assert rows == 4
    # STARTED + READY for one successful render (plus any earlier failures).
    ready = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='teacher_studio.render' "
        "AND outcome='READY' AND detail->>'run_id'=%s",
        (SCHOOL, constants.EVENT_ARTIFACT, body["run_id"]))
    assert ready == 1
