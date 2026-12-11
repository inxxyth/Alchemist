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
from rbac_test_support import session_headers

ACTION = "SEND_PARENT_NOTIFICATION"
OTHER_SCHOOL = "pytest_other_tenant"
_KEY_SCHOOLS: dict[str, str] = {}


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

def _new_school() -> str:
    return f"pytest_m1_{uuid.uuid4().hex[:10]}"


def _headers(key: str = "m1-test-key") -> dict[str, str]:
    school = _KEY_SCHOOLS.get(key)
    if school:
        return session_headers("principal", school,
                               person_id=f"pytest-m1-{key}")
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


def _pending_children(source_action_id: str) -> list[str]:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT action_id FROM approval_actions "
            "WHERE payload->>'restaged_from' = %s "
            "AND status = 'PENDING_HUMAN_APPROVAL' "
            "ORDER BY action_id",
            (source_action_id,),
        )
        return [row[0] for row in cur.fetchall()]


@pytest.fixture()
def school(monkeypatch):
    sid = _new_school()
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    main.API_KEYS = {sid: "m1-test-key", OTHER_SCHOOL: "other-test-key"}
    _KEY_SCHOOLS.clear()
    _KEY_SCHOOLS.update({"m1-test-key": sid,
                         "other-test-key": OTHER_SCHOOL})
    yield sid
    _KEY_SCHOOLS.clear()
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


# ---------------------------------------------------------------------------
# Re-stage: one new pending row, nothing executed
# ---------------------------------------------------------------------------

def _reject(client, action_id: str, note: str = "Wrong cohort.") -> None:
    response = client.post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "reject", "reviewer": "principal", "note": note},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text


def test_restage_creates_one_pending_row_and_no_outbox_row(school, client):
    action_id = _stage(school)
    _reject(client, action_id, "Wrong cohort: retry after the roster fix.")

    response = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={"reviewer": "principal"},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] is True
    assert body["idempotent"] is False
    assert body["status"] == "STAGED"

    new_id = body["new_action_id"]
    assert new_id and new_id != action_id
    children = _pending_children(action_id)
    assert children == [new_id]

    new_record = main.approval_store.get(new_id)
    assert new_record["status"] == "PENDING_HUMAN_APPROVAL"
    assert new_record["action"] == ACTION
    assert new_record["school_id"] == school
    assert new_record["payload"]["restaged_from"] == action_id
    assert new_record["payload"]["restage_note"] == \
        "Wrong cohort: retry after the roster fix."

    # A re-stage is a queue row and nothing else.
    assert _outbox_rows(action_id) == []
    assert _outbox_rows(new_id) == []

    # The rejected action stays readable as history.
    source = main.approval_store.get(action_id)
    assert source["status"] == "REJECTED"
    assert source["rejection_reason"] == "Wrong cohort: retry after the roster fix."


def test_second_restage_does_not_duplicate(school, client):
    action_id = _stage(school)
    _reject(client, action_id)

    first = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={}, headers=_headers(),
    ).json()
    second = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={}, headers=_headers(),
    ).json()

    assert first["created"] is True
    assert second["created"] is False
    assert second["idempotent"] is True
    assert second["status"] == "ALREADY_PENDING"
    assert second["new_action_id"] == first["new_action_id"]
    assert _pending_children(action_id) == [first["new_action_id"]]


def test_restage_carries_the_rejection_note_by_default(school, client):
    action_id = _stage(school)
    _reject(client, action_id, "Send it in Arabic, not English.")
    body = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={}, headers=_headers(),
    ).json()
    assert body["note"] == "Send it in Arabic, not English."
    assert body["approval"]["payload"]["restage_note"] == \
        "Send it in Arabic, not English."


def test_restage_accepts_a_new_note(school, client):
    action_id = _stage(school)
    _reject(client, action_id, "Wrong cohort.")
    body = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={"note": "Roster corrected; send now."},
        headers=_headers(),
    ).json()
    assert body["approval"]["payload"]["restage_note"] == \
        "Roster corrected; send now."


def test_restage_refuses_a_non_rejected_action(school, client):
    action_id = _stage(school)
    response = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={}, headers=_headers(),
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "RESTAGE_NOT_REJECTED"
    assert _pending_children(action_id) == []


def test_restage_refuses_an_unknown_action(school, client):
    response = client.post(
        "/api/v1/approvals/ACT-99999/restage", json={}, headers=_headers(),
    )
    assert response.status_code == 404


