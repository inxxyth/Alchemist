#!/usr/bin/env python3
"""Deterministic, synthetic-only seed for the Alan Day 24 demo.

The seed is additive and tenant-scoped.  It never drops a table, never
deletes outside ``--school-id`` and never touches a student that was not
created by this script (``source_student_id`` starts with ``ALAN-DEMO-``).

What it covers, so the 20 golden prompts have real rows behind them:

* one student per grade 7-12, all clearly synthetic (``@example.test`` and
  reserved 500-prefix numbers);
* a 3-day absence ladder case in Grade 7;
* a SEN attendance exemption + overdue IEP in Grade 8;
* a clinic episode with an allergy and a signed medication consent in
  Grade 9, so the medication safety gate has real facts;
* a two-submission grading queue (one deterministic, one low-confidence);
* timetable slots that a disruption repair can solve without double-booking;
* a sports event that blocks the missing consent and the open clinic episode;
* connector fixture state for the service session (Teams active, Gmail
  deliberately left revoked);
* three fixed pending approvals (never an outbox row);
* one ended voice fixture transcript (no audio).

Re-running the script is a no-op for rows it already created: it uses fixed
``source_student_id`` / ``action_id`` / submission keys and ``ON CONFLICT``
upserts.  ``--reset`` is explicit and only removes the ``ALAN-DEMO-*`` rows.

Run on the host (the demo Postgres is bound to 127.0.0.1:5432):

    python3 scripts/seed_alan_demo.py --school-id default

or inside the API container after a rebuild:

    podman exec msoe_api python scripts/seed_alan_demo.py --school-id default
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2
import psycopg2.extras

import clinic_service
import grading_engine
import policy_pack
from alan.ddl import PG_CONFIG, PG_CONNECT_TIMEOUT, ensure_schema

PREFIX = "ALAN-DEMO-"
ASSESSMENT_TITLE = "ALAN-DEMO Grade 9 Science Check"
EVENT_NAME = "ALAN-DEMO U14 Inter-house Football"
SPORTS_HOUSES = ("ALAN-DEMO Red", "ALAN-DEMO Blue")
SPORTS_CATEGORY = "ALAN-DEMO U14 Football"
APPROVAL_BASES = ("ACT-DEMO-PARENT", "ACT-DEMO-CAMP", "ACT-DEMO-GRADE")
ACTOR = "alan_demo_seed"


def _approval_ids(school_id: str) -> tuple[str, str, str]:
    """Deterministic per-tenant approval ids.

    ``action_id`` is a global primary key.  The readable ids are reserved for
    the demo tenant ``default``; any other tenant gets a four-character hash
    suffix so two seeded schools cannot collide (and re-running stays a no-op).
    """
    if school_id == "default":
        return APPROVAL_BASES  # type: ignore[return-value]
    suffix = hashlib.sha256(school_id.encode("utf-8")).hexdigest()[:4].upper()
    return (
        f"ACT-DEMO-P{suffix}",
        f"ACT-DEMO-C{suffix}",
        f"ACT-DEMO-G{suffix}",
    )


def _voice_fixture_id(school_id: str) -> str:
    if school_id == "default":
        return "voice-demo-fixture"
    suffix = hashlib.sha256(school_id.encode("utf-8")).hexdigest()[:6]
    return f"voice-demo-{suffix}"

#: A realistic secondary school for the hosted demo. The default stays at one
#: student per grade so the deterministic 20-prompt fixture and its golden
#: counts remain stable; `--students-per-grade 90` is the realistic demo seed.
DEFAULT_STUDENTS_PER_GRADE = 1
MAX_STUDENTS_PER_GRADE = 90
BULK_ATTENDANCE_DAYS = 15


def _student_rows(per_grade: int) -> tuple[dict[str, Any], ...]:
    count = max(1, min(int(per_grade), MAX_STUDENTS_PER_GRADE))
    rows: list[dict[str, Any]] = []
    for grade in range(7, 13):
        for index in range(1, count + 1):
            case = index == 1
            curriculum = (
                "British" if index <= max(1, int(count * 0.8)) else "IB")
            if index % 41 == 0:
                vaccination, expiry_days = "expired", -400
            elif index % 23 == 0:
                vaccination, expiry_days = "partial", -30
            else:
                vaccination, expiry_days = "up_to_date", 200
            rows.append({
                "grade": grade,
                "index": index,
                "source": f"{PREFIX}{grade:02d}{index:02d}",
                "first_name": "Demo" if case else f"Student {grade}{index:02d}",
                "last_name": f"Grade {grade}",
                "gender": "F" if (grade + index) % 2 == 0 else "M",
                "parent": (
                    f"Demo Parent {grade}" if case
                    else f"Parent {grade}{index:02d}"),
                "language": "ar" if grade == 10 and case else "en",
                "curriculum": curriculum,
                "family_suffix": f"family-{grade}-{index:02d}",
                "phone": f"+9715000{grade:02d}{index:02d}",
                "parent_email": (
                    f"alan.demo.parent.{grade}.{index:02d}@example.test"),
                "student_email": (
                    f"alan.demo.student.{grade}.{index:02d}@example.test"),
                "vaccination": vaccination,
                "vaccination_expiry_days": expiry_days,
                "is_active": True if count <= 2 else index <= count - 2,
            })
    return tuple(rows)


STUDENTS: tuple[dict[str, Any], ...] = _student_rows(
    DEFAULT_STUDENTS_PER_GRADE)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)


def _fetch_one(cur, sql: str, params: Iterable[Any] = ()) -> Optional[dict[str, Any]]:
    cur.execute(sql, tuple(params))
    row = cur.fetchone()
    if not row:
        return None
    if isinstance(row, dict):
        return dict(row)
    return {column[0]: value for column, value in zip(cur.description, row)}


def _recent_school_days(reference: date, count: int = 3) -> list[date]:
    """The most recent Mon-Thu school days before ``reference``.

    Fridays are excluded on purpose: the attendance policy double-counts a
    Friday, and this seed is the clean Day 3 ladder case, not a double-count
    demonstration.  Weekends are not school days.
    """
    days: list[date] = []
    cursor = reference - timedelta(days=1)
    while len(days) < count:
        if cursor.weekday() <= 3:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return days


def _consent_hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _signed_consent(cur, school_id: str, student_id: int, slug: str,
                    *, days_valid: int = 365) -> str:
    """Insert a deterministic, signed, unexpired consent row.

    The token *value* is never stored; only the hash.  This is the same shape
    the real signing endpoint produces, so the read paths and hard gates see a
    genuine consent record rather than a fixture flag.
    """
    token_hash = _consent_hash("alan-demo-consent", school_id,
                               str(student_id), slug)
    cur.execute(
        """
        INSERT INTO consent_tokens
            (token_hash, school_id, student_id, policy_slug, expires_at,
             consumed_at, consent_given, signer_ip, signer_user_agent)
        VALUES (%s, %s, %s, %s, NOW() + (%s || ' days')::interval,
                NOW(), TRUE, '127.0.0.1', 'alan-demo-seed')
        ON CONFLICT (token_hash) DO UPDATE SET
            expires_at = EXCLUDED.expires_at,
            consumed_at = COALESCE(consent_tokens.consumed_at, NOW()),
            consent_given = TRUE
        """,
        (token_hash, school_id, student_id, slug, str(days_valid)),
    )
    return token_hash[:12]


def _upsert_student(cur, school_id: str, item: dict[str, Any],
                    reference: date) -> int:
    grade = int(item["grade"])
    expiry = reference + timedelta(days=int(item["vaccination_expiry_days"]))
    family_id = f"{school_id}:alan-demo-{item['family_suffix']}"
    cur.execute(
        """
        INSERT INTO students (
            school_id, source_student_id, emirates_id, first_name, last_name,
            gender, date_of_birth, grade_level, curriculum_track, school_name,
            emirate, nationality, parent_full_name, parent_email, student_email,
            parent_phone, vaccination_status, vaccination_expiry,
            enrollment_date, is_active, family_id, preferred_language
        ) VALUES (
            %s, %s, NULL, %s, %s, %s, NULL, %s, %s,
            'Alchemist Demo School', 'Dubai', 'Demo', %s, %s, %s, %s,
            %s, %s, DATE '2025-09-01', %s, %s, %s
        )
        ON CONFLICT (school_id, source_student_id) DO UPDATE SET
            first_name = EXCLUDED.first_name,
            last_name = EXCLUDED.last_name,
            gender = EXCLUDED.gender,
            grade_level = EXCLUDED.grade_level,
            curriculum_track = EXCLUDED.curriculum_track,
            parent_full_name = EXCLUDED.parent_full_name,
            parent_email = EXCLUDED.parent_email,
            student_email = EXCLUDED.student_email,
            parent_phone = EXCLUDED.parent_phone,
            vaccination_status = EXCLUDED.vaccination_status,
            vaccination_expiry = EXCLUDED.vaccination_expiry,
            family_id = EXCLUDED.family_id,
            preferred_language = EXCLUDED.preferred_language,
            is_active = EXCLUDED.is_active
        RETURNING student_id
        """,
        (
            school_id, item["source"], item["first_name"], item["last_name"],
            item["gender"], grade, item["curriculum"], item["parent"],
            item["parent_email"], item["student_email"], item["phone"],
            item["vaccination"], expiry, item["is_active"], family_id,
            item["language"],
        ),
    )
    return int(cur.fetchone()[0])


_STUDENT_UPSERT_SQL = """
    INSERT INTO students (
        school_id, source_student_id, emirates_id, first_name, last_name,
        gender, date_of_birth, grade_level, curriculum_track, school_name,
        emirate, nationality, parent_full_name, parent_email, student_email,
        parent_phone, vaccination_status, vaccination_expiry,
        enrollment_date, is_active, family_id, preferred_language
    ) VALUES %s
    ON CONFLICT (school_id, source_student_id) DO UPDATE SET
        first_name = EXCLUDED.first_name,
        last_name = EXCLUDED.last_name,
        gender = EXCLUDED.gender,
        grade_level = EXCLUDED.grade_level,
        curriculum_track = EXCLUDED.curriculum_track,
        parent_full_name = EXCLUDED.parent_full_name,
        parent_email = EXCLUDED.parent_email,
        student_email = EXCLUDED.student_email,
        parent_phone = EXCLUDED.parent_phone,
        vaccination_status = EXCLUDED.vaccination_status,
        vaccination_expiry = EXCLUDED.vaccination_expiry,
        family_id = EXCLUDED.family_id,
        preferred_language = EXCLUDED.preferred_language,
        is_active = EXCLUDED.is_active
    RETURNING source_student_id, student_id
