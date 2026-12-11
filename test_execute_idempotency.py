"""G3 idempotency hardening — concurrent first-time approve clicks.

The gate this file pins (docs/PROD-READINESS-PLAN.md §3 G3):

* two concurrent approve clicks on one pending action dispatch exactly once;
  the loser gets a typed 409 (or the stored-result replay), never a second
  provider call;
* a sequential double-click still replays the stored result;
* approve-vs-reject has exactly one winner and at most one dispatch;
* a curfew defer never claims EXECUTING (``execution_claimed_at`` stays NULL);
* a stale EXECUTING claim (>15 min) can be reclaimed by a new approve;
* a dispatch that raises before any outbox row exists reverts the claim to
  PENDING_HUMAN_APPROVAL (audited ``execution.claim_reverted``) so a human
  retry works; dispatch is then called again on the retry (2 calls total,
  exactly one successful execution).

All sends are fakes; nothing leaves the process. Postgres is the live one.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest
from fastapi.testclient import TestClient

import audit_log
import curfew_guard
import main
from rbac_test_support import session_headers

PRINCIPAL = "pytest-g3-principal"

CLOSED_WINDOW = {
    "allowed_now": False,
    "curfew_active": True,
    "release_at_utc": "2026-12-12T03:00:00+00:00",
    "release_at": "2026-12-12T03:00:00+00:00",
    "release_at_gst": "2026-12-12T07:00:00+04:00",
    "reason": curfew_guard.CURFEW_REASON,
    "local_time_gst": "2026-12-11T21:00:00+04:00",
    "priority": "ROUTINE",
    "bypassed_curfew": False,
}


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,),
        )
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM audit_log WHERE school_id=%s", (school_id,))
        cur.execute("DELETE FROM consent_tokens WHERE school_id=%s",
                    (school_id,))


@pytest.fixture()
def school():
    sid = f"g3_{uuid.uuid4().hex[:10]}"
    try:
        yield sid
    finally:
        _cleanup(sid)


def _headers(school_id: str) -> dict[str, str]:
    return session_headers("principal", school_id, person_id=PRINCIPAL)


def _stage(school_id: str, *, priority: str | None = None) -> str:
    payload: dict = {
        "school_id": school_id,
        "to": "parent@example.test",
        "body": "Synthetic G3 notice.",
        "channel": "email",
    }
    if priority:
        payload["priority"] = priority
    return main.approval_store.stage(
        "SEND_PARENT_NOTIFICATION", "FAMILY", "G3 idempotency test", payload)


def _approve(action_id: str, school_id: str):
    return TestClient(main.app).post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "approve", "reviewer": "principal"},
        headers=_headers(school_id),
    )


def _audit_rows(school_id: str, action: str) -> list[dict]:
    return [row for row in audit_log.query(school_id, limit=500)
            if row.get("action") == action]


def _outbox_count(school_id: str) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,))
        return int(cur.fetchone()[0])


class _BlockingDispatch:
    """Fake dispatch synchronized with the test thread via events.

    ``entered`` fires when the (single) dispatch call starts; the call then
    blocks on ``release`` so a second request can be issued while the first
    execution is genuinely in flight.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, record, action_id):
        with self._lock:
            self.calls.append(action_id)
        self.entered.set()
        assert self.release.wait(timeout=30), "test never released dispatch"
        return {"executed": True, "failed": False, "simulated": False,
                "outbox_id": 9100 + len(self.calls)}


def _run_in_thread(fn):
    box: dict = {}

    def target() -> None:
        try:
            box["response"] = fn()
        except BaseException as exc:  # surfaced by asserts in the main thread
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, box


# ---------------------------------------------------------------------------
# 1. Concurrent double-click: exactly one dispatch
# ---------------------------------------------------------------------------

def test_concurrent_approve_dispatches_exactly_once(school) -> None:
    action_id = _stage(school)
    dispatch = _BlockingDispatch()
    with patch.object(main, "_dispatch_side_effect", side_effect=dispatch):
        first_thread, first_box = _run_in_thread(
            lambda: _approve(action_id, school))
        assert dispatch.entered.wait(timeout=30), "first approve never dispatched"
        # The row must already be claimed while the first dispatch runs.
        in_flight = main.approval_store.get(action_id)
        assert in_flight["status"] == "EXECUTING"
        assert in_flight["execution_claimed_at"] is not None

        second = _approve(action_id, school)
        assert second.status_code == 409, second.text
        detail = second.json()["detail"]
        assert detail["code"] == "EXECUTION_IN_PROGRESS", detail
        assert PRINCIPAL in detail["message"], detail

        dispatch.release.set()
        first_thread.join(timeout=30)
    assert not first_thread.is_alive()
    assert "error" not in first_box, first_box.get("error")
    first = first_box["response"]
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "EXECUTED"
    assert dispatch.calls == [action_id]
    record = main.approval_store.get(action_id)
    assert record["status"] == "EXECUTED"
    assert record["approved_by_user_id"] == PRINCIPAL


