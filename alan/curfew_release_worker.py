"""Curfew queue-and-release worker (Production Readiness G1).

A routine parent message approved inside the 20:00-07:00 GST curfew is not
refused any more. ``ApprovalStore.defer`` moves it to ``PENDING_RELEASE`` with
the next 07:00 GST instant and the decider's provenance. This worker is the
only thing that reads that column:

* **Atomic claim** — ``ApprovalStore.claim_due_for_release`` stamps
  ``release_claimed_at`` on the rows it returns with one ``UPDATE ... FOR UPDATE
  SKIP LOCKED``. Two workers (or two overlapping ticks) can never claim the same
  row.
* **Gates re-run** — before any dispatch the worker re-checks the curfew
  window, WhatsApp consent, the Teams account and the full approval readiness
  (transport, evidence, prior outbox). A gate that only a human can clear
  (revoked consent, disconnected account) returns the row to
  ``PENDING_HUMAN_APPROVAL`` with an audited refusal, where it stays visible.
* **Replay-safe dispatch** — the send goes through the same
  ``_dispatch_side_effect`` / ``action_outbox`` path as an interactive
  approval. A ``SUCCEEDED`` outbox row is completed without a second provider
  call; a ``RUNNING`` or ``FAILED`` row from an earlier attempt is refused
  rather than retried, so a crash after the provider accepted a message can
  never send it twice.
* **Audited** — ``curfew.released``, ``curfew.release_refused``,
  ``curfew.release_failed`` and ``curfew.release_deferred``.

The worker is read-only until it dispatches an already-approved row; it never
stages, approves or invents an action. Offline (``MSOE_LLM_EXTERNAL=off``) is
unaffected: no model is consulted.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import audit_log
import curfew_guard
import tenant_context

#: Actor written on every release audit row; no human is impersonated.
RELEASE_ACTOR = "alan.curfew_release"
#: On by default, like the brief and proactive workers. Set to ``off`` to stop.
WORKER_ENV = "MSOE_CURFEW_RELEASE_WORKER"
INTERVAL_ENV = "MSOE_CURFEW_RELEASE_INTERVAL_S"
DEFAULT_INTERVAL_S = 60.0
#: A claim older than this is re-claimable, so a crashed worker cannot strand
#: a row forever. The outbox sent-guard still prevents a duplicate send.
CLAIM_STALE_S = 900

REFUSAL_CONSENT = "WHATSAPP_CONSENT_REVOKED"
REFUSAL_TEAMS = "TEAMS_ACCOUNT_REVOKED"
REFUSAL_READINESS = "PREFLIGHT_BLOCKED"
REFUSAL_UNCERTAIN = "RELEASE_OUTCOME_UNCERTAIN"
REFUSAL_CURFEW = "CURFEW_STILL_ACTIVE"

_STOP = threading.Event()
_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER: Optional["_Scheduler"] = None


def _as_utc(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def worker_enabled() -> bool:
    raw = os.environ.get(WORKER_ENV, "on").strip().lower()
    return raw not in {"off", "0", "false", "no"}


def _interval_s() -> float:
    try:
        return max(5.0, float(os.environ.get(INTERVAL_ENV,
                                             DEFAULT_INTERVAL_S)))
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_S


def _main_module() -> Any:
    # Imported lazily: main imports this module only inside startup, and tests
    # import the worker directly.
    import main

    return main


def _audit(action: str, outcome: str, school_id: str,
           detail: dict[str, Any], *,
           event: str = audit_log.EVENT_APPROVAL) -> None:
    audit_log.record(event, action=action, outcome=outcome,
                     actor=RELEASE_ACTOR, school_id=school_id,
                     detail=detail)


def _school_of(record: dict[str, Any]) -> str:
    payload = record.get("payload") or {}
    return str(record.get("school_id") or payload.get("school_id")
               or "default")[:64]


def _readiness_fn(outbox: Any = None
                  ) -> Callable[[dict[str, Any]], dict[str, Any]]:
    main = _main_module()
    from approval_preflight import build_readiness

    store = outbox or main.action_outbox_store
    return lambda record: build_readiness(record, main.HOST_ADAPTER, store)


def _pre_dispatch_gate(record: dict[str, Any], *, now: datetime,
                       readiness: Callable[[dict[str, Any]],
                                           dict[str, Any]]
                       ) -> dict[str, Any]:
    """Re-run every safety gate that can have changed since approval.

    Returns ``{"kind": "ok"}``, ``{"kind": "refuse", ...}`` or
    ``{"kind": "reschedule", ...}``.  No side effect happens here.
    """
    action = str(record.get("action") or "")
    payload = record.get("payload") or {}
    school = _school_of(record)
    priority = str(payload.get("priority") or "").strip().upper()
    if priority:
        window = curfew_guard.evaluate_curfew_window(now, priority=priority)
        if not window.get("allowed_now"):
            return {"kind": "reschedule", "reason": REFUSAL_CURFEW,
                    "release_at": window.get("release_at_utc"),
                    "release_at_gst": window.get("release_at_gst")}
    consent_slug = str(payload.get("consent_policy_slug") or "").strip()
    if (action == "SEND_PARENT_NOTIFICATION" and consent_slug
            and str(payload.get("channel") or "").lower() == "whatsapp"):
        from alan import whatsapp as alan_whatsapp

        consent = alan_whatsapp.consent_state(school, payload.get("student_id"))
        if not consent.get("granted"):
            return {"kind": "refuse", "reason": REFUSAL_CONSENT,
                    "detail": consent.get("status") or "MISSING"}
    if action == "SEND_TEAMS_MESSAGE":
        from alan import teams as alan_teams

        account = alan_teams.account(school, payload.get("person_id"))
        if not account or account.get("status") != "ACTIVE":
            return {"kind": "refuse", "reason": REFUSAL_TEAMS,
                    "detail": "Teams account missing or revoked"}
    try:
        ready = readiness(record)
    except Exception as exc:  # fail closed: an unknown preflight is a refusal
        return {"kind": "refuse", "reason": REFUSAL_READINESS,
                "blockers": [f"{type(exc).__name__}: {exc}"]}
    if not ready.get("ready"):
        blockers = [str(c.get("code") or "") for c in
                    (ready.get("blockers") or [])]
        return {"kind": "refuse", "reason": REFUSAL_READINESS,
                "blockers": blockers}
    return {"kind": "ok"}


def _sent_guard(prior: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Decide from an earlier outbox row whether a release may dispatch.

    ``SUCCEEDED`` is the crash-after-success case: the provider already has the
    message, so the caller completes the row without calling it again.
    ``RUNNING``/``FAILED`` means an earlier attempt may have reached the
    provider but its outcome was never recorded.  Automatic retry is refused:
    a human can retry explicitly through the approval-gated outbox endpoint.
    """
    if not prior:
        return None
    status = str(prior.get("status") or "")
    if status == "SUCCEEDED":
        return {"kind": "already_sent"}
    if status in {"RUNNING", "FAILED"}:
        return {"kind": "refuse", "reason": REFUSAL_UNCERTAIN,
                "detail": f"outbox #{prior.get('id')} is {status}"}
    return None


