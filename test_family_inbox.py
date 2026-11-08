"""Epic 5 — family deduplication, multilingual digest, PII and curfew."""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import family_inbox
import main
import security


def _new_school() -> str:
    return f"pytest_family_{uuid.uuid4().hex[:10]}"


def _seed_family(school_id: str, family_id: str, phone: str) -> list[int]:
    ids: list[int] = []
    with main.get_pg_cursor() as (cur, _conn):
        for index, (first, last, grade) in enumerate(
            [("Layla", "Al Noor", 7), ("Yousef", "Al Noor", 4)]
        ):
            cur.execute(
                """
                INSERT INTO students (
                    school_id, source_student_id, first_name, last_name, gender,
                    date_of_birth, grade_level, curriculum_track, school_name,
                    emirate, nationality, parent_full_name, parent_email,
                    parent_phone, vaccination_status, enrollment_date,
                    family_id, preferred_language
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING student_id
                """,
                (school_id, f"FAM-{uuid.uuid4().hex[:8]}", first, last,
                 "F" if index == 0 else "M", date(2012 + index, 3, 5),
                 grade, "British", "Pytest Family School", "Dubai", "UAE",
                 "Parent Al Noor", "parent@example.test", phone,
                 "up_to_date", date(2021, 9, 1), family_id, "en"),
            )
            ids.append(int(cur.fetchone()[0]))
    return ids


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM students WHERE school_id=%s", (school_id,))


@pytest.fixture()
def family():
    school_id = _new_school()
    family_id = f"{school_id}:fam"
    phone = "+971 50 333 4444"
    ids = _seed_family(school_id, family_id, phone)
    security.rate_limiter.reset()
    yield school_id, family_id, phone, ids
    _cleanup(school_id)


def test_priority_sorting_is_strict():
    events = [
        {"priority": "ROUTINE_DIGEST", "created_at": "2026-09-01T08:00:00+00:00"},
        {"priority": "URGENT_COMPLIANCE", "created_at": "2026-09-01T07:00:00+00:00"},
        {"priority": "ATTENDANCE_ALERT", "created_at": "2026-09-01T09:00:00+00:00"},
        {"priority": "GRADE_ANOMALY", "created_at": "2026-09-01T06:00:00+00:00"},
    ]
    ordered = family_inbox.sort_family_events(events)
    assert [event["priority"] for event in ordered] == list(family_inbox.PRIORITIES)


def test_multilingual_digest_rtl_french_hindi_and_curfew():
    events = [{
        "notification_id": 1,
        "priority": "ATTENDANCE_ALERT",
        "source_app": "alef",
        "title": "Absence recorded",
        "body": "Layla was absent. Call +971 50 123 4567 for details.",
        "student_name": "Layla Al Noor",
        "created_at": "2026-09-01T08:00:00+00:00",
    }]
    arabic = family_inbox.render_family_digest(
        "fam-1", events, language="ar", school_id="default",
        now_utc=datetime(2026, 9, 1, 17, 0, tzinfo=timezone.utc),
    )
    assert arabic["direction"] == "rtl"
    assert arabic["body"].startswith("\u202B") and arabic["body"].endswith("\u202C")
    assert 'dir="rtl"' in arabic["html_body"]
    assert "Layla Al Noor" in arabic["body"]
    assert "+971" not in arabic["body"]
    assert arabic["allowed_now"] is False
    assert arabic["release_at_utc"] == "2026-09-02T03:00:00+00:00"

    french = family_inbox.render_family_digest(
        "fam-1", events, language="fr", school_id="default",
        now_utc=datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc),
    )
    assert "Résumé familial" in french["subject"]
    assert "Cher parent" in french["body"]
    assert french["allowed_now"] is True

    hindi = family_inbox.render_family_digest(
        "fam-1", events, language="hi", school_id="default",
        now_utc=datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc),
    )
    assert "परिवार सारांश" in hindi["subject"]
    assert "प्रिय अभिभावक" in hindi["body"]

    urgent = family_inbox.render_family_digest(
        "fam-1", events, language="en", school_id="default", priority="URGENT_COMPLIANCE",
        now_utc=datetime(2026, 9, 1, 18, 0, tzinfo=timezone.utc),
    )
    assert urgent["allowed_now"] is True
    assert urgent["curfew_reason"] == "OPEN_WINDOW_OR_URGENT"