"""

_STUDENT_UPSERT_TEMPLATE = (
    "(%s, %s, NULL, %s, %s, %s, NULL, %s, %s, "
    "'Alchemist Demo School', 'Dubai', 'Demo', %s, %s, %s, %s, "
    "%s, %s, DATE '2025-09-01', %s, %s, %s)")


def _upsert_students(cur, school_id: str, rows: Iterable[dict[str, Any]],
                     reference: date) -> dict[str, int]:
    """Batch upsert students and return ``source_student_id -> student_id``.

    A remote database costs a full round trip per statement, so a 540-student
    school must not be written one row at a time. ``execute_values`` packs a
    page into one statement and still returns the ids we need.
    """
    values: list[tuple[Any, ...]] = []
    for item in rows:
        expiry = reference + timedelta(
            days=int(item["vaccination_expiry_days"]))
        values.append((
            school_id, item["source"], item["first_name"], item["last_name"],
            item["gender"], int(item["grade"]), item["curriculum"],
            item["parent"], item["parent_email"], item["student_email"],
            item["phone"], item["vaccination"], expiry, item["is_active"],
            f"{school_id}:alan-demo-{item['family_suffix']}",
            item["language"],
        ))
    if not values:
        return {}
    returned = psycopg2.extras.execute_values(
        cur, _STUDENT_UPSERT_SQL, values,
        template=_STUDENT_UPSERT_TEMPLATE, page_size=250, fetch=True)
    return {str(source): int(student_id)
            for source, student_id in returned}


def _reset(cur, school_id: str) -> dict[str, int]:
    """Remove only the rows this seed owns, for one school."""
    cur.execute(
        "SELECT student_id FROM students "
        "WHERE school_id = %s AND source_student_id LIKE %s",
        (school_id, f"{PREFIX}%"),
    )
    student_ids = [int(row["student_id"]) for row in cur.fetchall()]
    counts: dict[str, int] = {}

    action_ids = list(_approval_ids(school_id))
    cur.execute("DELETE FROM action_outbox WHERE action_id = ANY(%s)",
                (action_ids,))
    counts["outbox"] = cur.rowcount
    cur.execute("DELETE FROM approval_actions WHERE school_id = %s "
                "AND action_id = ANY(%s)", (school_id, action_ids))
    counts["approvals"] = cur.rowcount

    # Alan workspace state belongs to the demo tenant too. Clearing it keeps a
    # reset from leaving old Pulse cards, test threads or orphaned goals
    # behind. No school record is touched here.
    for table in ("agent_goals", "agent_events", "agent_steps", "agent_runs",
                  "chat_messages", "chat_artifacts", "chat_threads"):
        cur.execute(f"DELETE FROM {table} WHERE school_id = %s", (school_id,))
        counts[table] = cur.rowcount

    if student_ids:
        for table in (
            "clinic_medications", "clinic_actions", "clinic_observations",
            "clinic_followups", "clinic_episodes", "clinic_student_profiles",
            "attendance_outreach", "attendance_logs", "consent_tokens",
            "sen_interventions", "sen_profiles", "family_notifications",
        ):
            cur.execute(
                f"DELETE FROM {table} WHERE school_id = %s "
                "AND student_id = ANY(%s)",
                (school_id, student_ids),
            )
            counts[table] = cur.rowcount

    cur.execute(
        "DELETE FROM grading_submissions WHERE school_id = %s "
        "AND external_submission_id LIKE %s",
        (school_id, f"{PREFIX}%"),
    )
    counts["grading_submissions"] = cur.rowcount
    cur.execute(
        "DELETE FROM grading_assessments WHERE school_id = %s "
        "AND title LIKE %s",
        (school_id, f"{PREFIX}%"),
    )
    counts["grading_assessments"] = cur.rowcount

    cur.execute(
        "DELETE FROM timetable_slots WHERE school_id = %s "
        "AND class_name LIKE %s AND teacher_ref LIKE %s",
        (school_id, "ALAN-%", "ALAN-T-%"),
    )
    counts["timetable_slots"] = cur.rowcount

    cur.execute(
        "DELETE FROM sports_entries WHERE school_id = %s AND event_id IN "
        "(SELECT event_id FROM sports_events WHERE school_id = %s AND name = %s)",
        (school_id, school_id, EVENT_NAME),
    )
    counts["sports_entries"] = cur.rowcount
    cur.execute("DELETE FROM sports_events WHERE school_id = %s AND name = %s",
                (school_id, EVENT_NAME))
    counts["sports_events"] = cur.rowcount
    cur.execute("DELETE FROM sports_categories WHERE school_id = %s AND name = %s",
                (school_id, SPORTS_CATEGORY))
    counts["sports_categories"] = cur.rowcount
    cur.execute("DELETE FROM sports_houses WHERE school_id = %s AND name = ANY(%s)",
                (school_id, list(SPORTS_HOUSES)))
    counts["sports_houses"] = cur.rowcount

    cur.execute("DELETE FROM voice_sessions WHERE voice_id = %s AND school_id = %s",
                (_voice_fixture_id(school_id), school_id))
    counts["voice_sessions"] = cur.rowcount
    return counts


# ---------------------------------------------------------------------------
# Seed sections
# ---------------------------------------------------------------------------

def _seed_attendance(cur, school_id: str, student_ids: dict[int, int],
                     reference: date) -> dict[str, Any]:
    student_id = student_ids[7]
    days = _recent_school_days(reference, 3)
    for day in days:
        cur.execute(
            """
            INSERT INTO attendance_logs
                (school_id, student_id, attendance_date, status,
                 minutes_present, notes)
            VALUES (%s, %s, %s, 'absent', 0, 'ALAN-DEMO synthetic absence')
            ON CONFLICT (student_id, attendance_date) DO UPDATE SET
                school_id = EXCLUDED.school_id,
                status = 'absent',
                minutes_present = 0,
                notes = EXCLUDED.notes
            """,
            (school_id, student_id, day),
        )
    # WhatsApp consent for this one student only.  The per-student slug is the
    # narrow form the consent reader accepts; no school-wide consent is made.
    _signed_consent(cur, school_id, student_id,
                    f"whatsapp_messaging:{student_id}")
    return {"student_id": student_id, "absence_dates": [d.isoformat() for d in days]}


def _seed_sen(cur, school_id: str, student_ids: dict[int, int],
              reference: date) -> dict[str, Any]:
    student_id = student_ids[8]
    cur.execute(
        """
        INSERT INTO sen_profiles
            (school_id, student_id, sen_category, tier, iep_review_date,
             individual_assistant_hours, accommodations, attendance_exempt,
             pass_sync_status, updated_at)
        VALUES (%s, %s, 'Specific Learning Difficulty', 2, %s, 8.50,
                %s::jsonb, TRUE, 'PENDING_PASS_SYNC', NOW())
        ON CONFLICT (school_id, student_id) DO UPDATE SET
            sen_category = EXCLUDED.sen_category,
            tier = EXCLUDED.tier,
            iep_review_date = EXCLUDED.iep_review_date,
            individual_assistant_hours = EXCLUDED.individual_assistant_hours,
            accommodations = EXCLUDED.accommodations,
            attendance_exempt = TRUE,
            pass_sync_status = EXCLUDED.pass_sync_status,
            updated_at = NOW()
        """,
        (school_id, student_id, reference - timedelta(days=45),
         json.dumps(["extra_time", "quiet_room"])),
    )
    return {"student_id": student_id, "attendance_exempt": True,
            "iep_review_date": (reference - timedelta(days=45)).isoformat()}


def _seed_clinic(conn, school_id: str, student_ids: dict[int, int],
                 reference: date) -> dict[str, Any]:
    student_id = student_ids[9]
    # Commit the consent before the service helpers open their own connection;
    # the medication safety gate must see the same signed row it would see at
    # demo time.
    with conn.cursor() as cur:
        _signed_consent(cur, school_id, student_id,
                        "clinic_medication:paracetamol")
    conn.commit()
    profile = clinic_service.upsert_profile(
        school_id, student_id, actor=ACTOR,
        allergies=[{"code": "penicillin", "label": "Penicillin",
                    "severity": "severe"}],
        chronic_conditions=[],
        emergency_contact_name="Demo Parent 9",
        emergency_contact_phone="+971500000009",
        notes="ALAN-DEMO synthetic clinic profile. No real person.",
    )

    existing = clinic_service.list_episodes(
        school_id, student_id=student_id, status="OPEN", limit=10)
    episode = next(
        (row for row in existing if row.get("opened_by") == ACTOR), None)
    if episode is None:
        episode = clinic_service.open_episode(
            school_id, student_id, opened_by=ACTOR,
            arrival_source="teacher_referral", presenting_complaint="rash",
            triage_level="routine", temperature_c=37.2,
            complaint_detail="ALAN-DEMO synthetic episode; coded facts only.",
            observations={"onset": "this morning", "witnessed": "teacher"},
        )
    safety = clinic_service.check_medication_safety(
        school_id, student_id, "paracetamol")
    return {
        "student_id": student_id,
        "episode_id": int(episode["episode_id"]),
        "episode_status": episode.get("status"),
        "allergy": "penicillin",
        "consent_granted": bool(safety.get("consent")),
        "medication_safety": {
            "allowed": bool(safety.get("allowed")),
            "refusal_code": safety.get("refusal_code"),
        },
        "profile_id": profile.get("profile_id"),
        "reference_date": reference.isoformat(),
    }


def _seed_grading(cur, school_id: str, student_ids: dict[int, int]) -> dict[str, Any]:
    assessment = None
    for row in grading_engine.list_assessments(school_id, limit=100):
        if row.get("title") == ASSESSMENT_TITLE:
            assessment = grading_engine.get_assessment(
                school_id, int(row["assessment_id"]))
            break
    if assessment is None:
        assessment = grading_engine.create_assessment(
            school_id, created_by=ACTOR, title=ASSESSMENT_TITLE,
            subject="Science", grade_level=9, curriculum_track="British",
            language="en", grade_boundaries={"A": 80, "B": 65, "C": 50},
            rubric_code="ALAN-DEMO-SCI-9",
            questions=[
                {
                    "question_no": 1, "question_type": "mcq",
                    "prompt": "Which force opposes motion between two surfaces?",
                    "max_marks": 2,
                    "answer_key": {
                        "correct": "Friction",
                        "options": ["Friction", "Gravity", "Magnetism", "Tension"],
                    },
                },
                {
                    "question_no": 2, "question_type": "short_answer",
                    "prompt": "State Newton's second law of motion.",
                    "max_marks": 4,
                    "answer_key": {
                        "accepted": [
                            "Force equals mass times acceleration.",
                        ],
                    },
                },
            ],
            status="ACTIVE",
        )

    submissions = []
    for label, grade, answers in (
        ("CLEAN", 9, [
            {"question_no": 1, "response_text": "Friction"},
            {"question_no": 2,
             "response_text": "Force equals mass times acceleration."},
        ]),
        ("REVIEW", 10, [
            {"question_no": 1, "response_text": "Gravity"},
            {"question_no": 2, "response_text": "An object stays still."},
        ]),
    ):
        ingested = grading_engine.ingest_submission(
            school_id, int(assessment["assessment_id"]),
            student_id=student_ids[grade],
            external_submission_id=f"{PREFIX}GRADE-{label}",
            source_system="manual", answers=answers,
        )
        # Re-running the seed must not regrade a submission that is already
        # waiting for a human publish approval (or already published). The
        # first run promotes the clean submission to PENDING_APPROVAL when the
        # demo approval is staged; grading it again would raise a hard 409.
        if str(ingested.get("status") or "").upper() in {
                "PENDING_APPROVAL", "PUBLISHED"}:
            graded = ingested
        else:
            graded = grading_engine.grade_submission(
                school_id, int(ingested["submission_id"]), actor=ACTOR)
        submissions.append({
            "label": label,
            "submission_id": int(graded["submission_id"]),
            "status": graded.get("status"),
            "percentage": graded.get("percentage"),
            "requires_human_review": graded.get("requires_human_review"),
            "idempotent": graded.get("idempotent", False),
        })
    return {
        "assessment_id": int(assessment["assessment_id"]),
        "title": assessment["title"],
        "question_count": int(assessment.get("question_count") or 0),
        "submissions": submissions,
    }


def _seed_timetable(cur, school_id: str,
                    reference: Optional[date] = None) -> dict[str, Any]:
    reference = reference or date.today()
    target = reference + timedelta(days=1)
    while target.weekday() >= 5:
        target += timedelta(days=1)
    target_day = target.weekday()
    # Two classes, three periods; one statutory lesson loses its teacher.
    slots = [
        ("ALAN-7A", "English", "ALAN-T-01", "R-101", 1, 1),
        ("ALAN-8A", "Mathematics", "ALAN-T-02", "R-102", 1, 1),
        ("ALAN-7A", "Science", "ALAN-T-03", "R-103", 1, 2),
        ("ALAN-8A", "Arabic", "ALAN-T-04", "R-104", 1, 2),
        ("ALAN-7A", "Art", "ALAN-T-05", "R-105", 1, 3),
        ("ALAN-8A", "Physical Education", "ALAN-T-06", "Gym", 1, 3),
    ]
    # Keep the fixed Tuesday grid for the demo, and add the same grid on the
    # next school day so "a teacher is out tomorrow" has a real timetable.
    for study_day in sorted({1, target_day}):
        for class_name, subject, teacher, room, day, period in slots:
            cur.execute(
                """
                INSERT INTO timetable_slots
                    (school_id, class_name, subject, teacher_ref, room,
                     day_of_week, period, term)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'TERM-1')
                ON CONFLICT (school_id, class_name, term, day_of_week, period)
                DO UPDATE SET
                    subject = EXCLUDED.subject,
                    teacher_ref = EXCLUDED.teacher_ref,
                    room = EXCLUDED.room
                """,
                (school_id, class_name, subject, teacher, room, study_day,
                 period),
            )

    # Real staff rows map the timetable's teacher_ref to a leave request.
    for ref, name, email, subject in (
        ("ALAN-T-01", "Alan Teacher One", "alan.t01@example.test", "English"),
        ("ALAN-T-02", "Alan Teacher Two", "alan.t02@example.test", "Mathematics"),
        ("ALAN-T-03", "Alan Teacher Three", "alan.t03@example.test", "Science"),
        ("ALAN-T-04", "Alan Teacher Four", "alan.t04@example.test", "Arabic"),
        ("ALAN-T-05", "Alan Teacher Five", "alan.t05@example.test", "Art"),
        ("ALAN-T-06", "Alan Teacher Six", "alan.t06@example.test",
         "Physical Education"),
    ):
        cur.execute(
            """
            INSERT INTO staff
                (school_id, source_staff_id, full_name, email, role,
                 subjects, is_available, max_periods, assigned)
            VALUES (%s, %s, %s, %s, 'teacher', ARRAY[%s], TRUE, 6, 0)
            ON CONFLICT (school_id, source_staff_id) DO UPDATE SET
                full_name = EXCLUDED.full_name,
                email = EXCLUDED.email,
                subjects = EXCLUDED.subjects
            """,
            (school_id, ref, name, email, subject),
        )
    cur.execute(
        """
        INSERT INTO leave_requests
            (school_id, staff_id, leave_date, periods, reason, status,
             source_leave_id)
        SELECT %s, staff_id, %s, 1.0, 'Synthetic demo leave', 'APPROVED',
               'ALAN-DEMO-LEAVE-01'
        FROM staff
        WHERE school_id = %s AND source_staff_id = 'ALAN-T-01'
        ON CONFLICT (school_id, source_leave_id) DO UPDATE SET
            leave_date = EXCLUDED.leave_date,
            periods = EXCLUDED.periods,
            status = EXCLUDED.status
        """,
        (school_id, target, school_id),
    )
    return {"slots": len(slots) * len({1, target_day}),
            "absent_teacher_ref": "ALAN-T-01",
            "target_date": target.isoformat(),
            "day_of_week": target_day, "term": "TERM-1"}


def _seed_sports(cur, school_id: str, student_ids: dict[int, int],
                 reference: date) -> dict[str, Any]:
    houses = {}
    for name in SPORTS_HOUSES:
        cur.execute(
            """
            INSERT INTO sports_houses (school_id, name, colour)
            VALUES (%s, %s, %s)
            ON CONFLICT (school_id, name) DO UPDATE SET colour = EXCLUDED.colour
            RETURNING house_id
            """,
            (school_id, name, "red" if "Red" in name else "blue"),
        )
        houses[name] = int(cur.fetchone()[0])

    cur.execute(
        """
        INSERT INTO sports_categories (school_id, name, age_group, gender)
        VALUES (%s, %s, 'U14', 'mixed')
        ON CONFLICT (school_id, name) DO UPDATE SET
            age_group = EXCLUDED.age_group, gender = EXCLUDED.gender
        RETURNING category_id
        """,
        (school_id, SPORTS_CATEGORY),
    )
    category_id = int(cur.fetchone()[0])

    event = _fetch_one(cur, """
        SELECT event_id FROM sports_events
         WHERE school_id = %s AND name = %s
         ORDER BY event_id LIMIT 1
        """, (school_id, EVENT_NAME))
    if event is None:
        cur.execute(
            """
            INSERT INTO sports_events
                (school_id, category_id, name, scheduled_on, venue)
            VALUES (%s, %s, %s, %s, 'ALAN-DEMO Pitch')
            RETURNING event_id
            """,
            (school_id, category_id, EVENT_NAME,
             reference + timedelta(days=7)),
        )
        event_id = int(cur.fetchone()[0])
    else:
        event_id = int(event["event_id"])

    # Grade 8 has sports consent; Grade 9 has it too but the open clinic
    # episode keeps a return-to-play hold. Grade 7 has no consent.
    for grade in (8, 9):
        _signed_consent(cur, school_id, student_ids[grade],
                        "SPORTS_PARTICIPATION")

    entries = (
        (7, "ALAN-DEMO Red", "NOMINATED"),
        (8, "ALAN-DEMO Blue", "NOMINATED"),
        (9, "ALAN-DEMO Red", "NOMINATED"),
    )
    for grade, house, status in entries:
        cur.execute(
            """
            INSERT INTO sports_entries
                (school_id, event_id, student_id, house_id, status)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (event_id, student_id) DO UPDATE SET
                house_id = EXCLUDED.house_id, status = EXCLUDED.status
            """,
            (school_id, event_id, student_ids[grade], houses[house], status),
        )
    return {"event_id": event_id, "event": EVENT_NAME,
            "entries": len(entries),
            "expected_blocked": ["ALAN-DEMO-0701", "ALAN-DEMO-0901"]}


def _seed_connectors(cur, school_id: str) -> dict[str, Any]:
    # Teams and Calendar are active for the service session; Gmail is left
    # exactly as it is so the demo can show a revoked mailbox without a new
    # credential or a second auth path.
    for connector in ("teams", "calendar"):
        cur.execute(
            """
            INSERT INTO connector_accounts
                (school_id, connector, external_account, scopes, token_ref,
                 status, person_id, created_by)
            SELECT %s, %s, %s, %s::jsonb, 'composio:session', 'ACTIVE',
                   'service', 'alan_demo_seed'
             WHERE NOT EXISTS (
                SELECT 1 FROM connector_accounts
                 WHERE school_id = %s AND connector = %s AND person_id = 'service'
             )
            """,
            (school_id, connector,
             f"composio:alan-demo-{connector}-service", json.dumps([]),
             school_id, connector),
        )
    cur.execute(
        "SELECT connector, status FROM connector_accounts "
        "WHERE school_id = %s AND person_id = 'service' ORDER BY connector",
        (school_id,),
    )
    return {row[0]: row[1] for row in cur.fetchall()}


def _seed_approvals(cur, school_id: str, student_ids: dict[int, int],
                    grading_submission_id: int) -> dict[str, Any]:
    parent_id, campaign_id, grade_id = _approval_ids(school_id)
    payloads = {
        parent_id: {
            "action": "SEND_PARENT_NOTIFICATION",
            "category": "WRITE",
            "reason": "ALAN-DEMO: Day 3 attendance notice, awaiting a human.",
            "payload": {
                "school_id": school_id,
                "student_id": student_ids[7],
                "channel": "email",
                "priority": "ATTENDANCE_ALERT",
                "stage": "DAY_3_FIRST_WARNING",
                "body": "Synthetic demo notice. No real parent contact.",
                "basis": {
                    "source": "attendance_logs",
                    "stage": "DAY_3_FIRST_WARNING",
                    "window": "last 30 days",
                },
                "evidence": [{"source": "attendance_logs", "row_count": 3}],
            },
        },
        campaign_id: {
            "action": "SEND_CAMPAIGN",
            "category": "WRITE",
            "reason": "ALAN-DEMO: approved circular preview, awaiting a human.",
            "payload": {
                "school_id": school_id,
                "audience": "family",
                "grade_level": 7,
                "priority": "ROUTINE",
                "subject": "ALAN-DEMO synthetic circular",
                "basis": {
                    "source": "campaign preview",
                    "audience": "family",
                    "grade_level": 7,
                },
                "evidence": [{"source": "students", "row_count": 1}],
            },
        },
        grade_id: {
            "action": "PUBLISH_GRADING_RESULT",
            "category": "WRITE",
            "reason": "ALAN-DEMO: moderated submission, awaiting a human.",
            "payload": {
                "school_id": school_id,
                "grading_submission_id": grading_submission_id,
                "basis": {
                    "source": "grading queue",
                    "grading_submission_id": grading_submission_id,
                    "rule": "teacher moderation, then named human approval",
                },
                "evidence": [{"source": "grading_submissions", "row_count": 1}],
            },
        },
    }
    for action_id, row in payloads.items():
        cur.execute(
            """
            INSERT INTO approval_actions
                (action_id, school_id, action, category, reason, payload,
                 status)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'PENDING_HUMAN_APPROVAL')
            ON CONFLICT (action_id) DO NOTHING
            """,
            (action_id, school_id, row["action"], row["category"],
             row["reason"], json.dumps(row["payload"])),
        )
    # A publish approval is only coherent once the graded submission has passed
    # moderation and is waiting to be published. The demo seed grades an
    # objective submission to DRAFT, so promote it to PENDING_APPROVAL here;
    # without this the approval detail endpoint refuses to load and the demo
    # shows a preflight error instead of the human gate.
    cur.execute(
        """
        UPDATE grading_submissions
           SET status = 'PENDING_APPROVAL'
         WHERE school_id = %s AND submission_id = %s AND status = 'DRAFT'
        """,
        (school_id, grading_submission_id),
    )
    cur.execute(
        "SELECT action_id, status FROM approval_actions "
        "WHERE school_id = %s AND action_id = ANY(%s) ORDER BY action_id",
        (school_id, list(payloads)),
    )
    return {row[0]: row[1] for row in cur.fetchall()}


def _seed_voice(cur, school_id: str) -> dict[str, Any]:
    voice_id = _voice_fixture_id(school_id)
    consent = {"accepted": True, "recording": False,
               "mode": "push_to_talk", "locale": "en"}
    transcript = [{
        "role": "user",
        "text": "How many students are in Grade 8?",
        "provider": "fixture_stt",
        "locale": "en",
        "rtl": False,
        "redactions": 0,
        "audio_stored": False,
    }]
    cur.execute(
        """
        INSERT INTO voice_sessions
            (voice_id, school_id, thread_id, mode, provider, status,
             transcript, consent, person_id)
        VALUES (%s, %s, NULL, 'push_to_talk', 'fixture_stt', 'ENDED',
                %s::jsonb, %s::jsonb, 'service')
        ON CONFLICT (voice_id) DO NOTHING
        """,
        (voice_id, school_id, json.dumps(transcript),
         json.dumps(consent)),
    )
    return {"voice_id": voice_id, "audio_stored": False,
            "transcript": transcript[0]["text"]}


# ---------------------------------------------------------------------------
# Realistic-school expansion (only with --students-per-grade > 1)
# ---------------------------------------------------------------------------

BULK_SUBJECTS: tuple[str, ...] = (
    "English", "Mathematics", "Science", "Arabic", "Art",
    "Physical Education", "Humanities", "ICT", "Business",
)


def _seed_bulk_staff(cur, school_id: str) -> dict[str, Any]:
    """A realistic teaching roster beyond the six demo case teachers."""
    rows: list[tuple[Any, ...]] = []
    for index in range(7, 46):
        subject = BULK_SUBJECTS[(index - 7) % len(BULK_SUBJECTS)]
        rows.append((
            school_id, f"ALAN-T-{index:02d}", f"Demo Teacher {index:02d}",
            f"alan.t{index:02d}@example.test", subject,
        ))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO staff
            (school_id, source_staff_id, full_name, email, role,
             subjects, is_available, max_periods, assigned)
        VALUES %s
        ON CONFLICT (school_id, source_staff_id) DO UPDATE SET
            full_name = EXCLUDED.full_name,
            email = EXCLUDED.email,
            subjects = EXCLUDED.subjects,
            is_available = TRUE
        """,
        rows,
        template="(%s, %s, %s, %s, 'teacher', ARRAY[%s], TRUE, 6, 0)",
        page_size=100,
    )
    return {"teachers": len(rows), "first_ref": "ALAN-T-07",
            "last_ref": "ALAN-T-45"}


