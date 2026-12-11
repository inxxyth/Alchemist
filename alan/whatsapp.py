"""ALAN-1 Day 15 — WhatsApp Business in Alan.

Four capabilities, none of which is a new transport:

``inbound``
    The existing verified webhook (``POST /api/v1/comms/whatsapp/webhook``)
    normalises a parent message through :class:`alan.connectors.WhatsAppConnector`
    (HMAC over the exact bytes, PII scrub, no unsigned path).  This module only
    **persists** that normalised event into ``connector_events`` and dedupes on
    ``(school_id, connector, external_id)``.  A Meta redelivery returns the same
    row and creates no second summary and no second attendance side effect.

``preview``
    Read-only.  It renders the *existing* attendance template ladder via
    ``attendance_comms.stage_attendance_outreach(dry_run=True)`` and reports the
    template name/language/variables, the masked recipient, the consent state and
    the curfew state.  It writes zero ``approval_actions`` and zero
    ``action_outbox`` rows.

``stage``
    Reuses the same ladder — there is no second template contract and no new
    Meta template name.  Consent is checked *first*: a missing record is a typed
    ``CONSENT_MISSING`` refusal, never a quiet fallback.  The template is then
    resolved from the tenant-scoped registry
    (:mod:`alan.whatsapp_templates`); a stage/language with no APPROVED Meta
    template is a typed ``TEMPLATE_NOT_APPROVED`` refusal, never free text.
    Staging creates exactly one ``PENDING_HUMAN_APPROVAL``
    ``SEND_PARENT_NOTIFICATION`` with ``channel=whatsapp`` and the approved
    ``provider_template``, and zero outbox rows.

``receipts``
    A read-only aggregate over ``attendance_outreach``.  The ledger itself is
    monotonic (``SENT`` → ``DELIVERED`` → ``READ``, with ``FAILED`` visible and
    never erasing a later success) and is written by the existing status webhook
    through ``attendance_comms.record_delivery_receipt``.  The cross-school
    refusal stays in the webhook, unchanged.

Alan never sends.  The only execution path is
``POST /api/v1/approvals/{id}/execute`` → the replay-safe outbox →
``messaging.deliver_whatsapp``.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import attendance_comms
import audit_log
import messaging
import pii_guard
import psycopg2

from . import connectors
from .chat_service import _execute, _one, _rows

WHATSAPP_CONNECTOR = "whatsapp"

#: Consent lives in the existing ``consent_tokens`` table (no new DDL).  The
#: namespace mirrors the clinic's ``clinic_medication:<code>`` convention: a
#: bare slug grants the whole school, ``slug:<student_id>`` grants one student.
#: Absence of a record is a refusal, so nothing is ever invented here.
CONSENT_POLICY_SLUG = "whatsapp_messaging"

#: The env names are *names*; no secret is read, logged or returned.
WEBHOOK_SECRET_ENV = "MSOE_WHATSAPP_WEBHOOK_SECRET"
APP_SECRET_ENV = "MSOE_WHATSAPP_APP_SECRET"

#: A preview body is a preview, not the message.
PREVIEW_BODY_CHARS = 280

MAX_INBOUND_PREVIEWS = 10

#: Statuses that ``attendance_outreach`` can hold.  The four receipt states are
#: what the card reports; ``STAGED``/``REJECTED`` are ledger states, not
#: receipts, and are reported separately so the counts still add up.
RECEIPT_STATUSES: tuple[str, ...] = ("SENT", "DELIVERED", "READ", "FAILED")


class WhatsAppError(ValueError):
    """A typed refusal.  ``code`` is what the API and the tests assert on."""

    def __init__(self, code: str, message: str, **detail: Any):
        self.code = code
        self.message = message
        self.detail = detail
        super().__init__(f"{code}: {message}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _store_ready(table: str) -> bool:
    try:
        row = _one("SELECT to_regclass(%s) AS reg", (f"public.{table}",))
    except psycopg2.Error:
        return False
    return bool(row and row.get("reg"))


def _audit(action: str, outcome: str, school_id: str, actor: str,
           detail: Mapping[str, Any], *,
           event: str = audit_log.EVENT_SYNC) -> None:
    audit_log.record(event, action=action, outcome=outcome, actor=actor,
                     school_id=school_id, detail=dict(detail))


def mask_recipient(phone: Any) -> str:
    """Mask a recipient so a card never carries a phone number.

    Only the last three digits survive; the country code and the rest of the
    number are dropped rather than partially shown.
    """
    digits = re.sub(r"[^0-9]", "", str(phone or ""))
    if len(digits) < 3:
        return ""
    return "\u2022\u2022\u2022\u2022" + digits[-3:]


def _body_preview(text: Any) -> str:
    body = str(text or "").strip()
    if len(body) <= PREVIEW_BODY_CHARS:
        return body
    return body[: PREVIEW_BODY_CHARS - 1] + "\u2026"


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------

def consent_state(school_id: str, student_id: Optional[int]) -> dict[str, Any]:
    """Is there an active WhatsApp consent record for this student?

    A record counts only when it is signed (``consent_given``), consumed, not
    expired and carries the messaging slug.  The signer IP and user agent are
    never returned: consent state is not a contact record.
    """
    base = {
        "policy_slug": CONSENT_POLICY_SLUG,
        "student_id": int(student_id) if student_id is not None else None,
        "granted": False,
        "status": "MISSING",
        "as_of": _now(),
    }
    if not _store_ready("consent_tokens"):
        base["detail"] = (
            "No consent store is initialised; WhatsApp consent is unproven."
        )
        return base
    slugs = [CONSENT_POLICY_SLUG]
    if student_id is not None:
        slugs.append(f"{CONSENT_POLICY_SLUG}:{int(student_id)}")
    rows = _rows(
        """
        SELECT policy_slug, consumed_at, expires_at, consent_given
        FROM consent_tokens
        WHERE school_id = %s
          AND policy_slug = ANY(%s)
          AND consent_given = TRUE
          AND consumed_at IS NOT NULL
          AND expires_at > NOW()
        ORDER BY consumed_at DESC
        LIMIT 5
        """,
        (school_id, slugs),
    )
    if not rows:
        base["detail"] = (
            "No signed, unexpired WhatsApp consent for this student. "
            "Nothing is sent without one."
        )
        return base
    row = rows[0]
    return {
        "policy_slug": str(row.get("policy_slug") or CONSENT_POLICY_SLUG),
        "student_id": int(student_id) if student_id is not None else None,
        "granted": True,
        "status": "GRANTED",
        "expires_at": _iso(row.get("expires_at")),
        "signed_at": _iso(row.get("consumed_at")),
        "as_of": _now(),
    }


def consent_granted(school_id: str, student_id: Optional[int],
                    policy_slug: Optional[str] = None) -> bool:
    """Convenience predicate used by the approval-time hard gate."""
    state = consent_state(school_id, student_id)
    if not state.get("granted"):
        return False
    if policy_slug and str(state.get("policy_slug")) != str(policy_slug):
        # A different slug is a different consent; do not treat it as a match.
        return state.get("policy_slug") == policy_slug
    return True


# ---------------------------------------------------------------------------
# Inbound
# ---------------------------------------------------------------------------

def _normalise_inbound(school_id: str, body: bytes, signature: str,
                       app_secret: Optional[str]) -> connectors.ConnectorEvent:
    secret = (app_secret
              or os.environ.get(WEBHOOK_SECRET_ENV)
              or os.environ.get(APP_SECRET_ENV))
    if not secret:
        raise WhatsAppError(
            "WEBHOOK_NOT_CONFIGURED",
            f"{WEBHOOK_SECRET_ENV} is not configured; unsigned webhooks are "
            "refused.",
        )
    try:
        return connectors.WhatsAppConnector().handle_webhook(
            school_id,
            {"body": body, "signature": signature},
            app_secret=secret,
        )
    except connectors.ConnectorNotConfigured as exc:
        raise WhatsAppError("WEBHOOK_NOT_CONFIGURED", str(exc)) from exc
    except connectors.ConnectorError as exc:
        raise WhatsAppError("INBOUND_REFUSED", str(exc)) from exc


def record_inbound(school_id: str, *, body: bytes, signature: str,
                   intent: Optional[str] = None,
                   app_secret: Optional[str] = None,
                   received_at: Optional[str] = None,
                   actor: str = "whatsapp_webhook") -> dict[str, Any]:
    """Persist one verified inbound message exactly once.

    Normalisation (signature verification + PII scrub) is the connector's job.
    The insert is ``ON CONFLICT (school_id, connector, external_id) DO NOTHING``
    against the Day 1 unique index, so a redelivery returns the stored row and
    creates no duplicate summary.
    """
    sid = str(school_id or "")[:64]
    if not sid:
        raise WhatsAppError("TENANT_REQUIRED",
                            "a school is required to record an inbound message")
    event = _normalise_inbound(sid, body, signature, app_secret)
    event_type = str(intent or event.event_type or "message")[:48]
    payload = dict(event.payload or {})
    payload["intent"] = event_type
    payload["pii_scrubbed"] = True

    if not _store_ready("connector_events"):
        raise WhatsAppError(
            "INBOUND_STORE_MISSING",
            "connector_events is not initialised; the inbound message was "
            "normalised but not persisted.",
        )

    row = _execute(
        """
        INSERT INTO connector_events
            (school_id, connector, external_id, event_type, direction,
             summary, payload, pii_scrubbed, received_at)
        VALUES (%s, %s, %s, %s, 'inbound', %s, %s::jsonb, TRUE,
                COALESCE(%s::timestamptz, NOW()))
        ON CONFLICT (school_id, connector, external_id) DO NOTHING
        RETURNING event_id, school_id, connector, external_id, event_type,
                  direction, summary, payload, pii_scrubbed, received_at
        """,
        (sid, WHATSAPP_CONNECTOR, event.external_id[:128], event_type,
         event.summary, json.dumps(payload, default=str), received_at),
    )
    deduplicated = row is None
    if deduplicated:
        row = _one(
            """
            SELECT event_id, school_id, connector, external_id, event_type,
                   direction, summary, payload, pii_scrubbed, received_at
            FROM connector_events
            WHERE school_id = %s AND connector = %s AND external_id = %s
            """,
            (sid, WHATSAPP_CONNECTOR, event.external_id[:128]),
        )
    if row is None:  # pragma: no cover - the insert or the read must win
        raise WhatsAppError("INBOUND_WRITE_FAILED",
                            "the inbound message could not be recorded")

    _audit("comms.whatsapp.inbound",
           "DUPLICATE" if deduplicated else "RECORDED", sid, actor, {
               "event_id": row.get("event_id"),
               "external_id": row.get("external_id"),
               "intent": event_type,
               "deduplicated": deduplicated,
           })
    return {
        "status": "DUPLICATE" if deduplicated else "RECORDED",
        "school_id": sid,
        "deduplicated": deduplicated,
        "event": {
            "event_id": row.get("event_id"),
            "connector": WHATSAPP_CONNECTOR,
            "external_id": row.get("external_id"),
            "event_type": row.get("event_type"),
            "direction": row.get("direction"),
            "summary": row.get("summary"),
            "pii_scrubbed": bool(row.get("pii_scrubbed")),
            "received_at": _iso(row.get("received_at")),
        },
        "alan_can_write": False,
    }


def inbound_summary(school_id: str,
                    limit: int = 5) -> dict[str, Any]:
    """Aggregate inbound messages by intent, with scrubbed previews only."""
    sid = str(school_id or "")[:64]
    capped = max(1, min(int(limit or 5), MAX_INBOUND_PREVIEWS))
    base: dict[str, Any] = {
        "status": "OK",
        "school_id": sid,
        "as_of": _now(),
        "total": 0,
        "by_intent": [],
        "by_status": [],
        "latest": [],
        "source": "connector_events",
        "alan_can_write": False,
    }
    if not _store_ready("connector_events"):
        return {**base, "status": "UNAVAILABLE",
                "detail": "connector_events is not initialised."}

    total_row = _one(
        "SELECT COUNT(*) AS count FROM connector_events "
        "WHERE school_id = %s AND connector = %s AND direction = 'inbound'",
        (sid, WHATSAPP_CONNECTOR),
    )
    by_intent = _rows(
        """
        SELECT event_type AS intent, COUNT(*) AS count
        FROM connector_events
        WHERE school_id = %s AND connector = %s AND direction = 'inbound'
        GROUP BY event_type
        ORDER BY count DESC, intent ASC
        """,
        (sid, WHATSAPP_CONNECTOR),
    )
    # Scrub integrity is a status in its own right: a row that is not marked
    # scrubbed must be visible, not silently averaged into the total.
    by_status = _rows(
        """
        SELECT CASE WHEN pii_scrubbed THEN 'SCRUBBED' ELSE 'NEEDS_REVIEW' END
                   AS status,
               COUNT(*) AS count
        FROM connector_events
        WHERE school_id = %s AND connector = %s AND direction = 'inbound'
        GROUP BY 1
        ORDER BY 1
        """,
        (sid, WHATSAPP_CONNECTOR),
    )
    latest = _rows(
        """
        SELECT external_id, event_type, summary, received_at, pii_scrubbed
        FROM connector_events
        WHERE school_id = %s AND connector = %s AND direction = 'inbound'
        ORDER BY received_at DESC, event_id DESC
        LIMIT %s
        """,
        (sid, WHATSAPP_CONNECTOR, capped),
    )
    return {
        **base,
        "total": int((total_row or {}).get("count") or 0),
        "by_intent": [
            {"intent": str(row["intent"]), "count": int(row["count"])}
            for row in by_intent
        ],
        "by_status": [
            {"status": str(row["status"]), "count": int(row["count"])}
            for row in by_status
        ],
        # ``summary`` was scrubbed before it was stored; it never held a phone,
        # EID, address or student name.
        "latest": [
            {
                "external_id": str(row["external_id"]),
                "intent": str(row.get("event_type") or ""),
                "summary": str(row.get("summary") or ""),
                "received_at": _iso(row.get("received_at")),
                "pii_scrubbed": bool(row.get("pii_scrubbed")),
            }
            for row in latest
        ],
    }


# ---------------------------------------------------------------------------
# Template draft (read-only)
# ---------------------------------------------------------------------------

def _issue_item(result: Mapping[str, Any],
                student_id: int) -> Optional[dict[str, Any]]:
    for item in result.get("items") or []:
        if int(item.get("student_id") or -1) == int(student_id):
            return dict(item)
    return None


def preview(school_id: str, *, student_id: int,
            approval_store: Any = None,
            min_stage: str = attendance_comms.DEFAULT_MIN_STAGE,
            language: Optional[str] = None,
            since: Any = None, until: Any = None,
            priority: str = attendance_comms.DEFAULT_PRIORITY,
            include_lateness: bool = True,
            late_threshold: Optional[int] = None,
            now_utc: Optional[datetime] = None) -> dict[str, Any]:
    """Render the WhatsApp template draft for one student.  Writes nothing.

    ``dry_run=True`` returns the rendered notices without creating approval or
    ledger rows, so this is safe to call from a read endpoint.  The template
    name, language and positional variables come from the existing attendance
    ladder — no new Meta template is invented here.
    """
    sid = str(school_id or "")[:64]
    result = attendance_comms.stage_attendance_outreach(
        sid,
        approval_store=approval_store,
        actor="alan_whatsapp_preview",
        student_ids=[int(student_id)],
        min_stage=min_stage,
        channel="whatsapp",
        language=language,
        priority=priority,
        include_lateness=include_lateness,
        late_threshold=late_threshold,
        dry_run=True,
        now_utc=now_utc,
    )
    item = _issue_item(result, int(student_id))
    consent = consent_state(sid, int(student_id))
    transport = messaging.channel_status("whatsapp")

    if item is None:
        candidates = ", ".join(
            sorted({str(i.get("reason_code") or i.get("outreach_status") or "?")
                    for i in (result.get("items") or [])})
        ) or "no attendance evidence"
        return {
            "status": "NO_EVIDENCE",
            "school_id": sid,
            "as_of": _now(),
            "student_id": int(student_id),
            "detail": (
                "No WhatsApp notice can be drafted for this student in the "
                f"selected window ({candidates})."
            ),
            "consent": consent,
            "transport": transport,
            "writes": {"approvals": 0, "outbox": 0},
            "alan_can_write": False,
        }

    notice = item.get("notice") or {}
    template = notice.get("provider_template") or {}
    template_refusal = (notice.get("template_refusal")
                        or item.get("template_refusal"))
    curfew = {
        "allowed_now": bool(notice.get("allowed_now")),
        "release_at_utc": notice.get("release_at_utc"),
        "reason": notice.get("curfew_reason"),
        "priority": notice.get("priority"),
    }
    pending_reason = item.get("reason_code") or item.get("outreach_status")
    # The draft is only sendable when the transport exists, the consent record
    # is active, an approved template is registered and the curfew window is
    # open.  Each blocker is named.
    blockers: list[str] = []
    if not consent.get("granted"):
        blockers.append("CONSENT_MISSING")
    if not transport.get("configured"):
        blockers.append("TRANSPORT_NOT_CONFIGURED")
    if template_refusal:
        blockers.append(str(template_refusal.get("code")
                            or "WHATSAPP_TEMPLATE_NOT_APPROVED"))
    if not curfew["allowed_now"]:
        blockers.append("CURFEW_ACTIVE")
    if item.get("outreach_status") in {"RECIPIENT_MISSING",
                                       "SUPPRESSED_WELFARE",
                                       "REFUSED_UPSTREAM"}:
        blockers.append(str(pending_reason))
    if pending_reason in {"COOLDOWN", "STAGE_REGRESSION"}:
        blockers.append(str(pending_reason))

    return {
        "status": "PREVIEW",
        "school_id": sid,
        "as_of": _now(),
        "student_id": int(student_id),
        "stage": item.get("stage"),
        "language": item.get("language"),
        "direction": notice.get("direction"),
        "template": {
            "name": template.get("name"),
            "language": template.get("language"),
            "variables": list(template.get("variables") or []),
            "variable_names": list(template.get("variable_names") or []),
            "status": template.get("status"),
            "approved": str(template.get("status") or "") == "APPROVED",
            "registry_code": (template_refusal or {}).get("registry_code"),
            "detail": (template_refusal or {}).get("detail"),
        },
        "recipient": {
            "present": bool(item.get("to")),
            "masked": mask_recipient(item.get("to")),
        },
        "body_preview": _body_preview(item.get("body")),
        "consent": consent,
        "curfew": curfew,
        "transport": transport,
        "sendable": not blockers,
        "blockers": blockers,
        "writes": {"approvals": 0, "outbox": 0},
        "alan_can_write": False,
    }


# ---------------------------------------------------------------------------
# Staging (reuses the attendance ladder, one approval, zero outbox rows)
# ---------------------------------------------------------------------------

def stage(school_id: str, *, approval_store: Any, actor: str,
          student_ids: list[int],
          min_stage: str = attendance_comms.DEFAULT_MIN_STAGE,
          language: Optional[str] = None,
          since: Any = None, until: Any = None,
          priority: str = attendance_comms.DEFAULT_PRIORITY,
          include_lateness: bool = True,
          late_threshold: Optional[int] = None,
          now_utc: Optional[datetime] = None,
          consolidate_family: bool = False) -> dict[str, Any]:
    """Stage one WhatsApp notice per student through the existing ladder.

    Consent is checked before anything is written.  A missing record is a typed
    ``CONSENT_MISSING`` refusal and produces no approval and no outbox row.
    """
    sid = str(school_id or "")[:64]
    ids = [int(value) for value in (student_ids or [])]
    if not ids:
        raise WhatsAppError("NO_STUDENTS",
                            "at least one student id is required to stage")

    refused = []
    for student_id in ids:
        state = consent_state(sid, student_id)
        if not state.get("granted"):
            refused.append({"student_id": student_id,
                            "code": "CONSENT_MISSING"})
    if refused:
        _audit("comms.whatsapp.stage", "REFUSED", sid, actor, {
            "code": "CONSENT_MISSING",
            "student_ids": [row["student_id"] for row in refused],
            "policy_slug": CONSENT_POLICY_SLUG,
            "approvals_written": 0,
            "outbox_written": 0,
        }, event=audit_log.EVENT_APPROVAL)
        raise WhatsAppError(
            "CONSENT_MISSING",
            "No active WhatsApp consent record for "
            f"{len(refused)} student(s); nothing was staged.",
            student_ids=[row["student_id"] for row in refused],
            policy_slug=CONSENT_POLICY_SLUG,
        )

    # The existing ladder owns rendering, the ledger claim and the approval.
    # ``consent_policy_slug`` marks the payload so approval time re-checks the
    # same record; the attendance page does not pass it and keeps its behaviour.
    result = attendance_comms.stage_attendance_outreach(
        sid,
        approval_store=approval_store,
        actor=actor,
        student_ids=ids,
        min_stage=min_stage,
        channel="whatsapp",
        language=language,
        priority=priority,
        include_lateness=include_lateness,
        late_threshold=late_threshold,
        consolidate_family=consolidate_family,
        dry_run=False,
        now_utc=now_utc,
        consent_policy_slug=CONSENT_POLICY_SLUG,
    )
    staged = [
        item for item in (result.get("items") or [])
        if str(item.get("status")) == "STAGED"
    ]
    template_refusals = [
        item for item in (result.get("items") or [])
        if str(item.get("reason_code")) == "WHATSAPP_TEMPLATE_NOT_APPROVED"
        or str(item.get("reason_code")) == "WHATSAPP_TEMPLATE_VARIABLE_REFUSED"
    ]
    if template_refusals and not staged:
        refusal = template_refusals[0]
        detail = str(
            (refusal.get("template_refusal") or {}).get("detail")
            or refusal.get("detail")
            or "No APPROVED WhatsApp template is registered for this school, "
               "stage and language. Nothing was staged or sent."
        )
        _audit("comms.whatsapp.stage", "REFUSED", sid, actor, {
            "code": "TEMPLATE_NOT_APPROVED",
            "stage": refusal.get("stage"),
            "student_ids": [refusal.get("student_id")]
            if refusal.get("student_id") is not None else [],
            "approvals_written": 0,
            "outbox_written": 0,
        }, event=audit_log.EVENT_APPROVAL)
        raise WhatsAppError(
            "TEMPLATE_NOT_APPROVED",
            detail,
            stage=refusal.get("stage"),
            registry_code=(refusal.get("template_refusal") or {}).get(
                "registry_code"),
        )
    _audit("comms.whatsapp.stage",
           "STAGED" if staged else "NO_STAGE", sid, actor, {
               "batch_id": result.get("batch_id"),
               "staged": len(staged),
               "template_refused": len(template_refusals),
               "approval_ids": [item.get("approval_id") for item in staged],
               "approvals_written": len(staged),
               "outbox_written": 0,
               "policy_slug": CONSENT_POLICY_SLUG,
           }, event=audit_log.EVENT_APPROVAL)
    return {
        "status": "STAGED" if staged else "NO_STAGE",
        "school_id": sid,
        "batch_id": result.get("batch_id"),
        "channel": "whatsapp",
        "count": result.get("count"),
        "counts": result.get("counts"),
        "staged": [
            {
                "student_id": item.get("student_id"),
                "stage": item.get("stage"),
                "approval_id": item.get("approval_id"),
                "allowed_now": item.get("allowed_now"),
                "release_at_utc": item.get("release_at_utc"),
            }
            for item in staged
        ],
        "items": result.get("items") or [],
        "writes": {"approvals": len(staged), "outbox": 0},
        "alan_can_write": False,
    }


# ---------------------------------------------------------------------------
# Receipts (read-only aggregate)
# ---------------------------------------------------------------------------

def receipt_summary(school_id: str) -> dict[str, Any]:
    """Counts by ledger status, plus the as-of of the last receipt.

    The ledger is monotonic: ``record_delivery_receipt`` only moves a row
    forward, so a row counted as ``READ`` was ``SENT`` then ``DELIVERED``
    first.  A missing as-of is reported as ``None`` — the UI must not call a
    stale count fresh.
    """
    sid = str(school_id or "")[:64]
    base: dict[str, Any] = {
        "status": "OK",
        "school_id": sid,
        "as_of": _now(),
        "counts": {name: 0 for name in RECEIPT_STATUSES},
        "other": {},
        "total": 0,
        "last_receipt_as_of": None,
        "source": "attendance_outreach",
        "monotonic": ["SENT", "DELIVERED", "READ"],
        "alan_can_write": False,
    }
    if not _store_ready("attendance_outreach"):
        return {**base, "status": "UNAVAILABLE",
                "detail": "attendance_outreach is not initialised."}
    rows = _rows(
        "SELECT status, COUNT(*) AS count FROM attendance_outreach "
        "WHERE school_id = %s GROUP BY status",
        (sid,),
    )
    counts = {name: 0 for name in RECEIPT_STATUSES}
    other: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status") or "")
        value = int(row.get("count") or 0)
        if status in counts:
            counts[status] = value
        else:
            other[status] = value
    as_of_row = _one(
        """
        SELECT MAX(COALESCE(read_at, delivered_at, sent_at)) AS last_receipt_at
        FROM attendance_outreach
        WHERE school_id = %s
          AND (sent_at IS NOT NULL OR delivered_at IS NOT NULL
               OR read_at IS NOT NULL)
        """,
        (sid,),
    )
    return {
        **base,
        "counts": counts,
        "other": other,
        "total": sum(counts.values()) + sum(other.values()),
        "last_receipt_as_of": _iso((as_of_row or {}).get("last_receipt_at")),
    }


# ---------------------------------------------------------------------------
# The Overview card payload
# ---------------------------------------------------------------------------

def pending_draft(school_id: str) -> dict[str, Any]:
    """The newest pending WhatsApp approval, without a name or a number."""
    sid = str(school_id or "")[:64]
    base: dict[str, Any] = {
        "count": 0,
        "nothing_sent": True,
        "latest": None,
    }
    if not _store_ready("approval_actions"):
        return {**base, "detail": "approval_actions is not initialised."}
    row = _one(
        """
        SELECT action_id, created_at,
               payload->'provider_template'->>'name' AS template_name,
               payload->>'escalation_stage' AS stage,
               payload->>'language' AS language
        FROM approval_actions
        WHERE school_id = %s
          AND status = 'PENDING_HUMAN_APPROVAL'
          AND action = 'SEND_PARENT_NOTIFICATION'
          AND lower(COALESCE(payload->>'channel', '')) = 'whatsapp'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (sid,),
    )
    count_row = _one(
        """
        SELECT COUNT(*) AS count FROM approval_actions
        WHERE school_id = %s
          AND status = 'PENDING_HUMAN_APPROVAL'
          AND action = 'SEND_PARENT_NOTIFICATION'
          AND lower(COALESCE(payload->>'channel', '')) = 'whatsapp'
        """,
        (sid,),
    )
    pending = int((count_row or {}).get("count") or 0)
    return {
        "count": pending,
        "nothing_sent": True,
        "latest": None if row is None else {
            "approval_id": str(row.get("action_id")),
            "template": str(row.get("template_name") or ""),
            "stage": str(row.get("stage") or ""),
            "language": str(row.get("language") or ""),
            "created_at": _iso(row.get("created_at")),
        },
    }


def overview(school_id: str) -> dict[str, Any]:
    """The read-only WhatsApp Overview card: inbound, draft, receipts."""
    sid = str(school_id or "")[:64]
    return {
        "status": "OK",
        "school_id": sid,
        "as_of": _now(),
        "connector": WHATSAPP_CONNECTOR,
        "transport": messaging.channel_status("whatsapp"),
        "inbound": inbound_summary(sid, limit=5),
        "draft": pending_draft(sid),
        "receipts": receipt_summary(sid),
        "consent_policy_slug": CONSENT_POLICY_SLUG,
        "official_api_only": True,
        "alan_can_write": False,
    }


__all__ = [
    "CONSENT_POLICY_SLUG",
    "MAX_INBOUND_PREVIEWS",
    "RECEIPT_STATUSES",
    "WHATSAPP_CONNECTOR",
    "WhatsAppError",
    "consent_granted",
    "consent_state",
    "inbound_summary",
    "mask_recipient",
    "overview",
    "pending_draft",
    "preview",
    "receipt_summary",
    "record_inbound",
    "stage",
]