def test_ingest_deduplicates_multi_app_alerts(family):
    school_id, family_id, phone, ids = family
    event = {
        "school_id": school_id,
        "family_id": family_id,
        "student_id": ids[0],
        "source_app": "alef",
        "priority": "ATTENDANCE_ALERT",
        "title": "Absence alert",
        "body": f"Layla was marked absent. Parent phone {phone}",
    }
    first = family_inbox.ingest_family_event(event, school_id=school_id)
    second = family_inbox.ingest_family_event(event, school_id=school_id)
    assert first["deduplicated"] is False
    assert second["deduplicated"] is True
    assert first["notification_id"] == second["notification_id"]
    assert "+971" not in first["body"]
    assert "Layla" in first["body"]

    family_inbox.ingest_family_event({
        **event,
        "student_id": ids[1],
        "source_app": "schoolvoice",
        "priority": "URGENT_COMPLIANCE",
        "title": "Urgent compliance notice",
        "body": "Guardian pledge required.",
        "event_key": "urgent-1",
    }, school_id=school_id)

    # The same alert from a different app (no event_key) must still collapse.
    cross_app = family_inbox.ingest_family_event(
        {**event, "event_key": None, "source_app": "seesaw"},
        school_id=school_id,
    )
    assert cross_app["deduplicated"] is True
    assert cross_app["notification_id"] == first["notification_id"]

    listed = family_inbox.list_family_events(family_id, school_id)
    assert len(listed) == 2
    assert listed[0]["priority"] == "URGENT_COMPLIANCE"


def test_family_endpoints_dispatch_and_queue(family):
    school_id, family_id, phone, ids = family
    for index, priority in enumerate(("ROUTINE_DIGEST", "ATTENDANCE_ALERT")):
        family_inbox.ingest_family_event({
            "school_id": school_id,
            "family_id": family_id,
            "student_id": ids[index],
            "source_app": "sis",
            "priority": priority,
            "title": f"Notice {index}",
            "body": "Layla and Yousef both need the same reminder.",
            "event_key": f"evt-{index}",
        }, school_id=school_id)

    main.API_KEYS = {school_id: "family-test-key"}
    client = TestClient(main.app)
    inbox = client.get(
        f"/api/v1/families/{family_id}/inbox",
        headers={"X-API-Key": "family-test-key"},
    )
    assert inbox.status_code == 200, inbox.text
    assert inbox.json()["count"] == 2
    assert inbox.json()["events"][0]["priority"] == "ATTENDANCE_ALERT"

    dispatched = client.post(
        f"/api/v1/families/{family_id}/dispatch-digest",
        json={"language": "en", "mark_dispatched": True,
              "now_utc": "2026-09-01T08:00:00+00:00"},
        headers={"X-API-Key": "family-test-key"},
    )
    assert dispatched.status_code == 200, dispatched.text
    body = dispatched.json()
    assert body["status"] == "DISPATCHED"
    assert body["dispatched_count"] == 2
    assert "Layla" in body["body"]

    remaining = client.get(
        f"/api/v1/families/{family_id}/inbox",
        headers={"X-API-Key": "family-test-key"},
    )
    assert remaining.json()["count"] == 0
    all_events = client.get(
        f"/api/v1/families/{family_id}/inbox?include_dispatched=true",
        headers={"X-API-Key": "family-test-key"},
    )
    assert all_events.json()["count"] == 2

    family_inbox.ingest_family_event({
        "school_id": school_id,
        "family_id": family_id,
        "student_id": ids[0],
        "source_app": "seesaw",
        "priority": "ROUTINE_DIGEST",
        "title": "After-hours notice",
        "body": "Please review the class newsletter.",
        "event_key": "evt-late",
    }, school_id=school_id)
    queued = client.post(
        f"/api/v1/families/{family_id}/dispatch-digest",
        json={"language": "ar", "mark_dispatched": True,
              "now_utc": "2026-09-01T18:00:00+00:00"},  # 22:00 GST
        headers={"X-API-Key": "family-test-key"},
    )
    assert queued.status_code == 200, queued.text
    assert queued.json()["status"] == "QUEUED"
    assert queued.json()["dispatched_count"] == 0
    assert queued.json()["release_at_utc"] == "2026-09-02T03:00:00+00:00"


def test_student_sync_assigns_deterministic_family_id(family):
    school_id, _family_id, phone, _ids = family
    import sis_adapter
    source_id = f"SYNCFAM-{uuid.uuid4().hex[:6]}"
    result = sis_adapter.sync_students([{
        "school_id": school_id,
        "source_student_id": source_id,
        "first_name": "Sibling",
        "last_name": "Sync",
        "parent_phone": "+971 55 777 8888",
        "preferred_language": "ar",
    }], dialect="canonical", school_id=school_id)
    assert result["upserted"] == 1
    expected = f"{school_id}:971557778888"
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT family_id, preferred_language FROM students "
            "WHERE school_id=%s AND source_student_id=%s",
            (school_id, source_id),
        )
        row = cur.fetchone()
    assert row[0] == expected
    assert row[1] == "ar"
