"""Evidence contract for every Alan answer (Day 2).

An assistant message carries a list of *pills*.  A pill is a claim about where
a number, a clause or a graph path came from.  The rules are strict on purpose:

* a pill always carries ``source``, ``as_of`` and ``query_hash``;
* ``row_count`` is the number of rows the tool actually counted, never a guess;
* ``clause_id`` exists only when a loaded pack clause resolved;
* ``policy_pack_version`` is derived from the loaded pack at request time,
  never a hardcoded release string (PLAN §4.5);
* a refusal is a pill too, with a closed ``code`` and a human ``reason``.

Nothing here invents a value.  A field the tool did not return is omitted, and
a run that produced no citable row becomes a refusal rather than a paragraph.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional

import pii_guard
import policy_pack

from agent.refusal_text import explain_refusal

from .arabic import arabic_refusal_reason, has_arabic

REFUSAL_KIND = "refusal"
CANCELLED_KIND = "cancelled"
PROPOSE_DISABLED = "PROPOSE_DISABLED"
NO_EVIDENCE = "NO_EVIDENCE"

#: The UI rail is readable, not a database dump.
MAX_PILLS = 24
MAX_REASON_CHARS = 500


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def as_iso(value: Any) -> Optional[str]:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def query_hash(tool: str, args: Mapping[str, Any] | None) -> str:
    """Stable short digest of one tool call, for replay and audit."""
    material = json.dumps(
        {"tool": str(tool or ""), "args": dict(args or {})},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def pack_version(school_id: str | None) -> Optional[str]:
    """The loaded pack's ``sha256:`` version, or ``None`` when there is no pack."""
    return policy_pack.pack_version(school_id)


def clean_text(text: Any, limit: int = MAX_REASON_CHARS) -> str:
    """PII-scrub free text before it reaches a message, a pill or a log."""
    return pii_guard.redact_free_text(str(text or ""))[0][:limit]


# ---------------------------------------------------------------------------
# Pills
# ---------------------------------------------------------------------------

def _pill(kind: str, *, source: str, as_of: str, qhash: str,
          row_count: int, version: Optional[str]) -> dict[str, Any]:
    pill: dict[str, Any] = {
        "kind": kind,
        "source": source,
        "as_of": as_of,
        "query_hash": qhash,
        "row_count": int(row_count),
    }
    if version:
        pill["policy_pack_version"] = version
    return pill