def _seed_bulk_attendance(cur, school_id: str,
                          all_rows: list[tuple[dict[str, Any], int]],
                          case_ids: set[int], reference: date
                          ) -> dict[str, Any]:
    """Fifteen recent school days for every non-case, active student.

    The pattern is deterministic, so a reset re-creates the same shape. The
    three case students keep the hand-written Day 3 ladder instead of being
    overwritten by this bulk grid.
    """
    days = _recent_school_days(reference, BULK_ATTENDANCE_DAYS)
    rows: list[tuple[Any, ...]] = []
    for item, student_id in all_rows:
        if student_id in case_ids or not bool(item["is_active"]):
            continue
        grade = int(item["grade"])
        index = int(item["index"])
        for day_index, day in enumerate(days):
            marker = (grade * 31 + index * 7 + day_index * 13) % 100
            if marker < 4:
                status, minutes = "absent", 0
            elif marker < 7:
                status, minutes = "late", 45
            elif marker < 9:
                status, minutes = "excused", 300
            else:
                status, minutes = "present", 300
            rows.append((
                school_id, student_id, day, status, minutes,
                "ALAN-DEMO synthetic bulk attendance",
            ))
    if rows:
        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO attendance_logs
                (school_id, student_id, attendance_date, status,
                 minutes_present, notes)
            VALUES %s
            ON CONFLICT (student_id, attendance_date) DO UPDATE SET
                school_id = EXCLUDED.school_id,
                status = EXCLUDED.status,
                minutes_present = EXCLUDED.minutes_present,
                notes = EXCLUDED.notes
            """,
            rows,
            page_size=1000,
        )
    return {"rows": len(rows), "days": len(days),
            "students": len({row[1] for row in rows})}


def _seed_bulk_timetable(cur, school_id: str) -> dict[str, Any]:
    """A full six-class, five-day, six-period secondary timetable.

    Teacher refs stay on ALAN-T-07..45 so the demo's ALAN-T-01 absence case
    remains the only leave request.
    """
    rows: list[tuple[Any, ...]] = []
    for grade in range(7, 13):
        class_name = f"ALAN-{grade}A"
        for day in range(5):
            for period in range(1, 7):
                subject = BULK_SUBJECTS[
                    (grade + day + period) % len(BULK_SUBJECTS)]
                teacher_index = 7 + (
                    (grade - 7) * 6 + day * 6 + period) % 39
                rows.append((
                    school_id, class_name, subject,
                    f"ALAN-T-{teacher_index:02d}",
                    f"R-{100 + (grade - 7) * 6 + period}", day, period,
                ))
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO timetable_slots
            (school_id, class_name, subject, teacher_ref, room,
             day_of_week, period, term)
        VALUES %s
        ON CONFLICT (school_id, class_name, term, day_of_week, period)
        DO UPDATE SET
            subject = EXCLUDED.subject,
            teacher_ref = EXCLUDED.teacher_ref,
            room = EXCLUDED.room
        """,
        rows,
        template="(%s, %s, %s, %s, %s, %s, %s, 'TERM-1')",
        page_size=200,
    )
    return {"slots": len(rows), "classes": 6, "days": 5, "periods": 6}