def _release_one(record: dict[str, Any], *, now: datetime, store: Any,
                 outbox: Any,
                 dispatch: Callable[[dict[str, Any], str], dict[str, Any]],
                 readiness: Callable[[dict[str, Any]], dict[str, Any]]
                 ) -> dict[str, Any]:
    action_id = str(record.get("action_id") or "")
    school = _school_of(record)
    payload = record.get("payload") or {}
    prior = outbox.get_by_key(action_id)
    guard = _sent_guard(prior)
    if guard and guard["kind"] == "already_sent":
        result = {**(prior.get("result") or {}), "idempotent": True,
                  "outbox_id": prior.get("id")}
        store.complete_release(action_id, result)
        _audit("curfew.released", "EXECUTED", school,
               {"action_id": action_id, "action": record.get("action"),
                "idempotent": True, "outbox_id": prior.get("id"),
                "release_at": _iso(record.get("release_at"))},
               event=audit_log.EVENT_SIDE_EFFECT)
        return {"outcome": "released", "action_id": action_id,
                "action": record.get("action"), "idempotent": True,
                "outbox_id": prior.get("id")}
    if guard and guard["kind"] == "refuse":
        store.refuse_release(action_id, guard["reason"])
        _audit("curfew.release_refused", "REFUSED", school,
               {"action_id": action_id, "action": record.get("action"),
                "reason": guard["reason"], "detail": guard.get("detail"),
                "previous_outbox_id": (prior or {}).get("id"),
                "requires_human": True})
        return {"outcome": "refused", "action_id": action_id,
                "action": record.get("action"), "reason": guard["reason"]}

    gate = _pre_dispatch_gate(record, now=now, readiness=readiness)
    if gate["kind"] == "refuse":
        store.refuse_release(action_id, gate["reason"])
        _audit("curfew.release_refused", "REFUSED", school,
               {"action_id": action_id, "action": record.get("action"),
                "reason": gate["reason"], "detail": gate.get("detail"),
                "blockers": gate.get("blockers") or [],
                "release_at": _iso(record.get("release_at")),
                "requires_human": True})
        return {"outcome": "refused", "action_id": action_id,
                "action": record.get("action"), "reason": gate["reason"],
                "blockers": gate.get("blockers") or []}
    if gate["kind"] == "reschedule":
        next_at = gate.get("release_at")
        if not next_at:
            store.refuse_release(action_id, REFUSAL_CURFEW)
            _audit("curfew.release_refused", "REFUSED", school,
                   {"action_id": action_id, "action": record.get("action"),
                    "reason": REFUSAL_CURFEW, "requires_human": True})
            return {"outcome": "refused", "action_id": action_id,
                    "action": record.get("action"), "reason": REFUSAL_CURFEW}
        store.reschedule_release(action_id, next_at, gate["reason"])
        _audit("curfew.release_deferred", "DEFERRED", school,
               {"action_id": action_id, "action": record.get("action"),
                "reason": gate["reason"],
                "release_at": next_at,
                "release_at_gst": gate.get("release_at_gst")})
        return {"outcome": "rescheduled", "action_id": action_id,
                "action": record.get("action"),
                "release_at": next_at,
                "release_at_gst": gate.get("release_at_gst")}

    try:
        result = dispatch(record, action_id)
    except Exception as exc:  # the outbox path normally converts failures
        result = {"executed": False, "failed": True,
                  "error": f"{type(exc).__name__}: {exc}"}
    status = "FAILED" if result.get("failed") else "EXECUTED"
    try:
        store.complete_release(action_id, result, status=status)
    except KeyError:
        # A human rejected/withdrew the row while the provider call was in
        # flight. The send may already have happened: audit it loudly rather
        # than swallow the disagreement.
        _audit("curfew.release_failed", "FAILED", school,
               {"action_id": action_id, "action": record.get("action"),
                "reason": "STATE_CHANGED_DURING_RELEASE",
                "outbox_id": result.get("outbox_id"),
                "error": result.get("error")},
               event=audit_log.EVENT_SIDE_EFFECT)
        return {"outcome": "failed", "action_id": action_id,
                "action": record.get("action"),
                "reason": "STATE_CHANGED_DURING_RELEASE",
                "outbox_id": result.get("outbox_id")}
    if status == "FAILED":
        _audit("curfew.release_failed", "FAILED", school,
               {"action_id": action_id, "action": record.get("action"),
                "outbox_id": result.get("outbox_id"),
                "error": result.get("error"),
                "release_at": _iso(record.get("release_at"))},
               event=audit_log.EVENT_SIDE_EFFECT)
        return {"outcome": "failed", "action_id": action_id,
                "action": record.get("action"),
                "outbox_id": result.get("outbox_id"),
                "error": result.get("error")}
    _audit("curfew.released", "EXECUTED", school,
           {"action_id": action_id, "action": record.get("action"),
            "outbox_id": result.get("outbox_id"),
            "recipient_channel": payload.get("channel"),
            "release_at": _iso(record.get("release_at")),
            "simulated": bool(result.get("simulated"))},
           event=audit_log.EVENT_SIDE_EFFECT)
    return {"outcome": "released", "action_id": action_id,
            "action": record.get("action"),
            "outbox_id": result.get("outbox_id")}


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return None


