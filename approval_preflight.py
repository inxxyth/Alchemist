"""Read-only approval readiness checks.

The approval inbox must explain an action *before* a human commits it.  This
module composes the host's preflight checks with the durable outbox state so
``execute_approval`` can refuse a write that is already known to be
impossible.  It never mutates the host, the approval, or the outbox.
"""

from __future__ import annotations

from typing import Any

import clinic_service
import curfew_guard
import grading_engine

_CLINIC_LOCAL_ACTIONS = {
    "CLINIC_ADMINISTER_MEDICATION",
    "APPLY_CLINIC_ATTENDANCE_EFFECT",
}
# GRADING-1: an approved grade publish is a local, replay-safe write. There is
# no external SIS/gradebook write in v1.
_GRADING_LOCAL_ACTIONS = {
    grading_engine.PUBLISH_ACTION,
}


def _check(code: str, ok: bool, severity: str, detail: str,
           source: str) -> dict[str, Any]:
    return {
        "code": code,
        "ok": bool(ok),
        "severity": severity,
        "detail": detail,
        "source": source,
    }


def _curfew_check(action: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Hold an explicitly-routine parent message during the UAE curfew.

    Only payloads that declare a ``priority`` are gated, so legacy approval
    rows keep their existing behaviour. The agent's ``notification.draft``
    declares ``ROUTINE``; ``URGENT_COMPLIANCE`` bypasses the window as the
    guard documents. The check is read-only: it blocks execution, it never
    schedules or sends anything.
    """
    if action != "SEND_PARENT_NOTIFICATION":
        return None
    priority = str(payload.get("priority") or "").strip().upper()
    if not priority:
        return None
    window = curfew_guard.evaluate_curfew_window(priority=priority)
    if window.get("allowed_now"):
        return None
    release = str(window.get("release_at_gst") or "")
    release_time = release[11:16] if len(release) >= 16 else "07:00"
    return _check(
        "CURFEW_ACTIVE", False, "blocker",
        f"Routine parent message held until {release_time} GST "
        f"({window.get('reason') or 'UAE school curfew'}).",
        "curfew_guard",
    )


def _outbox_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "status": row.get("status"),
        "attempts": row.get("attempts"),
        "last_error": row.get("last_error"),
        "dead_letter": row.get("dead_letter"),
    }


def build_readiness(record: dict[str, Any], adapter: Any,
                    outbox: Any) -> dict[str, Any]:
    """Return ``{ready, checks, blockers, warnings, context, outbox}``.

    ``adapter`` supplies ``target()`` and ``preflight()``.  A ``simulated``
    action (no host target) is allowed with a warning: nothing leaves the
    instance.  A previous FAILED/RUNNING outbox row blocks a retry unless the
    caller explicitly forces it.
    """
    action = str(record.get("action") or "")
    payload = record.get("payload") or {}
    action_id = str(record.get("action_id") or "")
    checks: list[dict[str, Any]] = []
    context: dict[str, Any] = {}

    target = adapter.target(action)
    if action in _GRADING_LOCAL_ACTIONS:
        checks.append(_check(
            "LOCAL_GRADING_WRITE", True, "warning",
            f"{action} is an approval-gated local gradebook write; "
            "no external SIS write.",
            "grading_engine",
        ))
        submission_id = int(payload.get("grading_submission_id") or 0)
        try:
            submission = grading_engine.get_submission(
                str(payload.get("school_id") or record.get("school_id")
                    or "default"),
                submission_id,
            )
        except Exception as exc:
            submission = None
            context["grading_publish"] = {
                "submission_id": submission_id,
                "error": f"{type(exc).__name__}: {exc}",
            }
        if submission is None:
            checks.append(_check(
                "GRADING_SUBMISSION_MISSING", False, "blocker",
                f"Grading submission {submission_id} does not exist in this school.",
                "grading_engine",
            ))
        else:
            unresolved = [
                answer for answer in submission.get("answers") or []
                if answer.get("score") is None
                or answer.get("requires_human_review")
            ]
            context["grading_publish"] = {
                "submission_id": submission_id,
                "status": submission.get("status"),
                "percentage": submission.get("percentage"),
                "final_grade": submission.get("final_grade"),
                "unresolved_answers": len(unresolved),
                "anomaly_reasons": submission.get("anomaly_reasons") or [],
            }
            if str(submission.get("status")) == "PUBLISHED":
                checks.append(_check(
                    "ALREADY_PUBLISHED", True, "warning",
                    "This grading submission is already published; "
                    "the write is replay-safe.",
                    "grading_engine",
                ))
            elif str(submission.get("status")) != "PENDING_APPROVAL":
                checks.append(_check(
                    "GRADING_NOT_PENDING", False, "blocker",
                    f"Grading submission status is {submission.get('status')}, "
                    "not PENDING_APPROVAL.",
                    "grading_engine",
                ))
            if unresolved:
                checks.append(_check(
                    "GRADING_UNRESOLVED_REVIEW", False, "blocker",
                    f"{len(unresolved)} answer(s) still need moderation.",
                    "grading_engine",
                ))
    elif action in _CLINIC_LOCAL_ACTIONS:
        checks.append(_check(
            "LOCAL_CLINIC_WRITE", True, "warning",
            f"{action} is an approval-gated local clinic write; no host write.",
            "clinic_service",
        ))
        if action == "CLINIC_ADMINISTER_MEDICATION":
            try:
                safety = clinic_service.check_medication_safety(
                    str(payload.get("school_id") or record.get("school_id")
                        or "default"),
                    int(payload.get("student_id") or 0),
                    str(payload.get("medication_code") or ""),
                )
            except Exception as exc:
                safety = {"allowed": False,
                          "refusal_code": "MEDICATION_CHECK_FAILED",
                          "reason": f"Medication safety check failed: {type(exc).__name__}",
                          "evidence": []}
            context["clinic_medication"] = safety
            if safety.get("allowed"):
                checks.append(_check(
                    "CLINIC_MEDICATION_SAFE", True, "warning",
                    "Consent and allergy checks passed at approval time.",
                    "clinic_service",
                ))
            else:
                checks.append(_check(
                    "CLINIC_MEDICATION_BLOCKED", False, "blocker",
                    f"{safety.get('refusal_code')}: {safety.get('reason')}",
                    "clinic_service",
                ))
        elif action == "APPLY_CLINIC_ATTENDANCE_EFFECT":
            checks.append(_check(
                "CLINIC_ATTENDANCE_EPISODE",
                bool(payload.get("clinic_episode_id") or payload.get("episode_id")),
                "blocker",
                "Attendance effect is linked to a clinic episode."
                if (payload.get("clinic_episode_id") or payload.get("episode_id"))
                else "Attendance effect has no clinic episode id.",
                "clinic_service",
            ))
    elif target is None:
        checks.append(_check(
            "SIMULATED_WRITE", True, "warning",
            f"No host writeback is registered for {action}; approval is logged only.",
            "host.target",
        ))
    else:
        checks.append(_check(
            "WRITE_TARGET", True, "blocker",
            f"Approved write targets {target}.", "host.target",
        ))
        result = adapter.preflight(action, payload) or {}
        checks.extend(result.get("checks") or [])
        context.update(result.get("context") or {})

    curfew = _curfew_check(action, payload)
    if curfew is not None:
        checks.append(curfew)

    prior = outbox.get_by_key(action_id) if action_id else None
    if prior:
        context["outbox"] = _outbox_summary(prior)
        status = str(prior.get("status") or "")
        if status == "FAILED":
            checks.append(_check(
                "PRIOR_OUTBOX_FAILED", False, "blocker",
                (f"Outbox #{prior.get('id')} previously failed after "
                 f"{prior.get('attempts')} attempt(s): {prior.get('last_error')}"),
                f"action_outbox#{prior.get('id')}",
            ))
        elif status == "RUNNING":
            checks.append(_check(
                "OUTBOX_IN_PROGRESS", False, "blocker",
                f"Outbox #{prior.get('id')} is currently running.",
                f"action_outbox#{prior.get('id')}",
            ))
        elif status == "SUCCEEDED":
            checks.append(_check(
                "ALREADY_WRITTEN", True, "warning",
                f"Outbox #{prior.get('id')} already succeeded; execution is replay-safe.",
                f"action_outbox#{prior.get('id')}",
            ))

    blockers = [c for c in checks
                if c["severity"] == "blocker" and not c["ok"]]
    warnings = [c for c in checks if c["severity"] == "warning"]
    return {
        "ready": not blockers,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "context": context,
        "outbox": context.get("outbox"),
        "write_target": target,
    }