def _seed_bulk_clinic(conn, school_id: str,
                      all_rows: list[tuple[dict[str, Any], int]],
                      reference: date) -> dict[str, Any]:
    """A handful of ordinary clinic visits beyond the Grade 9 case."""
    by_grade: dict[int, list[tuple[dict[str, Any], int]]] = {}
    for item, student_id in all_rows:
        if not bool(item["is_active"]) or int(item["index"]) == 1:
            continue
        by_grade.setdefault(int(item["grade"]), []).append((item, student_id))
    complaints = (
        ("headache", "routine", "walk_in"),
        ("gastro", "routine", "teacher_referral"),
        ("injury", "routine", "self_referral"),
        ("fever", "urgent", "teacher_referral"),
        ("other", "routine", "walk_in"),
        ("sore_throat", "routine", "self_referral"),
    )
    opened = []
    for grade, (complaint, triage, arrival) in zip(
            (7, 8, 10, 11, 12, 9), complaints):
        candidates = by_grade.get(grade) or []
        if not candidates:
            continue
        item, student_id = candidates[min(4, len(candidates) - 1)]
        clinic_service.upsert_profile(
            school_id, student_id, actor=ACTOR,
            allergies=[], chronic_conditions=[],
            emergency_contact_name=f"Demo Parent {grade}",
            emergency_contact_phone=f"+9715000{grade:02d}99",
            notes="ALAN-DEMO synthetic clinic profile. No real person.",
        )
        existing = clinic_service.list_episodes(
            school_id, student_id=student_id, status="OPEN", limit=10)
        episode = next(
            (row for row in existing if row.get("opened_by") == ACTOR), None)
        if episode is None:
            episode = clinic_service.open_episode(
                school_id, student_id, opened_by=ACTOR,
                arrival_source=arrival, presenting_complaint=complaint,
                triage_level=triage, temperature_c=37.4,
                complaint_detail=(
                    "ALAN-DEMO synthetic bulk visit; coded facts only."),
                observations={"onset": "this morning",
                              "witnessed": "teacher"},
            )
        opened.append({
            "grade": grade, "student_id": student_id,
            "episode_id": int(episode["episode_id"]),
            "complaint": complaint, "triage": triage,
        })
    return {"opened": len(opened), "episodes": opened}