def release_due(limit: int = 20, now: Optional[datetime] = None, *,
                store: Any = None,
                outbox: Any = None,
                dispatch: Optional[Callable[[dict[str, Any], str],
                                            dict[str, Any]]] = None,
                readiness: Optional[Callable[[dict[str, Any]],
                                             dict[str, Any]]] = None
                ) -> dict[str, Any]:
    """Claim and release every due, already-approved row (one bounded tick).

    ``now`` is injectable so a test (or an operator replay) can evaluate the
    exact 07:00 GST boundary.  ``store``/``outbox``/``dispatch``/``readiness``
    are injection seams for fakes; the defaults are the real PostgreSQL store,
    the real outbox and the real approved-dispatch path.
    """
    stamp = _as_utc(now)
    if store is None or outbox is None:
        main = _main_module()
        store = store or main.approval_store
        outbox = outbox or main.action_outbox_store
    if dispatch is None:
        main = _main_module()
        dispatch = main._dispatch_side_effect
    readiness = readiness or _readiness_fn(outbox)

    # The claim itself is cross-school: ApprovalStore.claim_due_for_release
    # runs it on the system connection (claim/discovery only) because due
    # rows must be found across every tenant before any tenant is known.
    # This worker opens no query connection of its own; the per-record
    # processing below is tenant-scoped.
    claimed = store.claim_due_for_release(
        limit=limit, now=stamp, stale_after_s=CLAIM_STALE_S)
    summary: dict[str, Any] = {
        "status": "OK",
        "checked_at": stamp.isoformat(),
        "claimed": len(claimed),
        "released": 0,
        "refused": 0,
        "failed": 0,
        "rescheduled": 0,
        "items": [],
    }
    for record in claimed:
        try:
            # Phase C2 per-record scope: gates (consent/teams/readiness),
            # outbox lookup, dispatch and store completion for this row all
            # run under the record's own tenant, restored afterwards.
            with tenant_context.tenant_scope(_school_of(record)):
                item = _release_one(record, now=stamp, store=store,
                                    outbox=outbox, dispatch=dispatch,
                                    readiness=readiness)
        except Exception as exc:  # one bad row must not stop the tick
            item = {"outcome": "failed",
                    "action_id": str(record.get("action_id") or ""),
                    "error": f"{type(exc).__name__}: {exc}"}
        summary["items"].append(item)
        key = item.get("outcome")
        if key in {"released", "refused", "failed", "rescheduled"}:
            summary[key] += 1
    return summary