def test_sequential_double_click_replays_stored_result(school) -> None:
    action_id = _stage(school)
    calls: list[str] = []

    def dispatch(record, aid):
        calls.append(aid)
        return {"executed": True, "failed": False, "simulated": False,
                "outbox_id": 9200}

    with patch.object(main, "_dispatch_side_effect", side_effect=dispatch):
        first = _approve(action_id, school)
        second = _approve(action_id, school)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["executed_result"]["idempotent"] is True
    assert calls == [action_id]
    assert main.approval_store.get(action_id)["status"] == "EXECUTED"


# ---------------------------------------------------------------------------
# 2. Approve vs reject race: exactly one winner
# ---------------------------------------------------------------------------

def test_reject_while_approve_in_flight_loses(school) -> None:
    action_id = _stage(school)
    dispatch = _BlockingDispatch()
    with patch.object(main, "_dispatch_side_effect", side_effect=dispatch):
        approve_thread, approve_box = _run_in_thread(
            lambda: _approve(action_id, school))
        assert dispatch.entered.wait(timeout=30)

        rejected = TestClient(main.app).post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "reject", "reviewer": "principal",
                  "note": "synthetic race rejection"},
            headers=_headers(school),
        )
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"]["code"] == \
            "EXECUTION_IN_PROGRESS", rejected.text

        dispatch.release.set()
        approve_thread.join(timeout=30)
    assert "error" not in approve_box, approve_box.get("error")
    assert approve_box["response"].status_code == 200
    assert dispatch.calls == [action_id]
    record = main.approval_store.get(action_id)
    assert record["status"] == "EXECUTED"
    assert record["resolution"] == "APPROVED"


# ---------------------------------------------------------------------------
# 3. Curfew defer never claims EXECUTING
# ---------------------------------------------------------------------------

def test_curfew_defer_does_not_claim_execution(school) -> None:
    action_id = _stage(school, priority="ROUTINE")
    calls: list[str] = []
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=CLOSED_WINDOW), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=lambda r, a: calls.append(a)):
        response = _approve(action_id, school)

    assert response.status_code == 202, response.text
    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_RELEASE"
    assert record["execution_claimed_at"] is None
    assert calls == []


# ---------------------------------------------------------------------------
# 4. Stale EXECUTING claim is reclaimable
# ---------------------------------------------------------------------------

def test_stale_executing_claim_is_reclaimed(school) -> None:
    action_id = _stage(school)
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=16)
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE approval_actions SET status='EXECUTING', "
            "execution_claimed_at=%s, approved_by_user_id='stale-actor' "
            "WHERE action_id=%s", (stale_at, action_id))
    seeded = main.approval_store.get(action_id)
    assert seeded["status"] == "EXECUTING"
    assert seeded["execution_claimed_at"] is not None

    calls: list[str] = []

    def dispatch(record, aid):
        calls.append(aid)
        return {"executed": True, "failed": False, "simulated": False,
                "outbox_id": 9300}

    with patch.object(main, "_dispatch_side_effect", side_effect=dispatch):
        response = _approve(action_id, school)

    assert response.status_code == 200, response.text
    assert calls == [action_id]
    record = main.approval_store.get(action_id)
    assert record["status"] == "EXECUTED"
    assert record["approved_by_user_id"] == PRINCIPAL
    reclaimed = _audit_rows(school, "execution.claim_reclaimed")
    assert len(reclaimed) == 1, reclaimed
    assert reclaimed[0]["detail"]["previous_actor"] == "stale-actor"


# ---------------------------------------------------------------------------
# 5. Dispatch raises before any outbox row: claim reverts, retry works
# ---------------------------------------------------------------------------

def test_dispatch_exception_without_outbox_reverts_claim(school) -> None:
    action_id = _stage(school)
    calls: list[str] = []

    def flaky(record, aid):
        calls.append(aid)
        if len(calls) == 1:
            raise RuntimeError("synthetic dispatch crash before outbox")
        return {"executed": True, "failed": False, "simulated": False,
                "outbox_id": 9400}

    client = TestClient(main.app, raise_server_exceptions=False)
    with patch.object(main, "_dispatch_side_effect", side_effect=flaky):
        first = client.post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(school))
        assert first.status_code == 500, first.text
        record = main.approval_store.get(action_id)
        assert record["status"] == "PENDING_HUMAN_APPROVAL", record
        assert record["execution_claimed_at"] is None
        assert _outbox_count(school) == 0
        reverted = _audit_rows(school, "execution.claim_reverted")
        assert len(reverted) == 1, reverted

        retry = client.post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(school))

    assert retry.status_code == 200, retry.text
    # Semantics implemented: the crashed attempt reached dispatch (call 1)
    # but wrote no outbox row and executed nothing; the retry is the one
    # successful execution (call 2). Exactly one EXECUTED resolution.
    assert calls == [action_id, action_id]
    record = main.approval_store.get(action_id)
    assert record["status"] == "EXECUTED"
    assert record["resolution"] == "APPROVED"
