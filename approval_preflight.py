"""Read-only approval readiness checks.

The approval inbox must explain an action *before* a human commits it.  This
module composes the host's preflight checks with the durable outbox state so
``execute_approval`` can refuse a write that is already known to be
impossible.  It never mutates the host, the approval, or the outbox.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import attendance_comms
import attendance_policy
import clinic_service
import curfew_guard
import grading_engine
import mail_transport
import messaging
from alan import teams as teams_service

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
    """Report that a routine parent message will be queued past the curfew.

    Only payloads that declare a ``priority`` are gated, so legacy approval
    rows keep their existing behaviour. The agent's ``notification.draft``
    declares ``ROUTINE``; ``URGENT_COMPLIANCE`` bypasses the window as the
    guard documents. Since G1 this check is **advisory**: execution moves the
    approved row to ``PENDING_RELEASE`` for 07:00 GST instead of refusing it,
    so it is a warning with ``would_defer``/``release_at`` rather than a
    blocker. The check itself remains read-only: it never schedules or sends.
    """
    if action not in {"SEND_PARENT_NOTIFICATION", "SEND_FAMILY_DIGEST",
                      "SEND_CAMPAIGN"}:
        return None
    priority = str(payload.get("priority") or "").strip().upper()
    if not priority:
        return None
    window = curfew_guard.evaluate_curfew_window(priority=priority)
    if window.get("allowed_now"):
        return None
    release = str(window.get("release_at_gst") or "")
    release_time = release[11:16] if len(release) >= 16 else "07:00"
    check = _check(
        "CURFEW_WOULD_DEFER", True, "warning",
        f"Routine parent message will be approved and queued, then released "
        f"at {release_time} GST ({window.get('reason') or 'UAE school curfew'}). "
        "Nothing is sent now.",
        "curfew_guard",
    )
    check["would_defer"] = True
    check["release_at"] = window.get("release_at_utc")
    check["release_at_gst"] = window.get("release_at_gst")
    return check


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
    elif action == "SEND_FAMILY_DIGEST":
        body_text = str(payload.get("body") or "").strip()
        recipient = str(payload.get("to") or "").strip()
        notification_ids = payload.get("notification_ids") or []
        checks.append(_check(
            "FAMILY_DIGEST_BODY", bool(body_text), "blocker",
            "Digest body is rendered." if body_text
            else "Digest body is empty; nothing to send.",
            "family_inbox",
        ))
        checks.append(_check(
            "FAMILY_DIGEST_RECIPIENT", bool(recipient), "blocker",
            f"Digest recipient present ({payload.get('channel') or 'email'})."
            if recipient else "No parent contact on file for this family.",
            "family_inbox",
        ))
        checks.append(_check(
            "FAMILY_DIGEST_EVENTS", bool(notification_ids), "blocker",
            f"{len(notification_ids)} source notification(s) will be marked "
            "dispatched after the send." if notification_ids
            else "Digest has no source notification ids.",
            "family_inbox",
        ))
        channel = messaging.channel_status(payload.get("channel"))
        checks.append(_check(
            "CHANNEL_CONFIGURED", channel["configured"], "blocker",
            channel["detail"], "messaging",
        ))
        context["family_digest"] = {
            "family_id": payload.get("family_id"),
            "channel": payload.get("channel"),
            "language": payload.get("language"),
            "priority": payload.get("priority"),
            "event_count": payload.get("event_count"),
            "notification_ids": list(notification_ids),
            "source_apps": payload.get("source_apps") or [],
            "redaction_count": payload.get("redaction_count"),
        }
    elif action == "SEND_CAMPAIGN":
        recipients = payload.get("recipients") or []
        checks.append(_check(
            "CAMPAIGN_RECIPIENTS", bool(recipients), "blocker",
            (f"{len(recipients)} recipient(s) will be addressed one-to-one."
             if recipients else "The campaign has no recipients."),
            "campaigns",
        ))
        checks.append(_check(
            "CAMPAIGN_SUBJECT",
            bool(str(payload.get("subject") or "").strip()), "blocker",
            "Campaign subject is present."
            if str(payload.get("subject") or "").strip()
            else "Campaign subject is empty.",
            "campaigns",
        ))
        checks.append(_check(
            "CAMPAIGN_BODY",
            bool(str(payload.get("body") or "").strip()), "blocker",
            "Campaign body is present."
            if str(payload.get("body") or "").strip()
            else "Campaign body is empty.",
            "campaigns",
        ))
        checks.append(_check(
            "CAMPAIGN_ONE_TO_ONE", True, "warning",
            "Email campaign: every recipient is addressed separately; no BCC.",
            "campaigns",
        ))
        context["campaign"] = {
            "audience": payload.get("audience"),
            "recipient_count": payload.get("recipient_count"),
            "language_counts": payload.get("language_counts") or {},
            "skip_count": payload.get("skip_count"),
            "campaign_key": payload.get("campaign_key"),
            "artifact_ids": payload.get("artifact_ids") or [],
        }
    elif (action == "SEND_PARENT_NOTIFICATION"
          and str(payload.get("outreach_kind") or "")
          == attendance_comms.OUTREACH_KIND):
        recipient = str(payload.get("to") or "").strip()
        body_text = str(payload.get("body") or "").strip()
        absence_dates = list(payload.get("absence_dates") or [])
        stored_stage = str(payload.get("escalation_stage") or "")
        family_students = list(payload.get("students") or [])
        is_family = bool(payload.get("consolidated") and family_students)
        checks.append(_check(
            "ATTENDANCE_RECIPIENT", bool(recipient), "blocker",
            (f"Recipient present for {payload.get('channel') or 'email'}."
             if recipient else "No parent contact on file for this student."),
            "attendance_comms",
        ))
        checks.append(_check(
            "ATTENDANCE_BODY", bool(body_text), "blocker",
            "Notice body is rendered." if body_text
            else "Notice body is empty; nothing to send.",
            "attendance_comms",
        ))
        evidence_count = len(family_students) if is_family else len(absence_dates)
        evidence_ok = bool(evidence_count) and bool(stored_stage)
        checks.append(_check(
            "ATTENDANCE_EVIDENCE", evidence_ok, "blocker",
            (f"{evidence_count} student(s)/date(s) back the "
             f"{stored_stage} notice." if evidence_ok
             else "Notice has no absence evidence or escalation stage."),
            "attendance_comms",
        ))
        current_stage = None
        if stored_stage == attendance_comms.STAGE_LATE_PATTERN:
            try:
                threshold = max(1, int(attendance_comms.DEFAULT_LATE_THRESHOLD))
                late_count = int(payload.get("late_count") or 0)
                still_current = late_count >= threshold
                checks.append(_check(
                    "ATTENDANCE_LATE_PATTERN", still_current, "blocker",
                    (f"{late_count} late arrival(s) still meet the "
                     f"{threshold}-arrival threshold."
                     if still_current else
                     f"Only {late_count} late arrival(s) remain; the stored "
                     f"lateness notice is stale. Rescan before sending."),
                    "attendance_comms",
                ))
                context["attendance_notice"] = {
                    "student_id": payload.get("student_id"),
                    "stage": stored_stage,
                    "current_stage": stored_stage,
                    "issue_type": "LATENESS",
                    "late_count": late_count,
                    "late_threshold": threshold,
                    "window": payload.get("attendance_window"),
                    "channel": payload.get("channel"),
                    "language": payload.get("language"),
                    "outreach_key": payload.get("outreach_key"),
                    "batch_id": payload.get("batch_id"),
                    "sen_exempt": bool(payload.get("sen_exempt")),
                }
            except Exception as exc:
                checks.append(_check(
                    "ATTENDANCE_EVIDENCE_CHANGED", False, "blocker",
                    f"Lateness evidence could not be re-checked: "
                    f"{type(exc).__name__}: {exc}",
                    "attendance_comms",
                ))
        else:
            try:
                holidays = payload.get("public_holidays")
                holiday_set = (
                    attendance_comms.load_public_holidays(holidays)
                    if holidays else attendance_comms.load_public_holidays(
                        school_id=str(payload.get("school_id")
                                      or record.get("school_id")
                                      or "default"))
                )
                if is_family:
                    evidence_rows: list[dict[str, Any]] = []
                    mismatches: list[str] = []
                    for student in family_students:
                        dates = [
                            date.fromisoformat(str(d)[:10])
                            for d in (student.get("absence_dates") or [])
                        ]
                        effective = attendance_policy.compute_effective_absence_days(
                            dates, public_holidays=holiday_set)
                        current_stage = attendance_policy.resolve_escalation_stage(
                            effective["effective_days"],
                            is_sen_exempt=bool(payload.get("sen_exempt")),
                        )["stage"]
                        evidence_rows.append({
                            "student_id": student.get("student_id"),
                            "student_name": student.get("student_name"),
                            "effective_days": effective["effective_days"],
                            "raw_days": effective["raw_days"],
                            "current_stage": current_stage,
                            "absence_dates": student.get("absence_dates") or [],
                        })
                        if (attendance_comms.stage_index(current_stage)
                                != attendance_comms.stage_index(stored_stage)):
                            mismatches.append(
                                f"{student.get('student_name') or student.get('student_id')}"
                                f" now resolves to {current_stage}")
                    still_current = not mismatches
                    checks.append(_check(
                        "ATTENDANCE_STAGE_CURRENT", still_current, "blocker",
                        (f"All {len(family_students)} sibling(s) still match "
                         f"the stored {stored_stage} stage."
                         if still_current else
                         "; ".join(mismatches)
                         + ". Rescan before sending the family notice."),
                        "attendance_comms",
                    ))
                    context["attendance_notice"] = {
                        "student_id": payload.get("student_id"),
                        "student_ids": payload.get("student_ids") or [],
                        "stage": stored_stage,
                        "current_stage": (
                            stored_stage if still_current else None),
                        "issue_type": "ABSENCE",
                        "consolidated": True,
                        "students": evidence_rows,
                        "window": payload.get("attendance_window"),
                        "channel": payload.get("channel"),
                        "language": payload.get("language"),
                        "outreach_keys": payload.get("outreach_keys") or [],
                        "batch_id": payload.get("batch_id"),
                        "sen_exempt": bool(payload.get("sen_exempt")),
                    }
                else:
                    parsed = [date.fromisoformat(str(d)[:10]) for d in absence_dates]
                    effective = attendance_policy.compute_effective_absence_days(
                        parsed, public_holidays=holiday_set)
                    current_stage = attendance_policy.resolve_escalation_stage(
                        effective["effective_days"],
                        is_sen_exempt=bool(payload.get("sen_exempt")),
                    )["stage"]
                    still_current = (
                        attendance_comms.stage_index(current_stage)
                        == attendance_comms.stage_index(stored_stage)
                    )
                    checks.append(_check(
                        "ATTENDANCE_STAGE_CURRENT", still_current, "blocker",
                        (f"Stored {stored_stage} still matches the current evidence "
                         f"({current_stage}, {effective['effective_days']:.1f} days)."
                         if still_current else
                         f"Attendance evidence now resolves to {current_stage}; the "
                         f"stored {stored_stage} notice is stale. Rescan before sending."),
                        "attendance_comms",
                    ))
                    context["attendance_notice"] = {
                        "student_id": payload.get("student_id"),
                        "stage": stored_stage,
                        "current_stage": current_stage,
                        "issue_type": payload.get("issue_type") or "ABSENCE",
                        "effective_days": effective["effective_days"],
                        "raw_days": effective["raw_days"],
                        "double_counted_dates": effective["double_counted_dates"],
                        "window": payload.get("attendance_window"),
                        "channel": payload.get("channel"),
                        "language": payload.get("language"),
                        "outreach_key": payload.get("outreach_key"),
                        "batch_id": payload.get("batch_id"),
                        "sen_exempt": bool(payload.get("sen_exempt")),
                    }
            except Exception as exc:
                checks.append(_check(
                    "ATTENDANCE_EVIDENCE_CHANGED", False, "blocker",
                    f"Attendance evidence could not be re-checked: "
                    f"{type(exc).__name__}: {exc}",
                    "attendance_comms",
                ))
        channel = messaging.channel_status(payload.get("channel"))
        checks.append(_check(
            "CHANNEL_CONFIGURED", channel["configured"], "blocker",
            channel["detail"], "messaging",
        ))
        keys_to_check = list(payload.get("outreach_keys") or [])
        if not keys_to_check and payload.get("outreach_key"):
            keys_to_check = [payload.get("outreach_key")]
        already_sent = []
        for key in keys_to_check:
            existing = attendance_comms.lookup_outreach(
                str(payload.get("school_id") or record.get("school_id")
                    or "default"),
                str(key),
            )
            if existing and str(existing.get("status") or "").upper() == "SENT":
                already_sent.append(existing.get("outreach_id"))
        if already_sent:
            checks.append(_check(
                "ATTENDANCE_NOT_ALREADY_SENT", False, "blocker",
                (f"Ledger row(s) {already_sent} are already SENT for this "
                 "outreach; no second send is allowed."),
                "attendance_comms",
            ))
        if payload.get("sen_exempt"):
            checks.append(_check(
                "ATTENDANCE_SEN_TONE", True, "warning",
                "Student of Determination: this routes to support review, not "
                "a punitive escalation.",
                "attendance_comms",
            ))
        if target is not None:
            result = adapter.preflight(action, payload) or {}
            checks.extend(result.get("checks") or [])
            context.update(result.get("context") or {})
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
    elif action == teams_service.TEAMS_ACTION:
        # Teams is a channel, not a host write. Delivery is one approved message
        # through the replay-safe outbox; there is no live join and no recording.
        school = str(payload.get("school_id") or record.get("school_id")
                     or "default")
        checks.append(_check(
            "TEAMS_DELIVERY", True, "warning",
            "Approved Teams message: one human click, then the replay-safe outbox.",
            "alan.teams",
        ))
        checks.append(_check(
            "TEAMS_CHANNEL", bool(str(payload.get("channel_id") or "").strip()),
            "blocker",
            "A Teams channel is named." if payload.get("channel_id")
            else "No Teams channel is named.",
            "alan.teams",
        ))
        checks.append(_check(
            "TEAMS_BODY", bool(str(payload.get("body") or "").strip()),
            "blocker",
            "The message body is rendered." if payload.get("body")
            else "The message body is empty; nothing to send.",
            "alan.teams",
        ))
        account = teams_service.account(school, payload.get("person_id"))
        active = bool(account and account.get("status") == "ACTIVE")
        checks.append(_check(
            "TEAMS_CONNECTOR_ACCOUNT", active, "blocker",
            "The staging person's Teams account is active."
            if active else
            "The staging person's Teams account is missing or revoked; "
            "reconnect before sending.",
            "alan.teams",
        ))
        checks.append(_check(
            "TEAMS_NO_LIVE_JOIN", True, "warning",
            "No live meeting join, no recording and no transcript in this build.",
            "alan.teams",
        ))
        context["teams"] = {
            "channel_id": payload.get("channel_id"),
            "channel_name": payload.get("channel_name"),
            "content_type": payload.get("content_type") or "text",
            "account_ref": (account or {}).get("account_ref"),
            "redaction_count": payload.get("redaction_count"),
        }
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

    # Email is delivered by exactly one provider platform-wide. An approval
    # must not be offered when that provider cannot send.
    if action in {"SEND_PARENT_NOTIFICATION", "SEND_FAMILY_DIGEST",
                  "SEND_CAMPAIGN"}:
        channel = str(payload.get("channel") or "email").strip().lower()
        if channel not in {"whatsapp", "sms", "phone"}:
            transport = mail_transport.status()
            checks.append(_check(
                "EMAIL_TRANSPORT_CONFIGURED", transport["configured"],
                "blocker",
                str(transport.get("detail")
                    or f"Email provider: {transport['provider']}"),
                "mail_transport",
            ))
            context["email_transport"] = {
                "provider": transport["provider"],
                "configured": transport["configured"],
            }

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
        # G1: advisory only. ``execute`` queues the row rather than sending now;
        # the release worker re-runs this same readiness check at 07:00 GST.
        "would_defer": bool(curfew and curfew.get("would_defer")),
        "release_at": (curfew or {}).get("release_at"),
        "release_at_gst": (curfew or {}).get("release_at_gst"),
    }