def run_forever(interval_s: float = DEFAULT_INTERVAL_S) -> None:
    """Tick once immediately, then every ``interval_s`` until stopped."""
    wait_s = max(1.0, float(interval_s))
    while not _STOP.is_set():
        try:
            release_due()
        except Exception as exc:  # a worker must never kill the process
            print(f"[alan.curfew_release_worker] tick failed: "
                  f"{type(exc).__name__}: {exc}", flush=True)
        if _STOP.wait(wait_s):
            return


class _Scheduler(threading.Thread):
    def __init__(self, interval_s: float) -> None:
        super().__init__(name="alan-curfew-release", daemon=True)
        self.interval_s = interval_s

    def run(self) -> None:  # pragma: no cover - exercised through release_due
        run_forever(self.interval_s)


def start_scheduler() -> bool:
    """Start the in-process loop.  Safe to call on every boot and twice."""
    global _SCHEDULER
    if not worker_enabled():
        return False
    with _SCHEDULER_LOCK:
        if _SCHEDULER is not None and _SCHEDULER.is_alive():
            return False
        _STOP.clear()
        _SCHEDULER = _Scheduler(_interval_s())
        _SCHEDULER.start()
        return True


def stop_scheduler() -> None:
    global _SCHEDULER
    with _SCHEDULER_LOCK:
        _STOP.set()
        if _SCHEDULER is not None:
            _SCHEDULER = None


__all__ = [
    "CLAIM_STALE_S",
    "DEFAULT_INTERVAL_S",
    "RELEASE_ACTOR",
    "WORKER_ENV",
    "release_due",
    "run_forever",
    "start_scheduler",
    "stop_scheduler",
    "worker_enabled",
]
