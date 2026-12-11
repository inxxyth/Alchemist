"""ALAN-1 Day 12 — circular campaigns and cohort resolution.

A campaign has an **audience** and a **routing policy**, never a free-text
recipient list (PLAN §6.4):

* student-facing — ``students.student_email`` first, then ``parent_email``;
* family-facing — ``parent_email``, one recipient per ``family_id`` with
  siblings merged;
* class teachers — ``staff.email`` for the class's timetable teachers.

The dry-run preview states the recipients, the per-language counts, the merged
siblings, every skipped row with its reason, the curfew decision and the exact
plan version.  Staging renders a DOCX and a PDF circular through the artifact
service, registers both files, and creates **one** ``SEND_CAMPAIGN`` approval.
Nothing is sent until a named human approves it; execution creates **one
outbox row per recipient**, addressed one-to-one, idempotent per recipient.

The service never invents an address, merges two families, or sends to a
recipient the preview did not count.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import psycopg2
import psycopg2.extras

import audit_log
import curfew_guard
import pii_guard

from db_config import pg_connect
from tenant_context import school_scoped

from . import artifact_service, constants, evidence
from .templates import TemplateStore

PG_CONNECT_TIMEOUT = 5

CAMPAIGN_ACTION = "SEND_CAMPAIGN"
AUDIENCES: tuple[str, ...] = ("student", "family", "teachers")
SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "ar", "fr", "hi")
PRIORITIES: tuple[str, ...] = ("ROUTINE", "URGENT_COMPLIANCE")
CIRCULAR_KINDS: tuple[str, ...] = ("DOCX", "PDF")
MAX_RECIPIENTS = 2000
MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 8000
MAX_CITATION_CHARS = 500
MAX_CIRCULAR_LINES = 20

#: Additive: the routing table names ``students.student_email`` as the first
#: choice for a student-facing circular.  The column is nullable; an existing
#: school simply falls back to ``parent_email``.
_CAMPAIGN_DDL = """
ALTER TABLE students ADD COLUMN IF NOT EXISTS student_email VARCHAR(128);
"""

_schema_ready = False


class CampaignError(ValueError):
    """The campaign cannot be resolved or staged without inventing a recipient."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _connect():
    """Query connection (Phase C3): runtime role + tenant GUC from
    ``tenant_context`` (@school_scoped on school entry points, else ambient)."""
    return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)


def _connect_owner():
    """Owner connection for DDL only (Phase C3): schema bootstrap must not
    run as the DML-only runtime role."""
    return pg_connect(owner=True, connect_timeout=PG_CONNECT_TIMEOUT)


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    conn = _connect()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _segment(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))[:64] or "default"


def ensure_campaign_schema(force: bool = False) -> None:
    global _schema_ready
    if _schema_ready and not force:
        return
    conn = _connect_owner()
    try:
        with conn.cursor() as cur:
            cur.execute(_CAMPAIGN_DDL)
        conn.commit()
    finally:
        conn.close()
    _schema_ready = True


def mask_email(value: Any) -> str:
    """A preview-safe address: enough to recognise, never the full mailbox."""
    text = str(value or "").strip()
    if not text:
        return ""
    local, _, domain = text.partition("@")
    if not domain:
        return "***"
    return f"{local[:1]}***@{domain}"


def _language(value: Any, requested: str) -> str:
    if requested != "auto":
        return requested
    candidate = str(value or "en").strip().lower()
    return candidate if candidate in SUPPORTED_LANGUAGES else "en"