def test_cross_tenant_restage_is_refused(school, client):
    action_id = _stage(school)
    _reject(client, action_id)

    response = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={"school_id": OTHER_SCHOOL},
        headers=_headers("other-test-key"),
    )
    assert response.status_code == 403
    assert _pending_children(action_id) == []


def test_restage_without_the_approvals_permission_is_refused(school, client):
    """The API refuses independently of whether the UI hid the button."""
    action_id = _stage(school)
    _reject(client, action_id)

    original = main.API_KEYS
    main.API_KEYS = {school: "reader-key"}
    try:
        client.headers.update({"X-API-Key": "reader-key"})
        # A service key carries every permission, so simulate a browser
        # session whose permission set lacks `approvals`.
        from starlette.requests import Request as StarletteRequest

        scope = {
            "type": "http", "method": "POST", "path": "/",
            "headers": [], "query_string": b"", "state": {
                "school_id": school, "person_id": "reader",
                "permissions": ["chat"], "role": "teacher",
            },
        }
        request = StarletteRequest(scope)
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as refused:
            main.restage_approval(
                action_id,
                main.ApprovalRestageRequest(reviewer="reader"),
                request,
            )
        assert refused.value.status_code == 403
        assert _pending_children(action_id) == []
    finally:
        main.API_KEYS = original
        client.headers.pop("X-API-Key", None)


def test_restage_is_well_under_three_seconds(school, client):
    """The operator's click must reach a pending row in under three seconds."""
    action_id = _stage(school)
    _reject(client, action_id, "Retry.")

    response = client.post(
        f"/api/v1/approvals/{action_id}/restage",
        json={}, headers=_headers(),
    )
    assert response.status_code == 200, response.text
    elapsed_ms = response.json()["elapsed_ms"]
    assert elapsed_ms < 3000, f"re-stage took {elapsed_ms} ms"
    # Recorded in the run output so the gate number is not a guess.
    print(f"[M1] re-stage to pending row: {elapsed_ms} ms")


# ---------------------------------------------------------------------------
# Recently rejected actions feed the inbox's re-stage panel
# ---------------------------------------------------------------------------

