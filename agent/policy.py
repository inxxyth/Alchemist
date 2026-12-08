"""Pure admissibility and guardrail checks for the AgentRun loop.

Nothing in this module talks to PostgreSQL. Callers pass plain dicts and
receive a verdict; persistence lives in :mod:`agent.trace`.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

import pii_guard

REDACTED = "[REDACTED]"


class AgentGuardrailError(RuntimeError):
    """A structural violation the caller must not recover from silently."""


# Closed refusal vocabulary persisted on agent_runs.refusal_code.
REFUSAL_NO_EVIDENCE = "NO_EVIDENCE"
REFUSAL_TOOL_UNKNOWN = "TOOL_UNKNOWN"
REFUSAL_TOOL_NOT_PERMITTED = "TOOL_NOT_PERMITTED"
REFUSAL_ARGS_INVALID = "ARGS_INVALID"
REFUSAL_LOOP_DETECTED = "LOOP_DETECTED"
REFUSAL_TOOL_FAILURE_BUDGET = "TOOL_FAILURE_BUDGET"
REFUSAL_CROSS_SCHOOL_DENIED = "CROSS_SCHOOL_DENIED"
REFUSAL_EVIDENCE_CONTRADICTED = "EVIDENCE_CONTRADICTED"
REFUSAL_NO_CONSENT = "NO_CONSENT"
REFUSAL_CONSENT_EXPIRED = "CONSENT_EXPIRED"
REFUSAL_ALLERGY_CONFLICT = "ALLERGY_CONFLICT"
REFUSAL_MEDICATION_UNKNOWN = "MEDICATION_UNKNOWN"
REFUSAL_EPISODE_INCOMPLETE = "EPISODE_INCOMPLETE"
REFUSAL_GRADING_NOT_READY = "GRADING_NOT_READY"
REFUSAL_GRADING_NEEDS_REVIEW = "GRADING_NEEDS_REVIEW"
REFUSAL_SEND_REQUIRES_APPROVAL = "SEND_REQUIRES_APPROVAL"
REFUSAL_MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
REFUSAL_MODEL_PROTOCOL = "MODEL_PROTOCOL"
REFUSAL_CODES = frozenset({
    REFUSAL_NO_EVIDENCE,
    REFUSAL_TOOL_UNKNOWN,
    REFUSAL_TOOL_NOT_PERMITTED,
    REFUSAL_ARGS_INVALID,
    REFUSAL_LOOP_DETECTED,
    REFUSAL_TOOL_FAILURE_BUDGET,
    REFUSAL_CROSS_SCHOOL_DENIED,
    REFUSAL_EVIDENCE_CONTRADICTED,
    REFUSAL_NO_CONSENT,
    REFUSAL_CONSENT_EXPIRED,
    REFUSAL_ALLERGY_CONFLICT,
    REFUSAL_MEDICATION_UNKNOWN,
    REFUSAL_EPISODE_INCOMPLETE,
    REFUSAL_GRADING_NOT_READY,
    REFUSAL_GRADING_NEEDS_REVIEW,
    REFUSAL_SEND_REQUIRES_APPROVAL,
    REFUSAL_MODEL_UNAVAILABLE,
    REFUSAL_MODEL_PROTOCOL,
})

# Identifier fields that make an evidence item citable.
EVIDENCE_ID_KEYS = (
    "id",
    "student_id",
    "clause_id",
    "clause_number",
    "node_id",
    "submission_id",
    "staff_id",
    "family_id",
    "portal_target",
    "service",
)

# Intent -> the evidence kinds that may terminate a run successfully.
# A confident paragraph backed by an unrelated tool is not a valid answer.
INTENT_EVIDENCE_KINDS: dict[str, frozenset[str]] = {
    "attendance": frozenset({"attendance_stage", "student_risk",
                              "policy_clause", "substitute_candidate"}),
    "fees": frozenset({"student_risk", "policy_clause",
                       "substitute_candidate"}),
    "vaccination": frozenset({"student_risk", "policy_clause"}),
    "inclusion": frozenset({"student_risk", "policy_clause"}),
    "coverage": frozenset({"substitute_candidate"}),
    "compliance": frozenset({"student_risk", "policy_clause",
                             "substitute_candidate"}),
    "portal": frozenset({"attendance_stage", "policy_clause",
                         "portal_staging"}),
    "roster": frozenset({"roster_count"}),
    "policy": frozenset({"policy_clause", "policy_search", "graph",
                         "student_risk"}),
    "sports": frozenset({"sports"}),
    "sen": frozenset({"sen"}),
    "timetable": frozenset({"timetable"}),
    "whatsapp": frozenset({"whatsapp"}),
    "teams": frozenset({"teams"}),
    "parent_plan": frozenset({"approval", "notification_draft",
                              "attendance_stage"}),
    "teacher_lesson": frozenset({"artifact"}),
    "curriculum": frozenset({"rubric_evaluation", "policy_clause"}),
    "roi": frozenset({"roi_estimate", "roi"}),
    "worklog": frozenset({"worklog", "roi"}),
    "approvals": frozenset({"approval", "audit"}),
    "audit": frozenset({"audit", "approval"}),
    "artifacts": frozenset({"artifact"}),
    "clinic": frozenset({"clinic_pattern", "clinic_episode",
                         "clinic_evidence_pack", "policy_clause"}),
    "clinic_visits": frozenset({"clinic_visits"}),
    "staff_leave": frozenset({"staff_leave", "timetable"}),
    "campaign_preview": frozenset({"campaign"}),
    "overview_brief": frozenset({"overview"}),
    "clinic_medication": frozenset({"clinic_medication_check",
                                    "clinic_episode", "policy_clause"}),
    "grading": frozenset({"grading_queue", "grading_submission",
                           "grading_rubric_gap", "grading_analytics",
                           "rubric_evaluation"}),
    "proactive": frozenset({"proactive_attendance", "proactive_clinic",
                             "proactive_grading", "proactive_wrap"}),
    "safeguarding_prevention": frozenset({"policy_clause", "policy_search",
                                          "safeguarding_plan"}),
}

_INTENT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("overview_brief", ("morning brief", "what needs me", "what changed in the school",
                        "since yesterday", "school brief",
                        "الملخص الصباحي", "ما الذي يحتاجني")),
    # Phase 5 proactivity. The phrases are specific: a plain "attendance" or
    # "clinic" question must keep its domain intent.
    ("proactive", ("proactive scan", "proactive scans", "scheduled scan",
                   "scheduled scans", "attendance scan", "clinic scan",
                   "grading scan", "grading backlog", "end-of-day wrap",
                   "end of day wrap", "task proposals", "proactive task",
                   "proactive tasks", "what did the scans find",
                   "الفحوص الاستباقية", "فحص الحضور", "فحص العيادة",
                   "ملخص نهاية اليوم")),
    # Safeguarding prevention/awareness is a plan from the loaded clauses, not
    # a refusal and not a generic policy lookup.
    ("safeguarding_prevention", (
        "narcotic", "narcotics", "substance misuse", "drug awareness",
        "drug prevention", "drug abuse", "awareness campaign",
        "prevention plan", "safeguarding awareness",
        "التوعية بالمخدرات", "الوقاية من المخدرات", "إساءة استخدام المواد",
    )),
    # Agent workspace reads. These are deliberately specific phrases: a bare
    # "approval" or "audit" must not steal a compliance or policy question.
    ("worklog", ("worklog", "work log", "what did you do", "what have you done",
                 "what did alan do", "your work today", "what has alan done",
                 "سجل العمل", "ماذا فعلت")),
    ("approvals", ("pending approval", "pending approvals", "approval queue",
                   "awaiting approval", "waiting for approval",
                   "what is waiting for approval", "what's waiting for approval",
                   "staged approval", "staged approvals",
                   "الموافقات المعلقة", "بانتظار الموافقة")),
    ("audit", ("audit log", "audit trail", "recent audit", "audit events",
               "what happened recently", "سجل التدقيق", "الأحداث الأخيرة")),
    ("artifacts", ("artifact", "artifacts", "documents you made",
                   "files you made", "generated files", "generated documents",
                   "المستندات", "الملفات")),
    ("teacher_lesson", ("lesson plan", "lesson with a rubric", "forces lesson",
                        "slide deck", "make a lesson",
                        "worksheet", "differentiated worksheet",
                        "science class")),
    ("parent_plan", ("stage the parent emails", "parent emails",
                      "parent communication plan", "parent outreach plan",
                      "risk cases, but do not send")),
    ("campaign_preview", ("circular", "campaign", "who would receive",
                          "parent communication plan",
                          "تعميم", "حملة", "من سيستلم")),
    ("clinic_visits", ("clinic visits", "clinic visit", "visited the clinic",
                       "visit the clinic", "clinic this week", "clinic last week",
                       "clinic next week", "clinic count", "students visited",
                       "زيارات العيادة", "زاروا العيادة", "العيادة هذا الأسبوع",
                       "كم عدد الطلاب الذين زاروا العيادة")),
    ("staff_leave", ("teachers took leave", "teachers on leave", "staff leave",
                     "staff on leave", "teachers leave", "teacher leave",
                     "leave next week", "leave this week", "how many teachers",
                     "إجازة المعلمين", "غياب المعلمين", "المعلمون في إجازة")),
    ("timetable", ("timetable", "statutory minutes", "disruption repair",
                   "cover the grade", "teacher is out", "uncovered period")),
    ("teams", ("teams message", "microsoft teams", "leadership channel",
               "grade 9 channel", "meeting brief")),
    ("whatsapp", ("whatsapp notice", "whatsapp message", "whatsapp cluster",
                  "unread parent messages", "parent messages",
                  "رسائل واتساب", "إشعار واتساب")),
    ("coverage", ("substitute", "cover", "covering", "staffing gap",
                  "leave request", "teacher absence",
                  "بديل", "بدلاء", "تغطية", "غياب معلم")),
    ("sen", ("sen inspection binder", "sen reviews", "sen review",
             "sen profile", "sen gaps", "iep review", "iep reviews",
             "inclusion binder", "students of determination review")),
    ("inclusion", ("inclusion", "sen", "iep", "students of determination",
                    "determination", "pass portal", "pass sync",
                    "الدمج", "ذوي الاحتياجات", "التربية الخاصة",
                    "خطة تعليمية فردية")),
    ("clinic_medication", ("administer", "give medication", "medication safety",
                           "can we give", "dose of", "paracetamol", "ibuprofen",
                           "antihistamine", "salbutamol", "adrenaline", "insulin",
                           "الدواء", "دواء", "جرعة", "وصفة طبية")),
    ("clinic", ("clinic", "school nurse", "nurse", "sick bay", "medical room",
                "clinic visit", "clinic episode", "medical episode", "repeat visit",
                "outbreak", "allergy", "allergies",
                "العيادة", "الممرضة", "غرفة العيادة", "زيارة العيادة")),
    ("vaccination", ("vaccination", "vaccinate", "immunisation",
                      "immunization", "immunity", "health record",
                      "التحصين", "التطعيم", "اللقاح", "السجل الصحي")),
    ("fees", ("fee", "fees", "payment", "overdue", "invoice", "bursar",
              "tuition",
              "الرسوم", "الرسوم الدراسية", "فاتورة", "المتأخرات")),
    # Portal staging sits before attendance so an explicit eSIS/PASS/excusal
    # goal drives the sinker plan; a plain attendance question (the hero
    # goal) still classifies as attendance. SEN phrasing such as "pass
    # portal" keeps the earlier inclusion intent.
    ("portal", ("esis", "spea", "pass portal", "adek pass", "portal",
                 "attendance excusal", "excusal", "fill the form",
                 "البوابة", "مزامنة pass", "إدخال النتائج")),
    ("sports", ("team sheet", "inter-house", "inter house",
                "not cleared to play", "return to play", "nominated players",
                "sports day", "u14 football", "u16 football")),
    ("attendance", ("attendance", "absent", "absence", "absences",
                    "truant", "chronic absence", "attendance rate",
                    "الحضور", "الغياب", "الغيابات", "التأخر", "الانتظام",
                    "الغياب المزمن")),
    ("roster", ("roster", "enrolment count", "enrollment count",
                "how many students", "how many active students",
                "which grades", "most active students",
                "active students by grade", "students per grade",
                "student count",
                "الطلاب", "الطلبة", "السجل", "القائمة", "المسجلين",
                "عدد الطلاب", "كم طالب", "كم عدد الطلاب")),
    # GRADING-1: grading sits immediately before curriculum so "assessment",
    # "rubric" and "marks" goals resolve to the grading tools. Earlier intents
    # (attendance, clinic, ...) still win when their keywords are present.
    ("grading", ("grade", "grades", "grading", "mark", "marks", "re-mark",
                  "remark", "moderation", "moderate", "submission",
                  "submissions", "assessment", "rubric", "mark scheme",
                  "التصحيح", "الدرجات", "درجات", "الدرجة", "درجة",
                  "مراجعة الدرجات", "تقييم")),
    ("curriculum", ("rubric", "lesson plan", "curriculum", "assessment",
                    "competency",
                    "المناهج", "المهارات")),
    ("roi", ("roi", "time saved", "minutes saved", "hours saved",
             "time did you save", "time have you saved",
             "minutes did you save", "hours did you save",
             "الوقت الموفر", "الوقت الموفَّر")),
    ("policy", ("policy", "clause", "regulation", "compliance", "khda",
                "adek", "moe",
                "السياسة", "اللائحة", "البند", "القاعدة", "التنظيم",
                "وزارة التربية", "وزارة التعليم", "هيئة المعرفة")),
)

# Word-boundary patterns: a short keyword such as "sen" must not match inside
# longer words ("absence", "absences", "present"). Without this, any portal
# goal about a student absence drifts to the inclusion intent and stages a
# parent notification instead of the portal fill (M7.0).
_INTENT_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (intent, tuple(re.compile(rf"\b{re.escape(keyword)}\b")
                   for keyword in keywords))
    for intent, keywords in _INTENT_KEYWORDS
)

_CROSS_SCHOOL_GOAL_RE = re.compile(r"\bschool[_-]([a-z0-9][a-z0-9_-]{0,62})\b",
                                   re.IGNORECASE)
_NON_SCHOOL_SUFFIXES = frozenset({
    "id", "name", "year", "term", "code", "level", "policy", "data",
    "system", "record", "records", "portal", "calendar", "fees", "fee",
})

_MULTI_DIGIT_RE = re.compile(r"\b\d{2,}(?:\.\d+)?\b")
_DECIMAL_RE = re.compile(r"\b\d+\.\d+\b")
#: A quoted timestamp is provenance, not a school fact. Mask it before the
#: numeric guard so clock digits and fractional seconds are not treated as
#: invented counts.
_ISO_TIMESTAMP_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
)
#: "Last 30 days" is a requested window, not a measured value.
_TIME_WINDOW_RE = re.compile(
    r"\b(?:last|past|next|previous|within|over|for)\s+\d+\s+"
    r"(?:day|days|week|weeks|month|months|year|years)\b",
    re.IGNORECASE,
)
#: Spelled counts ("two clinic visits") need the digit 2 to be visible to the
#: support set. The multi-digit regex intentionally skipped 0-9, which made
#: every spelled number unprovable even when the evidence carried it.
_SINGLE_DIGIT_RE = re.compile(r"\b\d\b")

_SPELLED_NUMBERS = {
    "zero": 0.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0,
    "five": 5.0, "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0,
    "ten": 10.0, "eleven": 11.0, "twelve": 12.0, "thirteen": 13.0,
    "fourteen": 14.0, "fifteen": 15.0, "sixteen": 16.0,
    "seventeen": 17.0, "eighteen": 18.0, "nineteen": 19.0,
    "twenty": 20.0,
}


def classify_intent(goal: str) -> str:
    """Classify a goal into the closed planner intent vocabulary.

    Unknown goals return ``"unknown"`` and are refused **before** any tool
    runs. This is the code-level version of "show the working or refuse".
    """
    text = str(goal or "").lower()
    if not text.strip():
        return "unknown"
    for intent, patterns in _INTENT_PATTERNS:
        if any(pattern.search(text) for pattern in patterns):
            return intent
    return "unknown"


def referenced_other_school(goal: str, school_id: str) -> Optional[str]:
    """Return a school id named in the goal that is not the caller's school."""
    caller = str(school_id or "default").strip().lower()
    for match in _CROSS_SCHOOL_GOAL_RE.finditer(str(goal or "")):
        suffix = match.group(1).lower()
        if suffix in _NON_SCHOOL_SUFFIXES:
            continue
        candidate = f"school_{suffix}"
        if candidate not in {caller, f"school_{caller}"}:
            return candidate
    return None


