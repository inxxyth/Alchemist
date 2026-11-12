#!/usr/bin/env python3
"""Seed the synthetic grading demo. NEVER uses real student data.

Run inside the API container:

    python scripts/seed_grading_demo.py --school-id default --reset

Creates an IGCSE Physics assessment with five questions and five synthetic
``GRADING-DEMO-*`` students/submissions: exact objective answers, a numeric
tolerance case, a partial structured answer, a low-confidence essay and a scan
with no transcript. Grading is left to the demo/E2E so the queue is visible.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg2

import grading_engine

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
PREFIX = "GRADING-DEMO-"
ASSESSMENT_TITLE = "IGCSE Physics — Forces"

STUDENTS = [
    ("001", "Amina", "Al Noor", "+971500020001"),
    ("002", "Bilal", "Hassan", "+971500020002"),
    ("003", "Sara", "Khan", "+971500020003"),
    ("004", "Omar", "Farah", "+971500020004"),
    ("005", "Leila", "Mansour", "+971500020005"),
]

QUESTIONS = [
    {
        "question_no": 1,
        "question_type": "mcq",
        "prompt": "Which quantity is measured in newtons?",
        "max_marks": 1,
        "answer_key": {"options": ["Force", "Energy", "Power"], "correct": "A"},
    },
    {
        "question_no": 2,
        "question_type": "numeric",
        "prompt": "A 2 kg mass accelerates at 3 m/s². Calculate the force in N.",
        "max_marks": 2,
        "answer_key": {"value": 6, "tolerance": 0.1, "units": "N"},
    },
    {
        "question_no": 3,
        "question_type": "short_answer",
        "prompt": "Name the force opposing motion between two surfaces.",
        "max_marks": 1,
        "answer_key": {"accepted": ["friction", "frictional force"]},
    },
    {
        "question_no": 4,
        "question_type": "structured",
        "prompt": "Explain how temperature affects the rate of a reaction.",
        "max_marks": 3,
        "rubric": {"criteria": [
            {"name": "Particles collide more frequently", "max_marks": 1.5,
             "keywords": ["collide", "frequently", "particles"]},
            {"name": "Activation energy link", "max_marks": 1.5,
             "keywords": ["activation energy", "rate"]},
        ]},
    },
    {
        "question_no": 5,
        "question_type": "essay",
        "prompt": "Evaluate the forces acting on a falling object.",
        "max_marks": 4,
        "rubric": {"criteria": [
            {"name": "Weight", "max_marks": 2,
             "keywords": ["weight", "gravity"]},
            {"name": "Air resistance", "max_marks": 2,
             "keywords": ["air resistance", "drag"]},
        ]},
    },
]


def _connect():
    return psycopg2.connect(**PG, connect_timeout=5)


def _upsert_students(cur, school_id: str) -> dict[str, int]:
    ids: dict[str, int] = {}
    for source, first, last, phone in STUDENTS:
        cur.execute(
            """
            INSERT INTO students
                (school_id, source_student_id, first_name, last_name, gender,
                 grade_level, curriculum_track, school_name, emirate,
                 nationality, parent_full_name, parent_email, parent_phone,
                 vaccination_status, enrollment_date, is_active)
            VALUES (%s,%s,%s,%s,'F',9,'British','MSOE Academy Dubai','Dubai',
                    'UAE',%s,%s,%s,'up_to_date','2026-08-25',TRUE)
            ON CONFLICT (school_id, source_student_id) DO UPDATE SET
                first_name=EXCLUDED.first_name,
                last_name=EXCLUDED.last_name,
                grade_level=EXCLUDED.grade_level,
                parent_full_name=EXCLUDED.parent_full_name,
                parent_email=EXCLUDED.parent_email,
                parent_phone=EXCLUDED.parent_phone,
                is_active=TRUE
            RETURNING student_id
            """,
            (school_id, f"{PREFIX}{source}", first, last,
             f"Parent of {first}", f"parent.{source}@example.test", phone),
        )
        ids[source] = int(cur.fetchone()[0])
    return ids


def _reset(cur, school_id: str) -> None:
    cur.execute(
        "SELECT assessment_id FROM grading_assessments "
        "WHERE school_id=%s AND title=%s", (school_id, ASSESSMENT_TITLE))
    assessment_ids = [int(row[0]) for row in cur.fetchall()]
    if not assessment_ids:
        return
    cur.execute(
        "SELECT submission_id FROM grading_submissions WHERE school_id=%s "
        "AND assessment_id = ANY(%s)", (school_id, assessment_ids))
    submission_ids = [int(row[0]) for row in cur.fetchall()]
    text_ids = [str(value) for value in submission_ids]
    cur.execute(
        "DELETE FROM grade_submissions WHERE school_id=%s "
        "AND grading_submission_id = ANY(%s)",
        (school_id, submission_ids))
    if text_ids:
        cur.execute(
            "DELETE FROM approval_actions WHERE school_id=%s "
            "AND payload->>'grading_submission_id' = ANY(%s)",
            (school_id, text_ids))
        cur.execute(
            "DELETE FROM action_outbox WHERE payload->>'school_id'=%s "
            "AND payload->>'grading_submission_id' = ANY(%s)",
            (school_id, text_ids))
    cur.execute(
        "DELETE FROM grading_reviews WHERE school_id=%s AND submission_id = ANY(%s)",
        (school_id, submission_ids))
    cur.execute(
        "DELETE FROM grading_runs WHERE school_id=%s AND submission_id = ANY(%s)",
        (school_id, submission_ids))
    cur.execute(
        "DELETE FROM grading_answers WHERE school_id=%s AND submission_id = ANY(%s)",
        (school_id, submission_ids))
    cur.execute(
        "DELETE FROM grading_submissions WHERE school_id=%s AND assessment_id = ANY(%s)",
        (school_id, assessment_ids))
    cur.execute(
        "DELETE FROM grading_questions WHERE school_id=%s AND assessment_id = ANY(%s)",
        (school_id, assessment_ids))
    cur.execute(
        "DELETE FROM grading_assessments WHERE school_id=%s AND assessment_id = ANY(%s)",
        (school_id, assessment_ids))


def seed(school_id: str, *, reset: bool = False) -> dict[str, object]:
    grading_engine.ensure_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            ids = _upsert_students(cur, school_id)
            if reset:
                _reset(cur, school_id)
        conn.commit()
    finally:
        conn.close()

    assessment = grading_engine.create_assessment(
        school_id, created_by="grading-demo", title=ASSESSMENT_TITLE,
        subject="Physics", grade_level=9, curriculum_track="IGCSE",
        language="en", grade_boundaries={"A*": 90, "A": 80, "B": 70,
                                         "C": 60, "D": 50, "E": 40},
        questions=QUESTIONS, status="ACTIVE",
    )
    submissions = []

    exact = grading_engine.ingest_submission(
        school_id, assessment["assessment_id"], student_id=ids["001"],
        external_submission_id=f"{PREFIX}001", source_system="manual",
        answers=[
            {"question_no": 1, "response_text": "A"},
            {"question_no": 2, "response_text": "6 N"},
            {"question_no": 3, "response_text": "friction"},
            {"question_no": 4,
             "response_text": "Particles collide more frequently and the "
                              "rate increases."},
            {"question_no": 5,
             "response_text": "The weight acts downwards due to gravity and "
                              "air resistance acts upwards."},
        ])
    submissions.append(exact)

    tolerance = grading_engine.ingest_submission(
        school_id, assessment["assessment_id"], student_id=ids["002"],
        external_submission_id=f"{PREFIX}002", source_system="csv",
        answers=[
            {"question_no": 1, "response_text": "A"},
            {"question_no": 2, "response_text": "6.05"},
            {"question_no": 3, "response_text": "Frictional force"},
            {"question_no": 4,
             "response_text": "Particles collide more frequently."},
            {"question_no": 5,
             "response_text": "Weight and air resistance."},
        ])
    submissions.append(tolerance)

    partial = grading_engine.ingest_submission(
        school_id, assessment["assessment_id"], student_id=ids["003"],
        external_submission_id=f"{PREFIX}003", source_system="manual",
        answers=[
            {"question_no": 1, "response_text": "B"},
            {"question_no": 2, "response_text": "5"},
            {"question_no": 3, "response_text": "tension"},
            {"question_no": 4, "response_text": "Particles collide."},
            {"question_no": 5, "response_text": "Gravity."},
        ])
    submissions.append(partial)

    low_confidence = grading_engine.ingest_submission(
        school_id, assessment["assessment_id"], student_id=ids["004"],
        external_submission_id=f"{PREFIX}004", source_system="manual",
        answers=[
            {"question_no": 1, "response_text": "A"},
            {"question_no": 2, "response_text": "6"},
            {"question_no": 3, "response_text": "friction"},
            {"question_no": 4, "response_text": "Heat makes it go faster."},
            {"question_no": 5, "response_text": "Things fall down."},
        ])
    submissions.append(low_confidence)

    scan = grading_engine.ingest_submission(
        school_id, assessment["assessment_id"], student_id=ids["005"],
        external_submission_id=f"{PREFIX}005", source_system="manual",
        answers=[
            {"question_no": 1, "response_text": "A"},
            {"question_no": 2, "response_text": "6"},
            {"question_no": 3, "response_text": "friction"},
            {"question_no": 4, "response_media_ref": "scan://grading-demo/004",
             "scan_metadata": {"crossed_out_ratio": 0.42,
                               "contrast_score": 0.45}},
            {"question_no": 5, "response_media_ref": "scan://grading-demo/005",
             "scan_metadata": {"crossed_out_ratio": 0.35,
                               "contrast_score": 0.50}},
        ])
    submissions.append(scan)

    return {
        "status": "SEEDED",
        "school_id": school_id,
        "assessment_id": assessment["assessment_id"],
        "assessment_title": assessment["title"],
        "questions": len(assessment["questions"]),
        "students": len(ids),
        "submission_ids": [row["submission_id"] for row in submissions],
        "graded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--school-id", default="default")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    print(seed(str(args.school_id)[:64], reset=args.reset))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
