#!/usr/bin/env python3
"""Seed the synthetic clinic demo. NEVER uses real student data.

Run inside the API container:

    python scripts/seed_clinic_demo.py --school-id default --reset

It creates students with source ids ``CLINIC-DEMO-*`` and controlled episodes:
repeat visits, a five-student gastro cluster, repeated injury, one stale open
episode, one overdue follow-up and attendance rows for correlation. ``--reset``
deletes only rows belonging to those synthetic students.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datetime import date, datetime, timedelta, timezone
from typing import Any

import psycopg2
from psycopg2.extras import Json, RealDictCursor

import clinic_service

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
PREFIX = "CLINIC-DEMO-"


def _connect():
    return psycopg2.connect(**PG, connect_timeout=5)


def _students(school_id: str) -> list[dict[str, Any]]:
    return [
        {"source": "001", "first": "Amina", "last": "Al Noor", "grade": 7,
         "email": "parent.001@example.test", "phone": "+971500010001"},
        {"source": "002", "first": "Bilal", "last": "Hassan", "grade": 7,
         "email": "parent.002@example.test", "phone": "+971500010002"},
        {"source": "003", "first": "Sara", "last": "Khan", "grade": 8,
         "email": "parent.003@example.test", "phone": "+971500010003"},
        {"source": "004", "first": "Omar", "last": "Farah", "grade": 8,
         "email": "parent.004@example.test", "phone": "+971500010004"},
        {"source": "005", "first": "Leila", "last": "Mansour", "grade": 9,
         "email": "parent.005@example.test", "phone": "+971500010005"},
        {"source": "006", "first": "Yousef", "last": "Ali", "grade": 9,
         "email": "parent.006@example.test", "phone": "+971500010006"},
    ]


def _upsert_students(cur, school_id: str) -> dict[str, int]:
    ids: dict[str, int] = {}
    for item in _students(school_id):
        source_id = f"{PREFIX}{item['source']}"
        family = f"{school_id}:{item['phone'][1:]}"
        cur.execute(
            """
            INSERT INTO students (
                school_id, source_student_id, first_name, last_name, gender,
                grade_level, curriculum_track, school_name, emirate,
                nationality, parent_full_name, parent_email, parent_phone,
                preferred_language, family_id, vaccination_status,
                enrollment_date, is_active
            ) VALUES (%s,%s,%s,%s,'F',%s,'British','MSOE Academy Dubai',
                      'Dubai','UAE',%s,%s,%s,'en',%s,'up_to_date','2026-08-25',TRUE)
            ON CONFLICT (school_id, source_student_id) DO UPDATE SET
                first_name=EXCLUDED.first_name,
                last_name=EXCLUDED.last_name,
                grade_level=EXCLUDED.grade_level,
                parent_full_name=EXCLUDED.parent_full_name,
                parent_email=EXCLUDED.parent_email,
                parent_phone=EXCLUDED.parent_phone,
                family_id=EXCLUDED.family_id,
                is_active=TRUE
            RETURNING student_id
            """,
            (school_id, source_id, item["first"], item["last"], item["grade"],
             f"Parent of {item['first']}", item["email"], item["phone"],
             family),
        )
        ids[item["source"]] = int(cur.fetchone()["student_id"])
    return ids


def _reset(cur, school_id: str, ids: dict[str, int]) -> None:
    student_ids = list(ids.values())
    text_ids = [str(i) for i in student_ids]
    cur.execute(
        "SELECT episode_id FROM clinic_episodes WHERE school_id=%s "
        "AND student_id = ANY(%s)", (school_id, student_ids))
    episode_ids = [str(row["episode_id"]) for row in cur.fetchall()]
    cur.execute(
        "DELETE FROM clinic_medications WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM clinic_actions WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM clinic_observations WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM clinic_followups WHERE school_id=%s AND "
        "(student_id = ANY(%s) OR episode_id = ANY(%s))",
        (school_id, student_ids, [int(i) for i in episode_ids] or [0]))
    cur.execute(
        "DELETE FROM clinic_episodes WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM clinic_student_profiles WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM family_notifications WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM consent_tokens WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    cur.execute(
        "DELETE FROM attendance_logs WHERE school_id=%s AND student_id = ANY(%s)",
        (school_id, student_ids))
    if text_ids or episode_ids:
        cur.execute(
            "DELETE FROM approval_actions WHERE school_id=%s AND ("
            "payload->>'student_id' = ANY(%s) OR "
            "payload->>'clinic_episode_id' = ANY(%s))",
            (school_id, text_ids, episode_ids))
        cur.execute(
            "DELETE FROM action_outbox WHERE payload->>'school_id'=%s AND ("
            "payload->>'student_id' = ANY(%s) OR "
            "payload->>'clinic_episode_id' = ANY(%s))",
            (school_id, text_ids, episode_ids))


def _episode(cur, school_id: str, student_id: int, complaint: str,
             days_ago: float, *, triage: str = "routine",
             status: str = "CLOSED", safeguarding: bool = False,
             outcome: str | None = None) -> int:
    opened = datetime.now(timezone.utc) - timedelta(days=days_ago)
    if status == "CLOSED" and not outcome:
        outcome = "returned_to_class"
    cur.execute(
        """
        INSERT INTO clinic_episodes (
            school_id, student_id, opened_at, closed_at, opened_by,
            arrival_source, presenting_complaint, triage_level,
            temperature_c, notification_required, safeguarding_flag,
            status, outcome, disposition_reason
        ) VALUES (%s,%s,%s,%s,'demo-nurse','walk_in',%s,%s,%s,FALSE,%s,%s,%s,%s)
        RETURNING episode_id
        """,
        (school_id, student_id, opened, opened if status in {"CLOSED", "INCOMPLETE"} else None,
         complaint, triage, 38.4 if complaint == "fever" else None,
         safeguarding, status, outcome,
         "Synthetic demo record" if outcome else None),
    )
    return int(cur.fetchone()["episode_id"])


def seed(school_id: str, *, reset: bool) -> dict[str, Any]:
    clinic_service.ensure_schema()
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            ids = _upsert_students(cur, school_id)
            if reset:
                _reset(cur, school_id, ids)
            # Profiles and consents.
            cur.execute(
                """
                INSERT INTO clinic_student_profiles (
                    school_id, student_id, allergies, chronic_conditions,
                    emergency_contact_name, emergency_contact_phone, updated_by
                ) VALUES (%s,%s,%s,'[]','Parent of Amina','+971500010001','demo')
                ON CONFLICT (school_id, student_id) DO UPDATE SET
                    allergies=EXCLUDED.allergies, updated_by='demo'
                """,
                (school_id, ids["001"],
                 Json([{"code": "penicillin", "label": "Penicillin",
                       "severity": "high"}])),
            )
            now = datetime.now(timezone.utc)
            # Expired paracetamol consent for Amina (the refusal demo).
            expired_hash = hashlib.sha256(secrets.token_bytes(24)).hexdigest()
            cur.execute(
                "INSERT INTO consent_tokens (token_hash, school_id, student_id, "
                "policy_slug, expires_at, consumed_at, consent_given) "
                "VALUES (%s,%s,%s,'clinic_medication:paracetamol',%s,%s,TRUE) "
                "ON CONFLICT (token_hash) DO NOTHING",
                (expired_hash, school_id, ids["001"],
                 now - timedelta(days=1), now - timedelta(days=2)),
            )
            # Valid paracetamol consent for Bilal (the allowed demo).
            valid_hash = hashlib.sha256(secrets.token_bytes(24)).hexdigest()
            cur.execute(
                "INSERT INTO consent_tokens (token_hash, school_id, student_id, "
                "policy_slug, expires_at, consumed_at, consent_given) "
                "VALUES (%s,%s,%s,'clinic_medication:paracetamol',%s,%s,TRUE) "
                "ON CONFLICT (token_hash) DO NOTHING",
                (valid_hash, school_id, ids["002"],
                 now + timedelta(days=365), now - timedelta(days=2)),
            )
            # Repeat visits for Amina (4 in 21 days).
            repeat_ids = []
            for index, days_ago in enumerate((21, 14, 7, 3)):
                repeat_ids.append(_episode(
                    cur, school_id, ids["001"],
                    ["headache", "fever", "headache", "gastro"][index],
                    days_ago))
            # Five-student gastro cluster in the last 5 days.
            for key in ("001", "002", "003", "004", "005"):
                _episode(cur, school_id, ids[key], "gastro",
                         1 + (int(key) % 3), triage="urgent")
            # Repeated injury for Bilal.
            _episode(cur, school_id, ids["002"], "injury", 40,
                     safeguarding=True)
            _episode(cur, school_id, ids["002"], "injury", 5,
                     safeguarding=True)
            # One stale open episode.
            _episode(cur, school_id, ids["006"], "headache", 1.25,
                     status="OPEN")
            # Attendance correlation for Amina.
            for days_ago in (2, 9, 16):
                cur.execute(
                    "INSERT INTO attendance_logs (school_id, student_id, "
                    "attendance_date, status, minutes_present, notes) "
                    "VALUES (%s,%s,%s,'absent',0,'Clinic demo absence') "
                    "ON CONFLICT (student_id, attendance_date) DO NOTHING",
                    (school_id, ids["001"],
                     (now - timedelta(days=days_ago)).date()),
                )
            # Overdue follow-up.
            cur.execute(
                "INSERT INTO clinic_followups (school_id, student_id, episode_id, "
                "source, reason_code, reason, owner, due_date, created_by) "
                "VALUES (%s,%s,%s,'repeat_visit','REPEAT_VISIT_REVIEW',%s,"
                "'wellbeing_team',%s,'demo') "
                "ON CONFLICT (school_id, COALESCE(student_id, 0), reason_code) "
                "WHERE status='OPEN' DO NOTHING",
                (school_id, ids["001"], repeat_ids[0],
                 "Repeat clinic visits need a wellbeing review.",
                 (now - timedelta(days=1)).date()),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "status": "SEEDED",
        "school_id": school_id,
        "students": len(ids),
        "repeat_visits": 4,
        "outbreak_students": 5,
        "safeguarding_injuries": 2,
        "expired_consent": "CLINIC-DEMO-001",
        "valid_consent": "CLINIC-DEMO-002",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--school-id", default="default")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    result = seed(str(args.school_id)[:64], reset=args.reset)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