def test_rejected_list_carries_the_note_and_chip(school, client):
    action_id = _stage(school)
    _reject(client, action_id, "Wrong cohort.")

    response = client.get("/api/v1/approvals/rejected", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["school_id"] == school
    entries = [row for row in body["rejected_actions"]
               if row["action_id"] == action_id]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["rejection_reason"] == "Wrong cohort."
    assert entry["rejection"]["note"] == "Wrong cohort."
    assert entry["rejection"]["memory"]["scope"] == "workflow"


def test_rejected_list_is_tenant_scoped(school, client):
    action_id = _stage(school)
    _reject(client, action_id)

    response = client.get(
        "/api/v1/approvals/rejected", headers=_headers("other-test-key"))
    assert response.status_code == 200
    body = response.json()
    assert body["school_id"] == OTHER_SCHOOL
    assert [row["action_id"] for row in body["rejected_actions"]] == []


def test_an_older_rejection_does_not_borrow_a_newer_note(school, client):
    """The chip is per action type; it may only speak for its own action."""
    older = _stage(school)
    _reject(client, older, "First reason: wrong cohort.")
    newer = _stage(school)
    _reject(client, newer, "Second reason: wrong language.")

    old_block = client.get(
        f"/api/v1/approvals/{older}", headers=_headers()).json()["rejection"]
    assert old_block["note"] == "First reason: wrong cohort."
    assert old_block["memory"] is None

    new_block = client.get(
        f"/api/v1/approvals/{newer}", headers=_headers()).json()["rejection"]
    assert new_block["note"] == "Second reason: wrong language."
    assert new_block["memory"]["action_id"] == newer


def test_rejected_feed_never_repeats_one_note_across_actions(school, client):
    first = _stage(school)
    _reject(client, first, "First reason.")
    second = _stage(school)
    _reject(client, second, "Second reason.")

    feed = client.get(
        "/api/v1/approvals/rejected", headers=_headers()).json()
    by_id = {row["action_id"]: row for row in feed["rejected_actions"]}
    assert by_id[first]["rejection"]["note"] == "First reason."
    assert by_id[second]["rejection"]["note"] == "Second reason."


# ---------------------------------------------------------------------------
# Reconciler: reports, never repairs
# ---------------------------------------------------------------------------

def test_reconciler_reports_a_rejected_action_with_an_outbox_row(school, client):
    action_id = _stage(school)
    _reject(client, action_id)

    # Force the impossible state a bug would produce.
    row = main.action_outbox_store.start(action_id, "syntheticTarget", {})
    main.action_outbox_store.succeed(row["id"], {"synthetic": True})

    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    kinds = [finding["kind"] for finding in report["findings"]]
    assert "REJECTED_WITH_OUTBOX" in kinds
    assert report["read_only"] is True
    assert report["repaired"] is False

    # Read-only means read-only: the outbox row is still there.
    assert [item["status"] for item in _outbox_rows(action_id)] == ["SUCCEEDED"]


def test_reconciler_reports_executed_without_outbox(school, client):
    action_id = _stage(school)
    main.approval_store.resolve(action_id, "APPROVED", {"executed": True})

    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    findings = [f for f in report["findings"]
                if f["kind"] == "EXECUTED_WITHOUT_OUTBOX"]
    assert [f["action_id"] for f in findings] == [action_id]


def test_reconciler_ignores_a_simulated_execution(school, client):
    action_id = _stage(school)
    main.approval_store.resolve(
        action_id, "APPROVED", {"simulated": True, "logged": True})

    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    codes = [f["kind"] for f in report["findings"]
             if f.get("action_id") == action_id]
    assert "EXECUTED_WITHOUT_OUTBOX" not in codes


def test_reconciler_reports_an_orphan_outbox_row(school, client):
    orphan = main.action_outbox_store.start(
        "ACT-00000", "syntheticTarget",
        {"synthetic": True, "school_id": school})
    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    orphans = [f for f in report["findings"] if f["kind"] == "ORPHAN_OUTBOX"]
    assert any(f["outbox_id"] == orphan["id"] for f in orphans)


def test_reconciler_never_reports_another_tenants_orphan(school, client):
    """An unattributable or foreign row must not leak into this school."""
    foreign = main.action_outbox_store.start(
        "ACT-00000", "syntheticTarget",
        {"synthetic": True, "school_id": OTHER_SCHOOL})
    unattributed = main.action_outbox_store.start(
        "ACT-00001", "syntheticTarget", {"synthetic": True})
    try:
        report = client.get(
            "/api/v1/approvals/reconciliation", headers=_headers()).json()
        orphan_ids = {f["outbox_id"] for f in report["findings"]
                      if f["kind"] == "ORPHAN_OUTBOX"}
        assert foreign["id"] not in orphan_ids
        assert unattributed["id"] not in orphan_ids
    finally:
        with main.get_pg_cursor() as (cur, _conn):
            cur.execute("DELETE FROM action_outbox WHERE id IN (%s, %s)",
                        (foreign["id"], unattributed["id"]))


def test_reconciler_reports_duplicate_restages(school, client):
    action_id = _stage(school)
    _reject(client, action_id)
    # Two pending re-stages can only exist if something bypassed the API; the
    # reconciler must still name it.
    alan_approvals.stage_restage(
        school_id=school, source_action_id=action_id,
        source=main.approval_store.get(action_id), note="first", actor="tester")
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute("SELECT nextval('approval_actions_seq')")
        forced = f"ACT-{int(cur.fetchone()[0]):05d}"
        cur.execute(
            """
            INSERT INTO approval_actions
                (action_id, school_id, action, category, reason, payload)
            VALUES (%s, %s, %s, 'WRITE', 'forced duplicate', %s::jsonb)
            """,
            (forced, school, ACTION,
             '{"restaged_from": "%s"}' % action_id),
        )
    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    duplicates = [f for f in report["findings"]
                  if f["kind"] == "DUPLICATE_RESTAGE"]
    assert any(f["action_id"] == action_id for f in duplicates)


def test_reconciler_reports_a_clean_school_as_clean(school, client):
    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    assert report["school_id"] == school
    assert report["mismatch_count"] == 0
    assert report["findings"] == []
    assert set(report["by_kind"]) == set(alan_approvals.MISMATCH_KINDS)


def test_reconciler_does_not_retry_a_failed_outbox_row(school, client):
    """A failed row stays visible and retryable; the reconciler leaves it."""
    action_id = _stage(school)
    main.approval_store.resolve(
        action_id, "APPROVED", {"executed": False, "failed": True})
    row = main.action_outbox_store.start(action_id, "syntheticTarget", {})
    main.action_outbox_store.fail(row["id"], "synthetic failure")

    report = client.get(
        "/api/v1/approvals/reconciliation", headers=_headers()).json()
    assert report["failed_outbox_visible"] == 1
    assert "FAILED_OUTBOX" not in report["by_kind"]
    assert [item["status"] for item in _outbox_rows(action_id)] == ["FAILED"]