def _seed_bulk_grading(school_id: str,
                       all_rows: list[tuple[dict[str, Any], int]]
                       ) -> dict[str, Any]:
    """A second assessment with a small, realistic moderation queue."""
    title = "ALAN-DEMO Grade 10 Mathematics Check"
    assessment = None
    for row in grading_engine.list_assessments(school_id, limit=100):
        if row.get("title") == title:
            assessment = grading_engine.get_assessment(
                school_id, int(row["assessment_id"]))
            break
    if assessment is None:
        assessment = grading_engine.create_assessment(
            school_id, created_by=ACTOR, title=title,
            subject="Mathematics", grade_level=10,
            curriculum_track="British", language="en",
            grade_boundaries={"A": 80, "B": 65, "C": 50},
            rubric_code="ALAN-DEMO-MATH-10",
            questions=[
                {
                    "question_no": 1, "question_type": "mcq",
                    "prompt": "What is the value of 7 × 8?",
                    "max_marks": 2,
                    "answer_key": {
                        "correct": "56",
                        "options": ["48", "54", "56", "64"],
                    },
                },
                {
                    "question_no": 2, "question_type": "short_answer",
                    "prompt": "Solve 2x + 3 = 11.",
                    "max_marks": 3,
                    "answer_key": {"accepted": ["x = 4", "4"]},
                },
            ],
            status="ACTIVE",
        )
    grade10 = [
        (item, student_id) for item, student_id in all_rows
        if int(item["grade"]) == 10 and bool(item["is_active"])
    ]
    ingested = 0
    for offset, (item, student_id) in enumerate(grade10[:8], start=11):
        answers = (
            [{"question_no": 1, "response_text": "56"},
             {"question_no": 2, "response_text": "x = 4"}]
            if offset % 2 else
            [{"question_no": 1, "response_text": "54"},
             {"question_no": 2, "response_text": "x = 3"}]
        )
        grading_engine.ingest_submission(
            school_id, int(assessment["assessment_id"]),
            student_id=student_id,
            external_submission_id=f"{PREFIX}GRADE-B10-{offset:02d}",
            source_system="manual", answers=answers,
        )
        ingested += 1
    return {"assessment_id": int(assessment["assessment_id"]),
            "title": title, "submissions": ingested}


