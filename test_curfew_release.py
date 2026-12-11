"""G1 curfew queue-and-release — approvals held until 07:00 GST.

The gate this file pins:

* approving a routine message inside the 20:00-07:00 GST curfew returns 202,
  moves the row to ``PENDING_RELEASE`` and sends nothing;
* the release worker claims only due rows: 06:59 sends nothing, 07:00 sends
  exactly once, and a second tick sends nothing again;
* a crash after the provider accepted the message never resends (the
  ``SUCCEEDED`` outbox row is completed without another dispatch);
* revoked WhatsApp consent refuses the release, audits it, and returns the row
  to the human inbox;
* reject during the curfew still resolves REJECTED; urgent compliance executes
  immediately; ``force`` never bypasses the curfew;
* a batch mixes deferred and executed outcomes per item;
* preflight reports ``would_defer``/``release_at`` instead of a hard block.

Every address, name and message here is synthetic; transports are faked.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest
from fastapi.testclient import TestClient

import audit_log
import curfew_guard
import main
from alan import curfew_release_worker as worker
from approval_preflight import build_readiness
from rbac_test_support import session_headers

GST = timezone(timedelta(hours=4))
#: 21:00 GST — inside the curfew window.
CURFEW_NOW = datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc)
#: Next 07:00 GST, expressed in UTC.
RELEASE_AT = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
RELEASE_ISO = RELEASE_AT.isoformat()

CLOSED_WINDOW = {
    "allowed_now": False,
    "curfew_active": True,
    "release_at_utc": RELEASE_ISO,
    "release_at": RELEASE_ISO,
    "release_at_gst": "2026-12-12T07:00:00+04:00",
    "reason": curfew_guard.CURFEW_REASON,
    "local_time_gst": "2026-12-11T21:00:00+04:00",
    "priority": "ROUTINE",
    "bypassed_curfew": False,
}
OPEN_WINDOW = {
    "allowed_now": True,
    "curfew_active": False,
    "release_at_utc": None,
    "release_at": None,
    "release_at_gst": None,
    "reason": curfew_guard.OPEN_REASON,
    "local_time_gst": "2026-12-11T12:00:00+04:00",
    "priority": "ROUTINE",
    "bypassed_curfew": False,
}
URGENT_WINDOW = {
    **OPEN_WINDOW,
    "curfew_active": True,
    "local_time_gst": "2026-12-11T21:00:00+04:00",
    "priority": "URGENT_COMPLIANCE",
    "bypassed_curfew": True,
    "reason": curfew_guard.OPEN_REASON,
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
def school(monkeypatch):
    sid = f"curfew_{uuid.uuid4().hex[:10]}"
    previous = dict(main.API_KEYS)
    main.API_KEYS = {sid: "curfew-test-key"}
    try:
        yield sid
    finally:
        main.API_KEYS = previous
        _cleanup(sid)


def _headers(school_id: str) -> dict[str, str]:
    return session_headers("principal", school_id,
                           person_id="pytest-curfew-principal")


def _client() -> TestClient:
    return TestClient(main.app)


def _stage(school_id: str, *, priority: str = "ROUTINE",
           channel: str = "email", batch_id: str | None = None,
           consent_slug: str | None = None) -> str:
    payload: dict = {
        "school_id": school_id,
        "to": "parent@example.test",
        "body": "Synthetic curfew notice.",
        "priority": priority,
        "channel": channel,
    }
    if batch_id:
        payload["batch_id"] = batch_id
    if consent_slug:
        payload["consent_policy_slug"] = consent_slug
        payload["student_id"] = 987654
    return main.approval_store.stage(
        "SEND_PARENT_NOTIFICATION", "FAMILY", "curfew release test", payload)


def _defer(action_id: str) -> None:
    main.approval_store.defer(action_id, release_at=RELEASE_AT,
                              approved_by_user_id="pytest-curfew-principal",
                              approved_by_role="principal")


def _outbox_count(school_id: str) -> int:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
            (school_id,),
        )
        return int(cur.fetchone()[0])


def _audit_rows(school_id: str, action: str) -> list[dict]:
    return [row for row in audit_log.query(school_id, limit=500)
            if row.get("action") == action]


def _ready(_record) -> dict:
    # The real transport/evidence readiness is covered by the existing suite;
    # these tests pin the queue/release contract with fakes.
    return {"ready": True, "blockers": []}


def _fake_dispatch(sent: list):
    def dispatch(record, action_id):
        sent.append(action_id)
        return {"executed": True, "failed": False, "simulated": False,
                "outbox_id": 9000 + len(sent)}
    return dispatch


# ---------------------------------------------------------------------------
# 1. Approve inside the curfew queues; it does not send
# ---------------------------------------------------------------------------

def test_approve_during_curfew_queues_and_returns_202(school) -> None:
    action_id = _stage(school)
    sent: list = []
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=CLOSED_WINDOW), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=_fake_dispatch(sent)):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(school),
        )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "PENDING_RELEASE"
    assert body["deferred"] is True
    assert body["release_at"] == RELEASE_ISO
    assert "nothing has been sent" in body["message"].lower()

    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_RELEASE"
    assert record["release_at"] == RELEASE_AT
    assert record["deferred_reason"] == curfew_guard.DEFERRED_REASON
    assert record["approved_by_user_id"] == "pytest-curfew-principal"
    assert record["approved_by_role"] == "principal"
    assert sent == []
    assert _outbox_count(school) == 0
    assert len(_audit_rows(school, "approval.deferred")) == 1

    # A second click on the queued row is idempotent: still 202, still nothing
    # sent, and no second queue entry.
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=CLOSED_WINDOW), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=_fake_dispatch(sent)):
        repeated = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(school),
        )
    assert repeated.status_code == 202, repeated.text
    assert repeated.json()["status"] == "PENDING_RELEASE"
    assert "already approved and queued" in repeated.json()["message"]
    assert sent == []


def test_force_cannot_bypass_the_curfew(school) -> None:
    action_id = _stage(school)
    sent: list = []
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=CLOSED_WINDOW), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=_fake_dispatch(sent)):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal",
                  "force": True},
            headers=_headers(school),
        )
    assert response.status_code == 202, response.text
    assert main.approval_store.get(action_id)["status"] == "PENDING_RELEASE"
    assert sent == []


# ---------------------------------------------------------------------------
# 2. The worker releases at 07:00 GST, exactly once
# ---------------------------------------------------------------------------

def test_worker_releases_at_0700_and_never_twice(school) -> None:
    action_id = _stage(school)
    _defer(action_id)
    sent: list = []
    dispatch = _fake_dispatch(sent)

    before = worker.release_due(
        now=RELEASE_AT - timedelta(minutes=1), dispatch=dispatch,
        readiness=_ready)
    assert before["claimed"] == 0
    assert sent == []
    assert main.approval_store.get(action_id)["status"] == "PENDING_RELEASE"

    at_seven = worker.release_due(now=RELEASE_AT, dispatch=dispatch,
                                  readiness=_ready)
    assert at_seven["released"] == 1, at_seven
    assert sent == [action_id]
    assert main.approval_store.get(action_id)["status"] == "EXECUTED"

    again = worker.release_due(now=RELEASE_AT + timedelta(minutes=1),
                               dispatch=dispatch, readiness=_ready)
    assert again["claimed"] == 0
    assert again["released"] == 0
    assert sent == [action_id]
    assert len(_audit_rows(school, "curfew.released")) == 1


def test_succeeded_outbox_is_completed_without_a_second_dispatch(school) -> None:
    action_id = _stage(school)
    _defer(action_id)
    outbox = main.action_outbox_store.start(
        action_id, "curfewTest", {"school_id": school})
    main.action_outbox_store.succeed(outbox["id"], {"message_id": "synthetic"})

    sent: list = []
    summary = worker.release_due(now=RELEASE_AT, dispatch=_fake_dispatch(sent),
                                 readiness=_ready)
    assert summary["released"] == 1, summary
    assert sent == []
    record = main.approval_store.get(action_id)
    assert record["status"] == "EXECUTED"
    assert record["executed_result"]["idempotent"] is True


def test_running_outbox_from_a_crashed_tick_is_refused_not_retried(
        school) -> None:
    action_id = _stage(school)
    _defer(action_id)
    # Simulate a crash after the provider call but before the outcome landed:
    # the outbox row was claimed (RUNNING) and never succeeded.
    main.action_outbox_store.start(
        action_id, "curfewTest", {"school_id": school})

    sent: list = []
    summary = worker.release_due(now=RELEASE_AT, dispatch=_fake_dispatch(sent),
                                 readiness=_ready)
    assert summary["refused"] == 1, summary
    assert sent == []
    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    refusals = _audit_rows(school, "curfew.release_refused")
    assert refusals and \
        refusals[0]["detail"]["reason"] == worker.REFUSAL_UNCERTAIN


# ---------------------------------------------------------------------------
# 3. A revoked consent refuses the release and returns the row to a human
# ---------------------------------------------------------------------------

def test_readiness_blocker_refuses_release(school) -> None:
    action_id = _stage(school)
    _defer(action_id)
    sent: list = []
    summary = worker.release_due(
        now=RELEASE_AT, dispatch=_fake_dispatch(sent),
        readiness=lambda _record: {
            "ready": False,
            "blockers": [{"code": "EMAIL_TRANSPORT_DOWN"}],
        },
    )
    assert summary["refused"] == 1, summary
    assert sent == []
    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert record["deferred_reason"] == worker.REFUSAL_READINESS
    refusals = _audit_rows(school, "curfew.release_refused")
    assert refusals and refusals[0]["detail"]["blockers"] == \
        ["EMAIL_TRANSPORT_DOWN"]


def test_revoked_consent_refuses_release_and_keeps_row_visible(school) -> None:
    from alan import whatsapp as alan_whatsapp

    action_id = _stage(school, channel="whatsapp",
                       consent_slug=alan_whatsapp.CONSENT_POLICY_SLUG)
    _defer(action_id)
    sent: list = []
    summary = worker.release_due(now=RELEASE_AT, dispatch=_fake_dispatch(sent),
                                 readiness=_ready)

    assert summary["refused"] == 1, summary
    assert sent == []
    assert _outbox_count(school) == 0
    record = main.approval_store.get(action_id)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert record["release_at"] is None
    assert record["deferred_reason"] == worker.REFUSAL_CONSENT
    visible = [row["action_id"] for row in main.approval_store.pending(school)]
    assert action_id in visible
    refusals = _audit_rows(school, "curfew.release_refused")
    assert refusals and refusals[0]["detail"]["reason"] == \
        worker.REFUSAL_CONSENT


# ---------------------------------------------------------------------------
# 4. Reject / urgent / batch
# ---------------------------------------------------------------------------

def test_reject_during_curfew_resolves_rejected_without_dispatch(school) -> None:
    action_id = _stage(school)
    sent: list = []
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=CLOSED_WINDOW), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=_fake_dispatch(sent)):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "reject", "reviewer": "principal",
                  "note": "synthetic rejection"},
            headers=_headers(school),
        )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "REJECTED"
    assert main.approval_store.get(action_id)["status"] == "REJECTED"
    assert sent == []


def test_urgent_compliance_executes_immediately(school) -> None:
    action_id = _stage(school, priority="URGENT_COMPLIANCE")
    sent: list = []
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=URGENT_WINDOW), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=_fake_dispatch(sent)):
        response = _client().post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=_headers(school),
        )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "EXECUTED"
    assert sent == [action_id]
    assert len(_audit_rows(school, "curfew.released")) == 0


def test_batch_mixes_deferred_and_urgent_items(school) -> None:
    batch_id = f"curfew-batch-{uuid.uuid4().hex[:6]}"
    routine = _stage(school, priority="ROUTINE", batch_id=batch_id)
    urgent = _stage(school, priority="URGENT_COMPLIANCE", batch_id=batch_id)
    sent: list = []

    def window(now_utc=None, *, priority="ROUTINE", **_kwargs):
        return URGENT_WINDOW if str(priority).upper() == "URGENT_COMPLIANCE" \
            else CLOSED_WINDOW

    with patch.object(curfew_guard, "evaluate_curfew_window",
                      side_effect=window), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=_fake_dispatch(sent)):
        response = _client().post(
            "/api/v1/approvals/execute-batch",
            json={"batch_id": batch_id, "decision": "approve",
                  "reviewer": "principal"},
            headers=_headers(school),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"]["deferred"] == 1, body
    assert body["counts"]["executed"] == 1, body
    by_id = {item["action_id"]: item for item in body["items"]}
    assert by_id[routine]["status"] == "PENDING_RELEASE"
    assert by_id[routine]["release_at"] == RELEASE_ISO
    assert by_id[urgent]["status"] == "EXECUTED"
    assert sent == [urgent]


# ---------------------------------------------------------------------------
# 5. Preflight is advisory about the curfew
# ---------------------------------------------------------------------------

class _FakeAdapter:
    def target(self, action):
        return "curfewTest"

    def preflight(self, action, payload):
        return {"checks": [], "context": {}}


class _FakeOutbox:
    def get_by_key(self, key):
        return None


def test_preflight_reports_would_defer_for_a_routine_message() -> None:
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=CLOSED_WINDOW):
        result = build_readiness(
            {"action_id": "ACT-CURFEW-1",
             "action": "SEND_PARENT_NOTIFICATION",
             "payload": {"to": "parent@example.test",
                         "body": "Synthetic notice.",
                         "priority": "ROUTINE"}},
            _FakeAdapter(), _FakeOutbox(),
        )
    assert result["ready"] is True
    assert result["would_defer"] is True
    assert result["release_at"] == RELEASE_ISO
    assert "CURFEW_WOULD_DEFER" in [c["code"] for c in result["checks"]]


def test_preflight_reports_no_defer_for_urgent() -> None:
    with patch.object(curfew_guard, "evaluate_curfew_window",
                      return_value=URGENT_WINDOW):
        result = build_readiness(
            {"action_id": "ACT-CURFEW-2",
             "action": "SEND_PARENT_NOTIFICATION",
             "payload": {"to": "parent@example.test",
                         "body": "Synthetic notice.",
                         "priority": "URGENT_COMPLIANCE"}},
            _FakeAdapter(), _FakeOutbox(),
        )
    assert result["ready"] is True
    assert result["would_defer"] is False
    assert result["release_at"] is None
