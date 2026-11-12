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

_CLINIC_LOCAL_ACTIONS = {
    "CLINIC_ADMINISTER_MEDICATION",
    "APPLY_CLINIC_ATTENDANCE_EFFECT",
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
    if action in _CLINIC_LOCAL_ACTIONS:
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