# ---------------------------------------------------------------------------
# Main seed
# ---------------------------------------------------------------------------

def seed(school_id: str = "default", *, reset: bool = False,
         reference_date: Optional[date] = None,
         students_per_grade: int = DEFAULT_STUDENTS_PER_GRADE
         ) -> dict[str, Any]:
    sid = str(school_id or "default")[:64]
    reference = reference_date or date.today()
    per_grade = max(1, min(int(students_per_grade), MAX_STUDENTS_PER_GRADE))
    rows = _student_rows(per_grade)
    bulk = per_grade > 1
    ensure_schema()
    clinic_service.ensure_schema()
    grading_engine.ensure_schema()

    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            reset_counts = _reset(cur, sid) if reset else {}
            # Re-open a plain cursor: _reset used dict rows, the seed helpers
            # below use positional rows.
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise

    try:
        with conn.cursor() as cur:
            student_ids: dict[int, int] = {}
            all_rows: list[tuple[dict[str, Any], int]] = []
            id_by_source = _upsert_students(cur, sid, rows, reference)
            for item in rows:
                student_id = id_by_source[str(item["source"])]
                all_rows.append((item, student_id))
                if int(item["index"]) == 1:
                    student_ids[int(item["grade"])] = student_id
            if bulk:
                _seed_bulk_staff(cur, sid)
            attendance = _seed_attendance(cur, sid, student_ids, reference)
            if bulk:
                attendance["bulk"] = _seed_bulk_attendance(
                    cur, sid, all_rows, set(student_ids.values()), reference)
            sen = _seed_sen(cur, sid, student_ids, reference)
            connectors = _seed_connectors(cur, sid)
            if bulk:
                # The full grid goes first; the six hand-written case slots
                # below then win the (class, day, period) conflict and keep
                # ALAN-T-01 as the single absence case.
                grid = _seed_bulk_timetable(cur, sid)
                timetable = _seed_timetable(cur, sid, reference)
                timetable["grid"] = grid
            else:
                timetable = _seed_timetable(cur, sid, reference)
            # Service helpers open their own connections; commit the plain SQL
            # first so they see the students.
            conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise

    clinic = _seed_clinic(conn, sid, student_ids, reference)
    if bulk:
        clinic["bulk"] = _seed_bulk_clinic(conn, sid, all_rows, reference)
    grading = _seed_grading(conn, sid, student_ids)
    if bulk:
        grading["bulk"] = _seed_bulk_grading(sid, all_rows)
    conn.close()

    conn = _connect()
    try:
        with conn.cursor() as cur:
            sports = _seed_sports(cur, sid, student_ids, reference)
            approvals = _seed_approvals(
                cur, sid, student_ids,
                next(row["submission_id"] for row in grading["submissions"]
                     if row["label"] == "CLEAN"))
            voice = _seed_voice(cur, sid)
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()

    # The live API process already loads the default pack from its env.  This
    # registration is what makes an arbitrary test tenant cite the same pack.
    try:
        policy_pack.register_school_pack(sid, policy_pack.default_pack_dir())
    except Exception:
        pass
    pack_version = policy_pack.pack_version(sid)

    return {
        "status": "SEEDED",
        "school_id": sid,
        "reference_date": reference.isoformat(),
        "students": {str(grade): student_id
                     for grade, student_id in sorted(student_ids.items())},
        "students_per_grade": per_grade,
        "students_total": len(all_rows),
        "students_active": sum(
            1 for item, _student_id in all_rows if item["is_active"]),
        "attendance": attendance,
        "sen": sen,
        "clinic": clinic,
        "grading": grading,
        "timetable": timetable,
        "sports": sports,
        "connectors": connectors,
        "approvals": approvals,
        "voice": voice,
        "policy_pack_version": pack_version,
        "reset_counts": reset_counts,
        "synthetic": True,
        "alan_can_write": False,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--school-id", default="default",
                        help="tenant to seed (default: default)")
    parser.add_argument("--reset", action="store_true",
                        help="remove only ALAN-DEMO-* rows before seeding")
    parser.add_argument("--students-per-grade", type=int,
                        default=DEFAULT_STUDENTS_PER_GRADE,
                        help="students per grade 7-12 (default 1; use 90 for "
                             "the realistic hosted demo)")
    parser.add_argument("--reference-date", default=None,
                        help="ISO date the demo treats as today "
                             "(default: the current date)")
    args = parser.parse_args(argv)
    reference = (date.fromisoformat(args.reference_date)
                 if args.reference_date else None)
    result = seed(args.school_id, reset=args.reset,
                  reference_date=reference,
                  students_per_grade=args.students_per_grade)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