def canonical_args_digest(args: dict[str, Any]) -> str:
    """Stable short digest for loop detection and replay."""
    payload = json.dumps(args or {}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _redact_text(text: str) -> str:
    return pii_guard.redact_free_text(text)[0]


def _scrub_value(value: Any, redact_keys: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        return {
            key: REDACTED if key in redact_keys else _scrub_value(item, redact_keys)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item, redact_keys) for item in value]
    return value


def scrub_args(args: dict[str, Any],
               redact_keys: tuple[str, ...] = ()) -> dict[str, Any]:
    """Return a copy of ``args`` with free text redacted and secrets masked."""
    scrubbed = _scrub_value(args or {}, redact_keys)
    return scrubbed if isinstance(scrubbed, dict) else {}


def scrub_plan(plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Redact free text in a stored plan; the plan is evidence, not a secret."""
    scrubbed = _scrub_value(plan or [], ())
    return scrubbed if isinstance(scrubbed, list) else []


def cap_observation(obs: dict[str, Any], max_bytes: int = 4096) -> dict[str, Any]:
    """Scrub free text and keep the serialized observation bounded."""
    scrubbed = _scrub_value(obs or {}, ())
    if not isinstance(scrubbed, dict):
        scrubbed = {"value": scrubbed}
    payload = json.dumps(scrubbed, sort_keys=True, default=str)
    if len(payload.encode("utf-8")) <= max_bytes:
        return scrubbed
    marker = json.dumps({"truncated": True, "preview": ""}, sort_keys=True)
    keep = max(0, max_bytes - len(marker.encode("utf-8")))
    return {"truncated": True, "preview": payload[:keep]}


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    # Unknown JSON-schema type: do not pretend to validate it.
    return False


def _coerce_scalar(value: Any, expected: Any) -> Any:
    """Accept a JSON number where the tool declares an integer.

    Models routinely emit ``20.0`` for an integer argument. Rejecting that is
    a typing accident, not a safety property; only integral values are
    accepted, so a genuine fraction still fails.
    """
    if (expected == "integer" and isinstance(value, float)
            and not isinstance(value, bool) and value.is_integer()):
        return int(value)
    return value


def validate_args_schema(args: Any,
                         schema: dict[str, Any]) -> tuple[bool, str]:
    """Check required keys, declared types and enum membership.

    Integral floats are normalised to integers in place so a model's ``20.0``
    reaches a tool that declares ``20``.
    """
    if not isinstance(args, dict):
        return False, "Arguments must be a JSON object"

    schema = schema or {}
    required = schema.get("required") or []
    for key in required:
        if key not in args:
            return False, f"Missing required argument '{key}'"

    properties = schema.get("properties") or {}
    for key, spec in properties.items():
        if key not in args:
            continue
        value = args[key]
        expected = (spec or {}).get("type")
        if expected is not None:
            allowed = expected if isinstance(expected, list) else [expected]
            for item in allowed:
                coerced = _coerce_scalar(value, item)
                if coerced is not value:
                    value = coerced
                    args[key] = coerced
                    break
            if not any(_matches_type(value, item) for item in allowed):
                rendered = "|".join(str(item) for item in allowed)
                return False, (
                    f"Argument '{key}' must be of type {rendered}, "
                    f"got {type(value).__name__}"
                )
        enum = (spec or {}).get("enum")
        if enum is not None and value not in enum:
            return False, f"Argument '{key}' must be one of {enum!r}"
        items = (spec or {}).get("items")
        if expected == "array" and isinstance(items, dict):
            item_type = items.get("type")
            if item_type is not None and isinstance(value, list):
                for index, item in enumerate(value):
                    value[index] = _coerce_scalar(item, item_type)
                    if not _matches_type(value[index], item_type):
                        return False, (
                            f"Argument '{key}[{index}]' must be of type "
                            f"{item_type}, got {type(item).__name__}"
                        )
    return True, ""


def validate_step_proposal(
    tool_name: str,
    args: Any,
    tools_registry: dict[str, Any],
    permissions: frozenset[str],
    seen_calls: set[tuple[str, str]],
) -> tuple[bool, Optional[str], Optional[str]]:
    """Admit or refuse one proposed tool call, in the mandated order."""
    if tool_name not in tools_registry:
        return False, REFUSAL_TOOL_UNKNOWN, f"Unknown tool '{tool_name}'"

    spec = tools_registry[tool_name]
    if spec.effect == "write":
        raise AgentGuardrailError(
            f"Tool '{tool_name}' has effect='write' which violates the "
            "read/propose-only invariant"
        )
    if spec.permission not in permissions:
        return (
            False,
            REFUSAL_TOOL_NOT_PERMITTED,
            f"Role lacks permission '{spec.permission}' for tool '{tool_name}'",
        )

    valid, reason = validate_args_schema(args, spec.params)
    if not valid:
        return False, REFUSAL_ARGS_INVALID, reason

    digest = canonical_args_digest(args)
    if (tool_name, digest) in seen_calls:
        return (
            False,
            REFUSAL_LOOP_DETECTED,
            f"Repeated call to '{tool_name}' with identical args_digest '{digest}'",
        )
    return True, None, None


_AGENTIC_META_EVIDENCE = frozenset({
    "school_context", "school_catalog", "capability",
})


#: A goal that asks for a deliverable document, not just an answer. An explicit
#: file format always counts; a generic noun (brief/report/pack) counts only
#: with a creation verb, so "show me the report" stays a read question.
_DOCUMENT_FORMAT_RE = re.compile(r"\b(?:pdf|docx|pptx|xlsx)\b", re.IGNORECASE)
_DOCUMENT_NOUN_RE = re.compile(
    r"\b(?:brief|report|pack|deck|one[- ]pager|memo|write[- ]?up|document)\b",
    re.IGNORECASE,
)
_DOCUMENT_VERB_RE = re.compile(
    r"\b(?:prepare|create|make|draft|render|generate|build|write|give|"
    r"produce|compile|put together)\b",
    re.IGNORECASE,
)


def requests_document(text: str) -> bool:
    """Whether the goal asks for a rendered document as the outcome."""
    body = str(text or "")
    if _DOCUMENT_FORMAT_RE.search(body):
        return True
    return bool(_DOCUMENT_NOUN_RE.search(body)
                and _DOCUMENT_VERB_RE.search(body))


def has_domain_evidence(history: list[dict[str, Any]]) -> bool:
    """Require at least one executed non-meta tool with citable evidence.

    The meta tools (context/catalogue/capability discovery) orient the model;
    they cannot by themselves terminate an agentic answer.
    """
    for item in history:
        if str(item.get("status") or "") != "EXECUTED":
            continue
        for entry in item.get("evidence") or []:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("kind") or "") in _AGENTIC_META_EVIDENCE:
                continue
            if entry.get("kind") and any(entry.get(key)
                                         for key in EVIDENCE_ID_KEYS):
                return True
    return False


def _has_citable_evidence(steps: list[dict[str, Any]]) -> bool:
    for step in steps:
        if step.get("status") != "EXECUTED":
            continue
        for item in step.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            if not item.get("kind"):
                continue
            if any(item.get(key) for key in EVIDENCE_ID_KEYS):
                return True
    return False


def evidence_kinds(steps: list[dict[str, Any]]) -> set[str]:
    kinds: set[str] = set()
    for step in steps:
        for item in step.get("evidence") or []:
            if isinstance(item, dict) and item.get("kind"):
                kinds.add(str(item["kind"]))
    return kinds


def steps_for_intent(steps: list[dict[str, Any]],
                     intent: Optional[str]) -> list[dict[str, Any]]:
    """Filter trace steps to evidence kinds admitted for ``intent``."""
    allowed = INTENT_EVIDENCE_KINDS.get(str(intent or ""))
    if allowed is None:
        return [s for s in steps if s.get("status") == "EXECUTED"]
    return [
        s for s in steps
        if s.get("status") == "EXECUTED" and (evidence_kinds([s]) & allowed)
    ]


def detect_contradiction(steps: list[dict[str, Any]]) -> bool:
    """True when a tool observation explicitly contradicts an earlier claim."""
    for step in steps:
        observation = step.get("observation")
        if isinstance(observation, dict) and observation.get("contradicts"):
            return True
        for item in step.get("evidence") or []:
            if isinstance(item, dict) and item.get("contradicts"):
                return True
    return False


def _number_tokens(text: str) -> list[str]:
    cleaned = str(text or "")
    cleaned = _ISO_TIMESTAMP_RE.sub(" ", cleaned)
    cleaned = _TIME_WINDOW_RE.sub(" ", cleaned)
    found = _MULTI_DIGIT_RE.findall(cleaned)
    found.extend(_DECIMAL_RE.findall(cleaned))
    found.extend(_SINGLE_DIGIT_RE.findall(cleaned))
    return list(dict.fromkeys(found))


def _numeric(value: str) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clause_numbers(steps: list[dict[str, Any]]) -> set[str]:
    numbers: set[str] = set()
    for step in steps:
        for item in step.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            raw = item.get("clause_number")
            if raw is not None:
                numbers.add(str(raw).strip())
    return numbers


def _grade_numbers(steps: list[dict[str, Any]]) -> set[float]:
    grades: set[float] = set()
    for step in steps:
        for item in step.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            raw = item.get("grade_level")
            try:
                grades.add(float(raw))
            except (TypeError, ValueError):
                pass
    return grades


def verify_evidence_and_numbers(
    answer: str, steps: list[dict[str, Any]],
    intent: Optional[str] = None,
) -> tuple[bool, str]:
    """Require citable, intent-appropriate evidence and grounded numbers."""
    if not str(answer or "").strip():
        return False, "Answer is empty; refusing to return an unstated conclusion"
    admissible = steps_for_intent(steps, intent)
    if not _has_citable_evidence(admissible):
        if intent and intent in INTENT_EVIDENCE_KINDS:
            return False, (
                f"No executed step produced citable evidence of a kind "
                f"admissible for intent '{intent}'"
            )
        return False, "No executed step produced citable evidence"

    combined = json.dumps(
        [
            {"observation": step.get("observation"), "evidence": step.get("evidence")}
            for step in admissible
        ],
        sort_keys=True,
        default=str,
    )
    supported_values = {
        value
        for token in _number_tokens(combined)
        if (value := _numeric(token)) is not None
    }
    evidence_count = sum(len(step.get("evidence") or []) for step in admissible)
    counts = {float(len(admissible)), float(evidence_count)}
    clauses = _clause_numbers(admissible)
    grades = _grade_numbers(admissible)

    def _supported(token: str, value: Optional[float]) -> bool:
        if token in combined:
            return True
        if value is not None and (value in supported_values or value in counts):
            return True
        if value is not None and value in grades:
            return True
        for clause in clauses:
            if not clause:
                continue
            if token == clause or token.startswith(f"{clause}."):
                return True
            # "4.2" in the answer is supported by clause "4"
            if _numeric(clause) == value:
                return True
        return False

    for token in _number_tokens(answer):
        if _supported(token, _numeric(token)):
            continue
        return False, f"Number '{token}' in answer has no supporting evidence"

    # Small spelled-out numbers are common in prose ("four effective days").
    for word in re.findall(r"[A-Za-z]+", answer or ""):
        lowered = word.lower()
        if lowered not in _SPELLED_NUMBERS:
            continue
        value = _SPELLED_NUMBERS[lowered]
        if value in supported_values or value in counts or value in grades:
            continue
        return False, f"Number word '{word}' in answer has no supporting evidence"

    return True, "verified"
