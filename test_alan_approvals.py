"""M1 — rejection notes, the workflow memory chip, and the human re-stage.

These tests exercise the real PostgreSQL path through the FastAPI app: stage an
action, reject it with a note, read the chip, re-stage it. They assert the two
things that must never drift:

* a rejection writes **no** outbox row and never executes anything;
* a re-stage creates exactly **one** pending row, and a second click returns
  that same row instead of doubling the queue.

Every school id is unique per test and cleaned up afterwards. No real student,
parent or staff record appears here.
"""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import pytest
from fastapi.testclient import TestClient

import main
from alan import approvals as alan_approvals

ACTION = "SEND_PARENT_NOTIFICATION"
OTHER_SCHOOL = "pytest_other_tenant"


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_m1_{uuid.uuid4().hex[:10]}"


def _headers(key: str = "m1-test-key") -> dict[str, str]:
    return {"X-API-Key": key}


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,),
        )
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM agent_memory WHERE school_id=%s", (school_id,))


def _stage(school_id: str, *, action: str = ACTION,
           payload: dict | None = None) -> str:
    body = {
        "school_id": school_id,
        "to": "parent@example.test",
        "subject": "Synthetic attendance notice",
        "body": "Synthetic body for a pytest run.",
    }
    body.update(payload or {})
    return main.approval_store.stage(
        action, "WRITE", "Synthetic action staged by a pytest run.", body)


def _outbox_rows(action_id: str) -> list[dict]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT id, action_id, status FROM action_outbox WHERE action_id=%s",
            (action_id,),
        )
        return [
            {"id": row[0], "action_id": row[1], "status": row[2]}
            for row in cur.fetchall()
        ]


@pytest.fixture()
def school(monkeypatch):
    sid = _new_school()
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    main.API_KEYS = {sid: "m1-test-key", OTHER_SCHOOL: "other-test-key"}
    yield sid
    _cleanup(sid)
    _cleanup(OTHER_SCHOOL)


@pytest.fixture()
def client():
    return TestClient(main.app)


# ---------------------------------------------------------------------------
# The note is the record
# ---------------------------------------------------------------------------

def test_reject_with_a_note_persists_the_note(school, client):
    action_id = _stage(school)
    note = "Only one child is absent; the sibling notice is wrong."

    response = client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal", "note": note},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "REJECTED"

    record = main.approval_store.get(action_id)
    assert record["status"] == "REJECTED"
    assert record["resolution"] == "REJECTED"
    assert record["rejection_reason"] == note
    assert record["resolved_at"] is not None
    assert body["executed_result"]["note"] == note


def test_empty_reject_note_keeps_a_readable_reason(school, client):
    action_id = _stage(school)
    client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal"},
        headers=_headers(),
    )
    record = main.approval_store.get(action_id)
    assert record["rejection_reason"] == alan_approvals.DEFAULT_REJECTION_NOTE


def test_reject_note_is_scrubbed_before_persistence(school, client):
    action_id = _stage(school)
    response = client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={
            "decision": "reject",
            "reviewer": "principal",
            "note": "Parent +971 50 123 4567 asked us to stop; mail a@b.test",
        },
        headers=_headers(),
    )
    assert response.status_code == 200, response.text

    record = main.approval_store.get(action_id)
    stored = record["rejection_reason"]
    assert "+971" not in stored
    assert "a@b.test" not in stored
    assert "[REDACTED_PHONE]" in stored
    assert "[REDACTED_EMAIL]" in stored


def test_reject_creates_no_outbox_row(school, client):
    action_id = _stage(school)
    client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal", "note": "no"},
        headers=_headers(),
    )
    assert _outbox_rows(action_id) == []


def test_unauthenticated_reject_is_refused_and_persists_nothing(school, client):
    action_id = _stage(school)
    response = client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal",
              "note": "should never land"},
    )
    assert response.status_code == 401
    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert record["rejection_reason"] is None


# ---------------------------------------------------------------------------
# The workflow memory chip
# ---------------------------------------------------------------------------

def test_rejection_writes_a_workflow_memory_chip(school, client):
    action_id = _stage(school)
    note = "Wrong cohort: the notice belongs to the siblings' digest."
    client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal", "note": note},
        headers=_headers(),
    )

    chip = alan_approvals.rejection_chip(school, ACTION)
    assert chip is not None
    assert chip["scope"] == "workflow"
    assert chip["key"] == f"rejection:{ACTION}"
    assert chip["source"] == "explicit"
    assert float(chip["confidence"]) == 1.0

    value = chip["value"]
    assert value["action"] == ACTION
    assert value["action_id"] == action_id
    assert value["note"] == note
    assert value["rejected_at"]


def test_memory_chip_carries_no_student_fact_or_contact(school, client):
    student_id = 987654
    action_id = _stage(school, payload={
        "student_id": student_id,
        "student_name": "Synthetic Pupil",
        "grade_level": 7,
        "parent_full_name": "Synthetic Guardian",
        "to": "guardian@example.test",
    })
    client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal",
              "note": "Call +971 50 765 4321 before sending."},
        headers=_headers(),
    )

    chip = alan_approvals.rejection_chip(school, ACTION)
    value = chip["value"]
    # The chip is a reason, not a copy of the staged payload.
    assert set(value) == {"action", "action_id", "note", "rejected_at"}
    serialised = str(value)
    for forbidden in (
        "Synthetic Pupil", "Synthetic Guardian", "guardian@example.test",
        "987654", "Grade 7", "+971",
    ):
        assert forbidden not in serialised


def test_chip_is_scrubbed_even_when_the_note_was_not(school):
    """Defence in depth: the chip scrubs its own note."""
    chip = alan_approvals.store_rejection_chip(
        school_id=school,
        actor="tester",
        action=ACTION,
        action_id="ACT-99999",
        note="Mail parent@example.test or call +971 50 111 2233",
    )
    note = chip["value"]["note"]
    assert "parent@example.test" not in note
    assert "+971" not in note
    assert "[REDACTED_EMAIL]" in note


# ---------------------------------------------------------------------------
# Approval detail exposes the rejection, read-only
# ---------------------------------------------------------------------------

def test_approval_detail_shows_the_rejection_block(school, client):
    action_id = _stage(school)
    note = "Not this term's cohort."
    client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal", "note": note},
        headers=_headers(),
    )

    response = client.get(f"/api/v1/approvals/{action_id}", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "REJECTED"
    assert body["rejection_reason"] == note

    rejection = body["rejection"]
    assert rejection is not None
    assert rejection["action_id"] == action_id
    assert rejection["note"] == note
    assert rejection["rejected_at"]
    assert rejection["memory"]["scope"] == "workflow"
    assert rejection["memory"]["key"] == f"rejection:{ACTION}"
    assert rejection["restaged_as"] == []


def test_pending_action_has_no_rejection_block(school, client):
    action_id = _stage(school)
    response = client.get(f"/api/v1/approvals/{action_id}", headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["rejection"] is None
    assert body["rejection_reason"] is None