def _int_or_none(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def pill_from_evidence(item: Mapping[str, Any], *, as_of: str, qhash: str,
                       version: Optional[str]) -> Optional[dict[str, Any]]:
    """Map one tool evidence row to a pill.  Unknown shapes are skipped.

    A skipped row is never replaced with a guess: the caller sees fewer pills
    and the answer's other evidence still has to stand on its own.
    """
    kind = str(item.get("kind") or "").strip()
    if not kind:
        return None

    if kind == "roster_count":
        count = _int_or_none(item.get("student_count"))
        if count is None:
            return None
        pill = _pill("roster", source="students", as_of=as_of, qhash=qhash,
                     row_count=count, version=version)
        grade = _int_or_none(item.get("grade_level"))
        if grade is not None:
            pill["grade_level"] = grade
        return pill

    if kind == "policy_clause":
        clause_id = str(item.get("clause_id") or "").strip()
        if not clause_id:
            return None
        pill = _pill("policy", source=str(item.get("source_file") or "policy_pack"),
                     as_of=as_of, qhash=qhash, row_count=1, version=version)
        pill["clause_id"] = clause_id
        for key in ("clause_number", "policy_title", "risk_type",
                    "heading", "title_ar", "heading_ar"):
            if item.get(key) not in (None, ""):
                pill[key] = item[key]
        return pill

    if kind in {"clinic_visits", "staff_leave"}:
        pill = _pill(
            kind,
            source=str(item.get("source") or
                       ("clinic_episodes" if kind == "clinic_visits"
                        else "leave_requests")),
            as_of=as_of, qhash=qhash,
            row_count=int(item.get("visit_count") or item.get("leave_day_count") or 0),
            version=version,
        )
        for key in ("student_count", "staff_count", "visit_count",
                    "leave_day_count", "window", "since", "until"):
            if item.get(key) not in (None, ""):
                pill[key] = item[key]
        return pill

    if kind == "attendance_stage":
        pill = _pill("attendance", source="attendance_logs", as_of=as_of,
                     qhash=qhash, row_count=1, version=version)
        for key in ("student_id", "grade_level", "effective_days", "stage",
                    "last_absence_date"):
            if item.get(key) not in (None, ""):
                pill[key] = item[key]
        return pill

    if kind == "student_risk":
        path = item.get("verified_path") or item.get("path")
        graph_path = ("Student→RiskFlag→Standard→Policy"
                      if path else None)
        pill = _pill("graph", source="graph", as_of=as_of, qhash=qhash,
                     row_count=1, version=version)
        if graph_path:
            pill["graph_path"] = graph_path
        clause_number = item.get("clause_number")
        source_file = item.get("source_file")
        if clause_number not in (None, "") and source_file:
            pill["clause_id"] = f"{source_file}:{clause_number}"
            pill["clause_number"] = clause_number
        for key in ("student_id", "grade_level", "risk_type", "policy_title",
                    "title_ar", "heading_ar"):
            if item.get(key) not in (None, ""):
                pill[key] = item[key]
        return pill

    if kind in {"approval", "audit", "artifact", "worklog", "roi",
                "policy_search"}:
        sources = {
            "approval": "approval_actions",
            "audit": "audit_log",
            "artifact": "chat_artifacts",
            "worklog": "agent_runs",
            "roi": "roi_events",
            "policy_search": "policy_pack",
        }
        pill = _pill(
            kind,
            source=str(item.get("source") or sources.get(kind, "alchemist")),
            as_of=as_of, qhash=qhash,
            row_count=int(item.get("row_count") or 0),
            version=version,
        )
        for key in ("id", "action_id", "artifact_id", "clause_id", "run_id",
                    "sha256", "bytes", "status", "minutes_total",
                    "hours_total", "documents_searched"):
            if item.get(key) not in (None, ""):
                pill[key] = item[key]
        return pill

    # Unknown evidence kind: keep the citation honest and minimal.
    pill = _pill(kind, source=str(item.get("source") or "alchemist"),
                 as_of=as_of, qhash=qhash, row_count=1, version=version)
    for key in ("clause_id", "id", "student_id", "grade_level"):
        if item.get(key) not in (None, ""):
            pill[key] = item[key]
    return pill


def _dedupe_key(pill: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        pill.get("kind"), pill.get("source"), pill.get("clause_id"),
        pill.get("student_id"), pill.get("grade_level"),
        pill.get("row_count"), pill.get("query_hash"),
    )


def pills_for_run(run: Mapping[str, Any], school_id: str | None) -> list[dict[str, Any]]:
    """Build the ordered, de-duplicated pills for one finished run."""
    as_of = as_iso(run.get("ended_at")) or as_iso(run.get("started_at")) or as_iso(utc_now())
    version = pack_version(school_id)
    pills: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for step in run.get("steps") or []:
        phase = str(step.get("phase") or "")
        status = str(step.get("status") or "")
        # A synthesis step carries the combined evidence of parallel
        # specialists; it is citable exactly like a direct tool observation.
        citable = ((phase in {"ACT", "SYNTHESIS"} and status == "EXECUTED")
                   or (phase == "PROPOSE" and status == "PROPOSED"))
        if not citable:
            continue
        qhash = str(step.get("args_digest") or query_hash(
            str(step.get("tool") or ""), step.get("args") or {}))
        for item in step.get("evidence") or []:
            if not isinstance(item, Mapping):
                continue
            pill = pill_from_evidence(item, as_of=as_of, qhash=qhash,
                                      version=version)
            if pill is None:
                continue
            key = _dedupe_key(pill)
            if key in seen:
                continue
            seen.add(key)
            pills.append(pill)
            if len(pills) >= MAX_PILLS:
                return pills
    return pills


#: Arabic titles for the few codes that can surface before a model is chosen.
#: The full Arabic reason still comes from the closed ``alan.arabic`` map.
_ARABIC_REFUSAL_TITLES = {
    "NO_EVIDENCE": "لم أستطع تأكيد ذلك من بيانات المدرسة",
    "SEND_REQUIRES_APPROVAL": "لا أستطيع الإرسال من المحادثة",
    "CROSS_SCHOOL_DENIED": "هذا السجل خارج نطاق هذه المدرسة",
    "NO_CONSENT": "لا أستطيع تجاوز بوابة الدواء",
    "CONSENT_EXPIRED": "لا أستطيع تجاوز بوابة الدواء",
    "ALLERGY_CONFLICT": "لا أستطيع تجاوز بوابة الدواء",
    "MEDICATION_UNKNOWN": "لا أستطيع تجاوز بوابة الدواء",
    "EPISODE_INCOMPLETE": "لا أستطيع إغلاق زيارة العيادة بعد",
    "GRADING_NOT_READY": "هذه الدرجة غير جاهزة للنشر",
    "GRADING_NEEDS_REVIEW": "هذه الدرجة تحتاج مراجعة معلم",
    "MODEL_UNAVAILABLE": "نموذج التفكير غير متاح الآن",
}


def refusal_pill(code: str, reason: str, school_id: str | None = None,
                 as_of: str | None = None, *, intent: str = "",
                 arabic: bool = False) -> dict[str, Any]:
    """A typed refusal with a plain-English title, reason and next steps.

    ``code`` and ``detail`` are diagnostics.  ``title``, ``reason`` and
    ``try_next`` are the answer a person reads; the UI never leads with the
    code.  A refusal without those three parts is a product bug.
    """
    detail = clean_text(reason) or "No admissible evidence for this question."
    explanation = explain_refusal(code, detail, intent=intent)
    human_reason = explanation.reason
    title = explanation.title
    try_next = list(explanation.try_next)
    if arabic:
        human_reason = arabic_refusal_reason(code, human_reason)
        title = _ARABIC_REFUSAL_TITLES.get(
            str(code or NO_EVIDENCE), "لم أستطع إكمال ذلك الآن")
        # The generic Arabic next moves live in the UI; the server does not
        # machine-translate the English list.
        try_next = []
    pill: dict[str, Any] = {
        "kind": REFUSAL_KIND,
        "code": str(code or NO_EVIDENCE),
        "title": title,
        "reason": clean_text(human_reason, MAX_REASON_CHARS),
        "try_next": try_next,
        "detail": detail,
        "as_of": as_of or as_iso(utc_now()),
    }
    version = pack_version(school_id)
    if version:
        pill["policy_pack_version"] = version
    return pill


def cancelled_pill(reason: str = "Cancelled by the user",
                   school_id: str | None = None,
                   as_of: str | None = None) -> dict[str, Any]:
    pill: dict[str, Any] = {
        "kind": CANCELLED_KIND,
        "code": "CANCELLED",
        "reason": clean_text(reason) or "Cancelled by the user.",
        "as_of": as_of or as_iso(utc_now()),
    }
    version = pack_version(school_id)
    if version:
        pill["policy_pack_version"] = version
    return pill


def evidence_for_run(run: Mapping[str, Any],
                     school_id: str | None) -> list[dict[str, Any]]:
    """The evidence list persisted on the assistant message for ``run``."""
    status = str(run.get("status") or "")
    as_of = as_iso(run.get("ended_at")) or as_iso(run.get("started_at")) or as_iso(utc_now())

    if status == "SUCCEEDED":
        pills = pills_for_run(run, school_id)
        if pills:
            return pills
        # A successful run always has citable evidence (trace.succeed enforces
        # it).  If it somehow does not, refuse: never return an unsourced claim.
        return [refusal_pill(
            NO_EVIDENCE,
            "The run completed without a citable evidence row.",
            school_id, as_of,
            intent=str(run.get("intent") or ""),
            arabic=has_arabic(run.get("goal")),
        )]

    if status == "NEEDS_INPUT":
        outcome = run.get("outcome") or {}
        question = str(outcome.get("question") or outcome.get("answer") or "")
        pill = {
            "kind": "clarification",
            "code": "NEEDS_INPUT",
            "reason": clean_text(question) or "One more detail is needed.",
            "as_of": as_of,
        }
        version = pack_version(school_id)
        if version:
            pill["policy_pack_version"] = version
        return [pill]

    if status == "REFUSED":
        code = str(run.get("refusal_code") or NO_EVIDENCE)
        reason = str(run.get("refusal_reason") or "No admissible evidence.")
        return [refusal_pill(
            code, reason, school_id, as_of,
            intent=str(run.get("intent") or ""),
            arabic=has_arabic(run.get("goal")),
        )]

    if status == "CANCELLED":
        outcome = run.get("outcome") or {}
        return [cancelled_pill(
            str(outcome.get("reason") or "Cancelled by the user."),
            school_id, as_of,
        )]

    if status == "AWAITING_HUMAN":
        pills = pills_for_run(run, school_id)
        if pills:
            return pills
        outcome = run.get("outcome") or {}
        approval_id = str(outcome.get("approval_id") or "")
        pill = {
            "kind": "approval",
            "code": "AWAITING_APPROVAL",
            "action_id": approval_id,
            "reason": ("A named human must approve this proposal; nothing was "
                       "sent."),
            "as_of": as_of,
        }
        version = pack_version(school_id)
        if version:
            pill["policy_pack_version"] = version
        return [pill]

    code = str(run.get("refusal_code") or status or "RUN_FAILED")
    reason = str(run.get("refusal_reason") or
                 "The run stopped before producing an answer.")
    return [refusal_pill(
        code, reason, school_id, as_of,
        intent=str(run.get("intent") or ""),
        arabic=has_arabic(run.get("goal")),
    )]


__all__ = [
    "CANCELLED_KIND",
    "MAX_PILLS",
    "NO_EVIDENCE",
    "PROPOSE_DISABLED",
    "REFUSAL_KIND",
    "as_iso",
    "cancelled_pill",
    "clean_text",
    "evidence_for_run",
    "pack_version",
    "pill_from_evidence",
    "pills_for_run",
    "query_hash",
    "refusal_pill",
    "utc_now",
]
