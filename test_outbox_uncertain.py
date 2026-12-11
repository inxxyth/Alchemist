"""OUTCOME_UNCERTAIN guard — stale RUNNING outbox rows must never auto-resend.

Provider idempotency keys are unavailable on Meta/Gmail, so a dispatch that
crashed after the provider call but before the outbox outcome landed leaves a
RUNNING row whose outcome is unknowable.  Once that row is older than
``OUTCOME_UNCERTAIN_AFTER_S`` (default 900s) ``ActionOutbox.start`` must move
it to FAILED with the ``OUTCOME_UNCERTAIN`` prefix, every dispatch helper must
return that failed result without calling a provider, ``due_failed`` must
exclude it from auto-retry, and no path may resurrect it to RUNNING.  Fresh
RUNNING rows keep the in-progress semantics (execute 409 / helper refusal),
ordinary FAILED rows still retry, and SUCCEEDED rows still replay.

All providers are counting fakes; Postgres is the live local test database.
Rows are tenant-scoped to a throwaway school and deleted on teardown.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")

import pytest
from fastapi.testclient import TestClient

import action_outbox
import audit_log
import main
from rbac_test_support import session_headers

PRINCIPAL = "pytest-uncertain-principal"
PREFIX = getattr(action_outbox, "OUTCOME_UNCERTAIN_PREFIX", "OUTCOME_UNCERTAIN")


def _cleanup(school_id: str) -> None:
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "DELETE FROM action_outbox WHERE action_id IN "
            "(SELECT action_id FROM approval_actions WHERE school_id=%s) "
            "OR payload->>'school_id'=%s",
            (school_id, school_id),
        )
        cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                    (school_id,))
        cur.execute("DELETE FROM audit_log WHERE school_id=%s", (school_id,))


@pytest.fixture()
def school():
    sid = f"uncertain_{uuid.uuid4().hex[:10]}"
    try:
        yield sid
    finally:
        _cleanup(sid)


class FakeWhatsApp:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, payload, **kwargs):
        self.calls.append({"payload": payload, "kwargs": dict(kwargs)})
        return {"message_id": f"wamid.fake.{len(self.calls)}",
                "table": "whatsappCloud", "channel": "whatsapp",
                "idempotent": False}


class FakeMail:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, payload, **kwargs):
        self.calls.append({"payload": payload, "kwargs": dict(kwargs)})
        return {"message_id": f"mail.fake.{len(self.calls)}"}


def _explode(*_args, **_kwargs):  # pragma: no cover - must never run
    raise AssertionError("provider must not be called for a blocked row")


def _stage(school_id: str) -> str:
    payload = {
        "school_id": school_id,
        "to": "+971500000000",
        "body": "Synthetic uncertain-outcome notice.",
        "channel": "whatsapp",
    }
    return main.approval_store.stage(
        "SEND_PARENT_NOTIFICATION", "FAMILY", "OUTCOME_UNCERTAIN test", payload)


def _seed_running(action_id: str, school_id: str, *, age: timedelta,
                  target: str = "whatsappCloud",
                  key: str | None = None) -> dict:
    row = main.action_outbox_store.start(
        action_id, target, {"school_id": school_id}, idempotency_key=key)
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE action_outbox SET status='RUNNING', "
            "created_at=NOW()-%s, updated_at=NOW()-%s WHERE id=%s",
            (age, age, row["id"]))
    return row


def _approve(action_id: str, school_id: str, *, force: bool = False):
    return TestClient(main.app).post(
        f"/api/v1/approvals/{action_id}/execute",
        json={"decision": "approve", "reviewer": "principal", "force": force},
        headers=session_headers("principal", school_id, person_id=PRINCIPAL),
    )


# ---------------------------------------------------------------------------
# 1. Stale RUNNING: guarded at dispatch, never resurrectable
# ---------------------------------------------------------------------------

def test_stale_running_dispatch_never_calls_provider(school) -> None:
    action_id = _stage(school)
    seeded = _seed_running(action_id, school, age=timedelta(minutes=20))
    record = main.approval_store.get(action_id)
    fake = FakeWhatsApp()
    with patch.object(main.messaging, "deliver_whatsapp", fake), \
            patch.object(main.mail_transport, "deliver", _explode):
        result = main._dispatch_side_effect(record, action_id)
        again = main._dispatch_side_effect(record, action_id)

    row = main.action_outbox_store.get(seeded["id"])
    assert fake.calls == []
    for outcome in (result, again):
        assert outcome["failed"] is True, outcome
        assert outcome["error"].startswith(PREFIX), outcome
        assert outcome["outbox_id"] == seeded["id"], outcome
        assert outcome.get("uncertain") is True, outcome
    # The second dispatch must not resurrect the uncertain row.
    assert row["status"] == "FAILED", row
    assert str(row["last_error"]).startswith(PREFIX), row
    assert row["dead_letter"] is True, row


def test_stale_executing_reclaim_resolves_failed_uncertain(school) -> None:
    action_id = _stage(school)
    seeded = _seed_running(action_id, school, age=timedelta(minutes=20))
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=16)
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE approval_actions SET status='EXECUTING', "
            "execution_claimed_at=%s, approved_by_user_id='stale-actor' "
            "WHERE action_id=%s", (stale_at, action_id))

    fake = FakeWhatsApp()
    with patch.object(main.messaging, "deliver_whatsapp", fake), \
            patch.object(main.mail_transport, "deliver", _explode):
        response = _approve(action_id, school, force=True)

    assert response.status_code == 200, response.text
    executed = response.json()["executed_result"]
    assert executed["failed"] is True, executed
    assert executed["error"].startswith(PREFIX), executed
    assert fake.calls == []
    assert main.approval_store.get(action_id)["status"] == "EXECUTED"
    row = main.action_outbox_store.get(seeded["id"])
    assert row["status"] == "FAILED", row
    assert str(row["last_error"]).startswith(PREFIX), row
    # The execute FAILED audit carries the uncertain flag (whitelisted keys).
    audits = [
        r for r in audit_log.query(school, limit=500)
        if r.get("event_type") == audit_log.EVENT_SIDE_EFFECT
        and r.get("outcome") == "FAILED"
        and (r.get("detail") or {}).get("action_id") == action_id
    ]
    assert audits, "no FAILED side-effect audit for the uncertain resolution"
    assert (audits[0]["detail"].get("result") or {}).get("uncertain") is True


# ---------------------------------------------------------------------------
# 2. Fresh RUNNING: in-progress semantics, no provider call
# ---------------------------------------------------------------------------

def test_fresh_running_execute_conflicts_without_provider(school) -> None:
    action_id = _stage(school)
    _seed_running(action_id, school, age=timedelta(seconds=5))
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE approval_actions SET status='EXECUTING', "
            "execution_claimed_at=NOW(), approved_by_user_id='other-actor' "
            "WHERE action_id=%s", (action_id,))

    fake = FakeWhatsApp()
    with patch.object(main.messaging, "deliver_whatsapp", fake), \
            patch.object(main.mail_transport, "deliver", _explode):
        response = _approve(action_id, school, force=True)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "EXECUTION_IN_PROGRESS"
    assert fake.calls == []


def test_fresh_running_helper_refuses_in_progress(school) -> None:
    action_id = _stage(school)
    seeded = _seed_running(action_id, school, age=timedelta(seconds=5))
    record = main.approval_store.get(action_id)
    fake = FakeWhatsApp()
    with patch.object(main.messaging, "deliver_whatsapp", fake):
        result = main._dispatch_side_effect(record, action_id)

    assert fake.calls == []
    assert result["failed"] is True, result
    assert "IN_PROGRESS" in result["error"], result
    # Still claimed by the in-flight attempt: neither failed nor uncertain.
    assert main.action_outbox_store.get(seeded["id"])["status"] == "RUNNING"


# ---------------------------------------------------------------------------
# 3. Ordinary FAILED retries; SUCCEEDED replays (both unchanged)
# ---------------------------------------------------------------------------

def test_ordinary_failed_retries_provider(school) -> None:
    action_id = _stage(school)
    seeded = _seed_running(action_id, school, age=timedelta(seconds=5))
    main.action_outbox_store.fail(seeded["id"], "RuntimeError: provider down")
    record = main.approval_store.get(action_id)
    fake = FakeWhatsApp()
    with patch.object(main.messaging, "deliver_whatsapp", fake):
        result = main._dispatch_side_effect(record, action_id)

    assert len(fake.calls) == 1
    assert result["failed"] is False, result
    assert main.action_outbox_store.get(seeded["id"])["status"] == "SUCCEEDED"


def test_succeeded_replay_unchanged(school) -> None:
    action_id = _stage(school)
    seeded = _seed_running(action_id, school, age=timedelta(minutes=30))
    main.action_outbox_store.succeed(
        seeded["id"],
        {"message_id": "wamid.stored", "failed": False,
         "table": "whatsappCloud"})
    record = main.approval_store.get(action_id)
    fake = FakeWhatsApp()
    with patch.object(main.messaging, "deliver_whatsapp", fake):
        result = main._dispatch_side_effect(record, action_id)

    assert fake.calls == []
    assert result["idempotent"] is True, result
    assert result["message_id"] == "wamid.stored", result


# ---------------------------------------------------------------------------
# 4. due_failed / sync_loop exclude uncertain rows
# ---------------------------------------------------------------------------

def test_due_failed_excludes_uncertain_includes_ordinary(school) -> None:
    ordinary_id = _stage(school)
    ordinary = _seed_running(ordinary_id, school, age=timedelta(seconds=5))
    main.action_outbox_store.fail(ordinary["id"], "RuntimeError: boom")

    uncertain_id = _stage(school)
    uncertain = _seed_running(uncertain_id, school, age=timedelta(seconds=5))
    with main.get_pg_cursor() as (cur, _conn):
        # Even a FAILED-uncertain row that is (wrongly) due must be excluded
        # by the prefix rule alone, not only by dead_letter.
        cur.execute(
            "UPDATE action_outbox SET status='FAILED', last_error=%s, "
            "dead_letter=FALSE, next_attempt_at=NOW()-INTERVAL '1 minute' "
            "WHERE id=%s",
            (f"{PREFIX}: provider may have been called; "
             "human reconciliation required", uncertain["id"]))
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "UPDATE action_outbox SET next_attempt_at=NOW()-INTERVAL '1 minute' "
            "WHERE id=%s", (ordinary["id"],))

    # due_failed() is global and id-ordered with a hard LIMIT of 200; the
    # shared dev database carries a backlog of older due rows that would push
    # these fresh rows past the limit.  Park only the older due rows (saving
    # their exact next_attempt_at) for the duration of the assertion, then
    # restore them untouched.
    parked: list[tuple] = []
    with main.get_pg_cursor() as (cur, _conn):
        cur.execute(
            "SELECT id, next_attempt_at FROM action_outbox "
            "WHERE status='FAILED' AND dead_letter=FALSE "
            "AND next_attempt_at IS NOT NULL AND next_attempt_at<=NOW() "
            "AND id<%s AND id NOT IN (%s, %s)",
            (ordinary["id"], ordinary["id"], uncertain["id"]))
        parked = cur.fetchall()
        if parked:
            cur.execute(
                "UPDATE action_outbox "
                "SET next_attempt_at=NOW()+INTERVAL '100 years' "
                "WHERE id=ANY(%s)", ([p[0] for p in parked],))
    try:
        due_ids = {r["action_id"]
                   for r in main.action_outbox_store.due_failed(limit=200)}
        assert ordinary_id in due_ids
        assert uncertain_id not in due_ids
    finally:
        if parked:
            with main.get_pg_cursor() as (cur, _conn):
                cur.executemany(
                    "UPDATE action_outbox SET next_attempt_at=%s WHERE id=%s",
                    [(p[1], p[0]) for p in parked])


def test_sync_loop_skips_uncertain_rows(school) -> None:
    spec = importlib.util.spec_from_file_location(
        "gibbon_sync_loop_uncertain",
        Path(__file__).parent / "scripts" / "gibbon" / "sync_loop.py")
    sync_loop = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync_loop)

    calls: list = []
    uncertain_row = {
        "id": 987654, "action_id": "ACT-UNCERT01",
        "last_error": f"{PREFIX}: provider may have been called",
    }
    with patch.object(main.action_outbox_store, "due_failed",
                      return_value=[uncertain_row]), \
            patch.object(main, "_dispatch_side_effect",
                         side_effect=lambda r, a: calls.append(a)):
        summary = sync_loop.retry_due_outbox(limit=20)

    assert calls == []
    assert summary["attempted"] == 1, summary
    assert "uncertain" in str(summary["results"][0]).lower(), summary


# ---------------------------------------------------------------------------
# 5. Store threshold is env-overridable
# ---------------------------------------------------------------------------

def test_outcome_uncertain_threshold_env_override(school, monkeypatch) -> None:
    monkeypatch.setenv("MSOE_OUTBOX_OUTCOME_UNCERTAIN_AFTER_S", "60")

    stale_id = _stage(school)
    seeded = _seed_running(stale_id, school, age=timedelta(seconds=300))
    row = main.action_outbox_store.start(
        stale_id, "whatsappCloud", {"school_id": school})
    assert row["status"] == "FAILED", row
    assert row.get("uncertain") is True, row
    assert str(row["last_error"]).startswith(PREFIX), row
    assert row["id"] == seeded["id"]

    fresh_id = _stage(school)
    fresh = _seed_running(fresh_id, school, age=timedelta(seconds=10))
    row2 = main.action_outbox_store.start(
        fresh_id, "whatsappCloud", {"school_id": school})
    # Fresh RUNNING keeps the existing re-claim semantics at the store level…
    assert row2["status"] == "RUNNING", row2
    assert row2["attempts"] == fresh["attempts"] + 1, row2
    # …but is flagged so dispatch helpers refuse to send a second time.
    assert row2.get("already_running") is True, row2
    assert row2.get("uncertain") is not True, row2


# ---------------------------------------------------------------------------
# 6. Other dispatch helpers honour the guard (campaign, DOM sinker)
# ---------------------------------------------------------------------------

def test_campaign_stale_recipient_never_calls_mail(school) -> None:
    campaign_key = f"uncertain-{uuid.uuid4().hex[:8]}"
    action_id = f"ACT-UC{uuid.uuid4().hex[:8].upper()}"
    recipient_key = hashlib.sha256(
        f"{campaign_key}:email:fam-1".encode("utf-8")).hexdigest()[:16]
    seeded = _seed_running(
        action_id, school, age=timedelta(minutes=20), target="email",
        key=f"campaign:{campaign_key}:{recipient_key}")
    record = {
        "action": main.campaign_service.CAMPAIGN_ACTION,
        "payload": {
            "school_id": school,
            "recipients": [{"to": "parent@example.test", "family_id": "fam-1"}],
            "campaign_key": campaign_key,
            "subject": "Synthetic circular",
            "body": "Synthetic body",
        },
    }
    mail = FakeMail()
    with patch.object(main.curfew_guard, "evaluate_curfew_window",
                      return_value={"allowed_now": True}), \
            patch.object(main.mail_transport, "deliver", mail):
        result = main._dispatch_campaign(record, action_id)

    assert mail.calls == []
    assert result["sent"] == 0, result
    assert result["failed_count"] == 1, result
    assert result.get("uncertain_count") == 1, result
    row = main.action_outbox_store.get(seeded["id"])
    assert row["status"] == "FAILED", row
    assert str(row["last_error"]).startswith(PREFIX), row


def test_dom_sinker_stale_running_never_calls_portal(school) -> None:
    action_id = f"ACT-UC{uuid.uuid4().hex[:8].upper()}"
    seeded = _seed_running(action_id, school, age=timedelta(minutes=20),
                           target="adek_pass")
    record = {"action": "SYNC_SEN_TO_ESIS_PASS",
              "payload": {"school_id": school}}
    calls: list = []
    with patch.object(
            main, "execute_dom_sink",
            side_effect=lambda *a, **kw: calls.append(a)):
        result = main._dispatch_dom_sinker(record, action_id)

    assert calls == []
    assert result["failed"] is True, result
    assert result["error"].startswith(PREFIX), result
    assert result["outbox_id"] == seeded["id"], result
    assert main.action_outbox_store.get(seeded["id"])["status"] == "FAILED"