def _norm_request(request: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(request, dict):
        raise CampaignError("INVALID_CAMPAIGN", "the campaign must be a JSON object.")
    subject = str(request.get("subject") or "").strip()
    body = str(request.get("body") or "").strip()
    if not subject:
        raise CampaignError("INVALID_CAMPAIGN", "subject is required.")
    if not body:
        raise CampaignError("INVALID_CAMPAIGN", "body is required.")
    if len(subject) > MAX_SUBJECT_CHARS:
        raise CampaignError(
            "INVALID_CAMPAIGN",
            f"subject is over the {MAX_SUBJECT_CHARS}-character cap.")
    if len(body) > MAX_BODY_CHARS:
        raise CampaignError(
            "INVALID_CAMPAIGN",
            f"body is over the {MAX_BODY_CHARS}-character cap.")
    audience = str(request.get("audience") or "family").strip().lower()
    if audience not in AUDIENCES:
        raise CampaignError(
            "INVALID_AUDIENCE",
            f"audience must be one of {list(AUDIENCES)}.")
    language = str(request.get("language") or "auto").strip().lower()
    if language != "auto" and language not in SUPPORTED_LANGUAGES:
        raise CampaignError(
            "INVALID_LANGUAGE",
            f"language must be 'auto' or one of {list(SUPPORTED_LANGUAGES)}.")
    priority = str(request.get("priority") or "ROUTINE").strip().upper()
    if priority not in PRIORITIES:
        raise CampaignError(
            "INVALID_PRIORITY",
            f"priority must be one of {list(PRIORITIES)}.")
    grade_level = request.get("grade_level")
    if grade_level is not None:
        try:
            grade_level = int(grade_level)
        except (TypeError, ValueError) as exc:
            raise CampaignError(
                "INVALID_GRADE", "grade_level must be 1–12.") from exc
        if not 1 <= grade_level <= 12:
            raise CampaignError("INVALID_GRADE", "grade_level must be 1–12.")
    class_name = str(request.get("class_name") or "").strip()[:64] or None
    if audience == "teachers" and not class_name:
        raise CampaignError(
            "CLASS_REQUIRED",
            "a class-teacher campaign needs class_name.")
    citations = [
        str(item).strip()[:MAX_CITATION_CHARS]
        for item in (request.get("citations") or [])
        if str(item).strip()
    ][:10]
    return {
        "subject": subject,
        "body": body,
        "audience": audience,
        "language": language,
        "priority": priority,
        "grade_level": grade_level,
        "class_name": class_name,
        "term": str(request.get("term") or "TERM-1").strip()[:32] or "TERM-1",
        "include_inactive": bool(request.get("include_inactive")),
        "citations": citations,
    }


# ---------------------------------------------------------------------------
# Cohort resolution
# ---------------------------------------------------------------------------

@school_scoped
def _student_rows(school_id: str, grade_level: Optional[int],
                  include_inactive: bool) -> list[dict[str, Any]]:
    return _rows(
        """
        SELECT s.student_id, s.source_student_id, s.first_name, s.last_name,
               s.grade_level, s.family_id, s.parent_email,
               s.preferred_language, s.is_active,
               to_jsonb(s)->>'student_email' AS student_email
          FROM students s
         WHERE s.school_id = %s
           AND (%s OR s.is_active)
           AND (%s IS NULL OR s.grade_level = %s)
         ORDER BY s.family_id NULLS LAST, s.student_id
        """,
        (school_id, bool(include_inactive), grade_level, grade_level),
    )


@school_scoped
def _teacher_rows(school_id: str, class_name: str,
                  term: str) -> list[dict[str, Any]]:
    return _rows(
        """
        SELECT DISTINCT st.staff_id, st.source_staff_id, st.full_name, st.email
          FROM timetable_slots ts
          JOIN staff st
            ON st.school_id = ts.school_id
           AND (st.source_staff_id = ts.teacher_ref
                OR st.staff_id::text = ts.teacher_ref)
         WHERE ts.school_id = %s
           AND ts.class_name = %s
           AND ts.term = %s
         ORDER BY st.email
        """,
        (school_id, class_name, term),
    )


@school_scoped
def resolve_cohort(school_id: str, request: dict[str, Any]) -> dict[str, Any]:
    """Resolve the audience into recipients and explicit skips."""
    ensure_campaign_schema()
    sid = str(school_id or "default")[:64]
    plan = _norm_request(request)
    audience = plan["audience"]
    requested_language = plan["language"]
    recipients: list[dict[str, Any]] = []
    skips: list[dict[str, Any]] = []

    if audience in {"student", "family"}:
        rows = _student_rows(sid, plan["grade_level"], plan["include_inactive"])
        if audience == "student":
            for row in rows:
                email = str(row.get("student_email") or "").strip()
                routing = "student_email"
                if not email:
                    email = str(row.get("parent_email") or "").strip()
                    routing = "parent_email_fallback"
                if not email:
                    skips.append({
                        "reason": "NO_EMAIL",
                        "student_id": int(row["student_id"]),
                        "student_ids": [int(row["student_id"])],
                        "count": 1,
                    })
                    continue
                recipients.append({
                    "to": email,
                    "recipient": mask_email(email),
                    "language": _language(row.get("preferred_language"),
                                          requested_language),
                    "student_ids": [int(row["student_id"])],
                    "family_id": row.get("family_id"),
                    "routing": routing,
                    "merged_siblings": 0,
                })
        else:
            families: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                key = str(row.get("family_id") or
                          f"student:{row['student_id']}")[:64]
                families.setdefault(key, []).append(row)
            for key, members in families.items():
                email = ""
                for member in members:
                    candidate = str(member.get("parent_email") or "").strip()
                    if candidate:
                        email = candidate
                        break
                student_ids = sorted(int(m["student_id"]) for m in members)
                if not email:
                    skips.append({
                        "reason": "NO_PARENT_EMAIL",
                        "family_id": key,
                        "student_ids": student_ids,
                        "count": 1,
                    })
                    continue
                recipients.append({
                    "to": email,
                    "recipient": mask_email(email),
                    "language": _language(members[0].get("preferred_language"),
                                          requested_language),
                    "student_ids": student_ids,
                    "family_id": key,
                    "routing": "parent_email",
                    "merged_siblings": max(0, len(members) - 1),
                })
    else:
        rows = _teacher_rows(sid, plan["class_name"], plan["term"])
        seen: set[str] = set()
        for row in rows:
            email = str(row.get("email") or "").strip()
            if not email:
                skips.append({
                    "reason": "NO_TEACHER_EMAIL",
                    "teacher_ref": row.get("source_staff_id")
                    or str(row.get("staff_id") or ""),
                    "count": 1,
                })
                continue
            if email.lower() in seen:
                continue
            seen.add(email.lower())
            recipients.append({
                "to": email,
                "recipient": mask_email(email),
                "language": _language("en", requested_language),
                "student_ids": [],
                "family_id": None,
                "routing": "staff_email",
                "merged_siblings": 0,
            })

    if len(recipients) > MAX_RECIPIENTS:
        raise CampaignError(
            "CAMPAIGN_TOO_LARGE",
            f"{len(recipients)} recipients is over the {MAX_RECIPIENTS} cap; "
            "narrow the grade or class.")

    language_counts = Counter(item["language"] for item in recipients)
    routing_counts = Counter(item["routing"] for item in recipients)
    return {
        "plan": plan,
        "recipients": recipients,
        "skips": skips,
        "recipient_count": len(recipients),
        "language_counts": dict(sorted(language_counts.items())),
        "routing_counts": dict(sorted(routing_counts.items())),
        "merged_siblings": sum(item["merged_siblings"] for item in recipients),
        "skip_count": len(skips),
        "skipped_students": sum(
            len(item.get("student_ids") or []) for item in skips),
    }


def plan_version(school_id: str, cohort: dict[str, Any]) -> str:
    """The exact plan digest: scope, wording and the addressed recipients."""
    plan = cohort["plan"]
    canonical = {
        "school_id": str(school_id or "default")[:64],
        "audience": plan["audience"],
        "grade_level": plan["grade_level"],
        "class_name": plan["class_name"],
        "term": plan["term"],
        "include_inactive": plan["include_inactive"],
        "subject": plan["subject"],
        "body": plan["body"],
        "language": plan["language"],
        "priority": plan["priority"],
        "citations": plan["citations"],
        "recipients": [item["to"] for item in cohort["recipients"]],
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _build_preview(school_id: str, cohort: dict[str, Any],
                   now_utc: Optional[datetime]) -> dict[str, Any]:
    plan = cohort["plan"]
    subject_payload = pii_guard.strip_pii_for_broadcast(
        plan["subject"], school_id=school_id, actor="campaign_preview")
    body_payload = pii_guard.strip_pii_for_broadcast(
        plan["body"], school_id=school_id, actor="campaign_preview")
    subject = subject_payload["sanitized_text"]
    body = body_payload["sanitized_text"]
    subject_redactions = int(subject_payload["redaction_count"])
    body_redactions = int(body_payload["redaction_count"])
    citations: list[str] = []
    citation_redactions = 0
    for citation in plan["citations"]:
        cleaned = pii_guard.strip_pii_for_broadcast(
            citation, school_id=school_id, actor="campaign_preview")
        citations.append(cleaned["sanitized_text"])
        citation_redactions += int(cleaned["redaction_count"])
    curfew = curfew_guard.evaluate_curfew_window(
        now_utc, priority=plan["priority"])
    version = plan_version(school_id, cohort)
    pack_version = evidence.pack_version(school_id)
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": (now_utc or datetime.now(timezone.utc)).isoformat(),
        "audience": plan["audience"],
        "subject": subject,
        "body": body,
        "citations": citations,
        "language": plan["language"],
        "priority": plan["priority"],
        "grade_level": plan["grade_level"],
        "class_name": plan["class_name"],
        "term": plan["term"],
        "plan_version": version,
        "recipient_count": cohort["recipient_count"],
        "language_counts": cohort["language_counts"],
        "routing_counts": cohort["routing_counts"],
        "merged_siblings": cohort["merged_siblings"],
        "recipients": [
            {
                "recipient": item["recipient"],
                "language": item["language"],
                "routing": item["routing"],
                "student_ids": item["student_ids"],
                "family_id": item["family_id"],
                "merged_siblings": item["merged_siblings"],
            }
            for item in cohort["recipients"]
        ],
        "skips": cohort["skips"],
        "skip_count": cohort["skip_count"],
        "skipped_students": cohort["skipped_students"],
        "redaction_count": (subject_redactions + body_redactions
                            + citation_redactions),
        "curfew": curfew,
        "policy_pack_version": pack_version,
        "alan_can_write": False,
    }


@school_scoped
def preview(school_id: str = "default", request: Optional[dict[str, Any]] = None,
            *, now_utc: Optional[datetime] = None) -> dict[str, Any]:
    """Dry run: recipients, languages, skips, curfew and plan version."""
    cohort = resolve_cohort(school_id, request or {})
    return _build_preview(school_id, cohort, now_utc)


# ---------------------------------------------------------------------------
# Circular rendering
# ---------------------------------------------------------------------------

@school_scoped
def _latest_audit_id(school_id: str, run_id: str) -> Optional[int]:
    rows = _rows(
        "SELECT id FROM audit_log WHERE school_id=%s AND event_type=%s "
        "AND action='campaign.circular.render' AND detail->>'run_id'=%s "
        "ORDER BY id DESC LIMIT 1",
        (school_id, constants.EVENT_ARTIFACT, run_id),
    )
    return int(rows[0]["id"]) if rows else None


def _circular_request(school_id: str, preview_data: dict[str, Any], kind: str,
                      *, run_id: str, actor: str,
                      audit_ids: tuple[str, ...]) -> artifact_service.ArtifactRequest:
    body_lines = [
        line.strip() for line in preview_data["body"].splitlines()
        if line.strip()
    ][:MAX_CIRCULAR_LINES] or (artifact_service.NO_EVIDENCE,)
    grade = (f"Grade {preview_data['grade_level']}"
             if preview_data["grade_level"] is not None else "All grades")
    citations = list(preview_data.get("citations") or [])
    pack_version = preview_data.get("policy_pack_version")
    if pack_version:
        citations.append(f"Policy pack {pack_version}")
    return artifact_service.ArtifactRequest(
        kind=kind,
        title=preview_data["subject"],
        school_id=school_id,
        run_id=run_id,
        as_of=preview_data["as_of"],
        subject="Circular",
        grade=grade,
        owner=actor,
        summary=tuple(body_lines),
        evidence_rows=(
            ("campaign.audience", preview_data["as_of"], preview_data["audience"]),
            ("campaign.recipients", preview_data["as_of"],
             str(preview_data["recipient_count"])),
            ("campaign.skips", preview_data["as_of"],
             str(preview_data["skip_count"])),
        ),
        citations=tuple(citations),
        audit_ids=audit_ids,
    )


@school_scoped
def render_circular(school_id: str, preview_data: dict[str, Any], *,
                    actor: str, out_root: str | Path | None = None,
                    now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Render, reopen and register the DOCX and PDF circular."""
    sid = str(school_id or "default")[:64]
    run_id = "CAMP-" + uuid.uuid4().hex[:16]
    audit_log.record(
        constants.EVENT_ARTIFACT, action="campaign.circular.render",
        outcome="STARTED", actor=str(actor or sid), school_id=sid,
        detail={"run_id": run_id, "audience": preview_data["audience"],
                "recipient_count": preview_data["recipient_count"]},
    )
    latest = _latest_audit_id(sid, run_id)
    audit_ids: tuple[str, ...] = ((str(latest),) if latest is not None else ())
    root = (Path(out_root or constants.EVIDENCE_ROOT) / "campaigns"
            / _segment(sid) / _segment(run_id))
    store = TemplateStore()
    artifacts: list[dict[str, Any]] = []
    try:
        for kind in CIRCULAR_KINDS:
            request = _circular_request(
                sid, {**preview_data, "as_of": preview_data["as_of"]},
                kind, run_id=run_id, actor=actor, audit_ids=audit_ids)
            result = store.render(kind, request, root, school_id=sid, now=now)
            reopened = artifact_service.validate(result.path, kind)
            row = store.register_artifact(
                school_id=sid, result=result, created_by=str(actor or sid),
                run_id=run_id, citations=request.citations,
                as_of=request.as_of_value())
            artifacts.append({
                "artifact_id": row["artifact_id"],
                "kind": kind,
                "filename": result.filename,
                "mime_type": result.mime_type,
                "bytes": result.bytes,
                "sha256": result.sha256,
                "spec_hash": result.spec_hash,
                "footer": result.footer,
                "as_of": request.as_of_value(),
                "citations": list(request.citations),
                "pages": int(reopened.get("pages") or 0),
                "slides": int(reopened.get("slides") or 0),
                "sheets": int(reopened.get("sheet_count") or 0),
                "download_path": f"/api/v1/chat/artifacts/{row['artifact_id']}",
            })
    except Exception as exc:
        audit_log.record(
            constants.EVENT_ARTIFACT, action="campaign.circular.render",
            outcome="FAILED", actor=str(actor or sid), school_id=sid,
            detail={"run_id": run_id, "error": type(exc).__name__},
        )
        raise
    audit_log.record(
        constants.EVENT_ARTIFACT, action="campaign.circular.render",
        outcome="READY", actor=str(actor or sid), school_id=sid,
        detail={"run_id": run_id,
                "artifact_ids": [item["artifact_id"] for item in artifacts],
                "kinds": [item["kind"] for item in artifacts],
                "recipient_count": preview_data["recipient_count"]},
    )
    return artifacts


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------

@school_scoped
def _pending_campaign(school_id: str, campaign_key: str) -> Optional[dict[str, Any]]:
    rows = _rows(
        "SELECT action_id, payload FROM approval_actions "
        "WHERE school_id=%s AND action=%s "
        "AND status='PENDING_HUMAN_APPROVAL' "
        "AND payload->>'campaign_key'=%s "
        "ORDER BY created_at DESC LIMIT 1",
        (str(school_id)[:64], CAMPAIGN_ACTION, campaign_key),
    )
    return rows[0] if rows else None


@school_scoped
def stage_campaign(
    school_id: str = "default",
    request: Optional[dict[str, Any]] = None,
    *,
    actor: str = "",
    approval_store: Any,
    out_root: str | Path | None = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Render the circular and stage exactly one approval for the campaign."""
    sid = str(school_id or "default")[:64]
    cohort = resolve_cohort(sid, request or {})
    preview_data = _build_preview(sid, cohort, now_utc)
    if preview_data["recipient_count"] == 0:
        audit_log.record(
            audit_log.EVENT_APPROVAL, action="campaign.stage",
            outcome="REFUSED", actor=str(actor or sid), school_id=sid,
            detail={"refusal_code": "NO_RECIPIENTS",
                    "skip_count": preview_data["skip_count"]},
        )
        return {
            "status": "NO_EVIDENCE",
            "school_id": sid,
            "refusal_code": "NO_RECIPIENTS",
            "detail": "No recipient in this cohort has a usable email address.",
            "preview": preview_data,
        }
    if not preview_data["curfew"]["allowed_now"]:
        audit_log.record(
            audit_log.EVENT_APPROVAL, action="campaign.stage",
            outcome="REFUSED", actor=str(actor or sid), school_id=sid,
            detail={"refusal_code": "CURFEW_ACTIVE",
                    "release_at_utc": preview_data["curfew"].get("release_at_utc"),
                    "recipient_count": preview_data["recipient_count"]},
        )
        return {
            "status": "REFUSED",
            "school_id": sid,
            "refusal_code": "CURFEW_ACTIVE",
            "detail": (
                "Routine campaign held by the 20:00–07:00 GST curfew; "
                "stage it after 07:00 or mark it URGENT_COMPLIANCE."),
            "release_at_utc": preview_data["curfew"].get("release_at_utc"),
            "preview": preview_data,
        }

    campaign_key = preview_data["plan_version"]
    existing = _pending_campaign(sid, campaign_key)
    if existing:
        return {
            "status": "STAGED",
            "idempotent": True,
            "school_id": sid,
            "approval_id": existing["action_id"],
            "campaign_key": campaign_key,
            "preview": preview_data,
        }

    artifacts = render_circular(
        sid, preview_data, actor=actor, out_root=out_root, now=now_utc)

    payload = {
        "school_id": sid,
        "channel": "email",
        "audience": preview_data["audience"],
        "subject": preview_data["subject"],
        "body": preview_data["body"],
        "recipients": [
            {
                "to": item["to"],
                "language": item["language"],
                "routing": item["routing"],
                "student_ids": item["student_ids"],
                "family_id": item["family_id"],
                "merged_siblings": item["merged_siblings"],
            }
            for item in cohort["recipients"]
        ],
        "recipient_count": preview_data["recipient_count"],
        "language_counts": preview_data["language_counts"],
        "skip_count": preview_data["skip_count"],
        "skips": preview_data["skips"],
        "campaign_key": campaign_key,
        "plan_version": campaign_key,
        "priority": preview_data["priority"],
        "allowed_now": preview_data["curfew"]["allowed_now"],
        "release_at_utc": preview_data["curfew"].get("release_at_utc"),
        "curfew_reason": preview_data["curfew"].get("reason"),
        "redaction_count": preview_data["redaction_count"],
        "artifact_ids": [item["artifact_id"] for item in artifacts],
        "circular_artifacts": artifacts,
        "policy_pack_version": preview_data.get("policy_pack_version"),
        "basis": {
            "source": "students / staff / timetable_slots",
            "routing": "PLAN §6.4 — SIS address first, one per family, one per teacher",
            "recipient_count": preview_data["recipient_count"],
            "language_counts": preview_data["language_counts"],
            "skip_count": preview_data["skip_count"],
            "plan_version": campaign_key,
        },
    }
    approval_id = approval_store.stage(
        CAMPAIGN_ACTION, "WRITE",
        (f"Circular campaign '{preview_data['subject']}' to "
         f"{preview_data['recipient_count']} recipient(s) in "
         f"{preview_data['language_counts']}; rendered and staged. "
         "Awaiting human approval — nothing sent."),
        payload, created_by=actor,
    )
    audit_log.record(
        audit_log.EVENT_APPROVAL, action="campaign.stage",
        outcome="STAGED", actor=str(actor or sid), school_id=sid,
        detail={"approval_id": approval_id, "campaign_key": campaign_key,
                "audience": preview_data["audience"],
                "recipient_count": preview_data["recipient_count"],
                "language_counts": preview_data["language_counts"],
                "skip_count": preview_data["skip_count"],
                "redaction_count": preview_data["redaction_count"],
                "artifact_ids": payload["artifact_ids"]},
    )
    return {
        "status": "STAGED",
        "idempotent": False,
        "school_id": sid,
        "approval_id": approval_id,
        "campaign_key": campaign_key,
        "preview": preview_data,
        "artifacts": artifacts,
    }


__all__ = [
    "AUDIENCES",
    "CAMPAIGN_ACTION",
    "CIRCULAR_KINDS",
    "CampaignError",
    "MAX_RECIPIENTS",
    "SUPPORTED_LANGUAGES",
    "ensure_campaign_schema",
    "mask_email",
    "plan_version",
    "preview",
    "render_circular",
    "resolve_cohort",
    "stage_campaign",
]
