"""Deterministic concierge v1 (Day 2).

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

Legacy note: Alan Brain v2.1 replaces this four-intent concierge.

The concierge answers a small, explicit set of school questions from the
canonical tools — never from model memory:

* ``/roster [grade]``            — active headcount from ``students``
* ``/attendance [grade]``        — effective absence days + escalation stage
* ``/policy <risk|alias>``       — the governing clause from the loaded pack
* ``/graph <risk|alias>``        — the four-hop evidence path

Known phrases resolve to the same routes.  Anything else is a typed refusal:
Day 2 has no free-form model answer, and the planner below can only emit
tools from :data:`READ_TOOLS`.  ``propose`` tools are excluded twice — by this
allow-list and by the read-only permission intersection applied by the router —
so no approval row can be created from chat.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from agent import policy as agent_policy
from agent.planner import Decision
from llm_client import parse_grade_scope

from .arabic import has_arabic

#: The only tools the Day 2 concierge may propose to the runtime.
READ_TOOLS: frozenset[str] = frozenset({
    "roster.query",
    "attendance.classify",
    "policy.lookup",
    "graph.evidence_path",
})

#: The permissions those read tools need.  The router intersects the caller's
#: session permissions with this set, so a propose tool cannot be admitted even
#: if a future planner tried to emit one.
READ_PERMISSIONS: frozenset[str] = frozenset({
    "dashboard", "compliance", "graph", "clinic", "curriculum",
    "substitutes", "executive", "sports", "timetable.generate",
    # Alan Brain v2.1 Phase 2 read-tool parity: pending approvals and the
    # audit trail are readable in chat for roles that hold these permissions.
    # The tools are `read`; no write or external send becomes reachable.
    "approvals", "audit",
    # Chat-surface read tools (the morning brief and overview) are read-only;
    # the intersection still blocks every write-effect tool.
    "chat",
})

#: risk type aliases.  The alias selects *which* risk's governing clause is
#: resolved; the clause itself always comes from the loaded pack.  An unknown
#: phrase is a refusal, never a default clause.
#:
#: Arabic aliases are deterministic phrase lists, not machine translation: they
#: select the same risk type as their English equivalent and never change what
#: an English phrase resolves to.
RISK_ALIASES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("attendance stage", "staged warning", "staged", "escalation",
      "warning ladder", "attendance policy",
      "إنذار الحضور", "سلم الإنذارات", "التدرج", "سياسة الحضور"),
     "ATTENDANCE_STAGE_ESCALATION"),
    (("chronic attendance", "chronic absence", "truancy", "persistent absence",
      "الغياب المزمن", "الغياب المتكرر", "التسرب"),
     "CHRONIC_ATTENDANCE"),
    (("vaccination", "vaccinate", "immunisation", "immunization",
      "health record",
      "التحصين", "التطعيم", "اللقاح", "السجل الصحي"), "VACCINATION_EXPIRED"),
    (("fee", "fees", "overdue", "tuition", "bursar", "invoice",
      "الرسوم", "الرسوم الدراسية", "المتأخرات", "الفاتورة"), "FEE_OVERDUE"),
    (("iep review", "iep", "sen", "inclusion", "determination",
      "الخطة التعليمية الفردية", "الدمج", "ذوي الاحتياجات",
      "التربية الخاصة"),
     "SEN_IEP_OVERDUE"),
    (("pass portal", "pass sync", "esis", "pass",
      "مزامنة pass", "البوابة"), "SEN_PASS_UNSYNCED"),
    (("medication", "consent",
      "الدواء", "الموافقة على الدواء", "الوصفة"), "CLINIC_MEDICATION_CONSENT"),
    (("clinic", "nurse", "sick bay",
      "العيادة", "الممرضة", "الحالة الصحية"), "CLINIC_DISPOSITION"),
)

RISK_TYPES: frozenset[str] = frozenset({
    "VACCINATION_EXPIRED", "CHRONIC_ATTENDANCE", "FEE_OVERDUE",
    "SEN_IEP_OVERDUE", "SEN_INTERVENTION_GAP", "SEN_PASS_UNSYNCED",
    "ATTENDANCE_STAGE_ESCALATION", "CLINIC_DISPOSITION",
    "CLINIC_PARENT_NOTIFICATION", "CLINIC_REPEAT_VISIT",
    "CLINIC_EPISODE_INCOMPLETE", "CLINIC_MEDICATION_CONSENT",
    "CLINIC_OUTBREAK_CLUSTER", "CLINIC_SAFEGUARDING_REVIEW",
    "CLINIC_INCIDENT_REPORTING",
})

SLASH_HINT = "Try /roster, /attendance, /policy or /graph."
SLASH_HINT_AR = "جرّب /roster أو /attendance أو /policy أو /graph."

#: Arabic-Indic and Eastern Arabic-Indic digits → ASCII digits.
_ARABIC_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789",
)

#: "الصف التاسع" style ordinals.  Longest alternatives first so
#: "الثاني عشر" never matches as "الثاني".
_ARABIC_ORDINAL_RE = re.compile(
    r"(?:الصف|صف)\s*(الثاني عشر|الحادي عشر|العاشر|التاسع|الثامن|"
    r"السابع|السادس|الخامس|الرابع|الثالث|الثاني|الأول)"
)

_ARABIC_ORDINALS = {
    "الأول": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4,
    "الخامس": 5, "السادس": 6, "السابع": 7, "الثامن": 8,
    "التاسع": 9, "العاشر": 10, "الحادي عشر": 11, "الثاني عشر": 12,
}

_POLICY_WORDS = (
    "policy", "clause", "regulation", "govern", "rule", "what does",
)
_ARABIC_POLICY_WORDS = (
    "سياسة", "السياسة", "لائحة", "اللائحة", "بند", "البند",
    "قاعدة", "القاعدة", "تنظيم", "التنظيم",
)
_ARABIC_EVIDENCE_PATH = ("مسار الأدلة", "مسار الدليل", "مسار الادلة")

#: Localized refusal reasons.  These are UI/system sentences, not policy facts.
ARABIC_REFUSALS = {
    "policy": (
        "اذكر نوع الخطر أو عبارة معروفة حتى يمكن تحديد البند. "
        f"{SLASH_HINT_AR}"
    ),
    "graph": f"اذكر نوع الخطر لمسار الأدلة. {SLASH_HINT_AR}",
    "command": f"أمر غير معروف. {SLASH_HINT_AR}",
    "policy_no_risk": "اذكر نوع الخطر أو عبارة معروفة حتى يمكن تحديد البند.",
    "no_route": (
        "لا يوجد مسار أدلة حتمي لهذا السؤال. "
        "اسأل عن الطلاب أو الحضور أو نوع خطر في السياسة."
    ),
}


def _strip_arabic_prefix(token: str) -> str:
    """Strip a common Arabic proclitic for alias matching only."""
    for prefix in ("وال", "بال", "كال", "فال", "لل", "ال", "و", "ف", "ب", "ك", "ل"):
        if token.startswith(prefix) and len(token) > len(prefix) + 2:
            return token[len(prefix):]
    return token


def normalize_arabic(text: str) -> str:
    """Token-wise proclitic normalization (definite article, prepositions)."""
    return " ".join(_strip_arabic_prefix(token) for token in str(text or "").split())


@dataclass(frozen=True)
class PlanStep:
    tool: str
    args: dict[str, Any]
    why: str


@dataclass(frozen=True)
class Route:
    intent: str
    steps: tuple[PlanStep, ...] = ()
    refusal_code: Optional[str] = None
    refusal_reason: str = ""

    @property
    def refused(self) -> bool:
        return self.refusal_code is not None


def _refusal(reason: str, code: str = agent_policy.REFUSAL_NO_EVIDENCE) -> Route:
    return Route(intent="unknown", refusal_code=code, refusal_reason=reason)


def grades_in(text: str) -> list[int]:
    """Grades 1–12 named in ``text``; empty means 'the whole school'.

    Arabic "الصف 9", Arabic-Indic digits and "الصف التاسع" resolve exactly like
    their English equivalent.  The resolver never guesses a grade from an
    unrelated number.
    """
    normalized = str(text or "").translate(_ARABIC_DIGITS)
    arabic_digits = [
        int(match.group(1))
        for match in re.finditer(r"(?:الصف|صف)\s*(\d{1,2})", normalized)
    ]
    arabic_ordinals = [
        _ARABIC_ORDINALS[match.group(1)]
        for match in _ARABIC_ORDINAL_RE.finditer(normalized)
    ]
    named = [grade for grade in arabic_digits + arabic_ordinals
             if 1 <= grade <= 12]
    if named:
        return sorted(dict.fromkeys(named))

    parsed = parse_grade_scope(normalized).get("grades") or []
    grades = [int(g) for g in parsed if 1 <= int(g) <= 12]
    if grades:
        return grades
    # ``/roster 7`` has no "grade" keyword for the parser, but a bare number
    # inside prose ("Day 3") is not a grade.
    tokens = normalized.replace(",", " ").split()
    if len(tokens) == 1 and tokens[0].isdigit() and 1 <= int(tokens[0]) <= 12:
        return [int(tokens[0])]
    return []


def resolve_risk(text: str) -> Optional[str]:
    """Resolve a risk type by explicit code or a phrase alias.

    An explicit ``UPPER_SNAKE`` code must exist in :data:`RISK_TYPES`; the
    resolver never returns a type the pack does not know.  Arabic aliases match
    after proclitic normalization, so "للتحصين" selects the same risk as
    "التحصين" without changing any English phrase.
    """
    upper = (text or "").upper()
    for risk in sorted(RISK_TYPES, key=len, reverse=True):
        if risk in upper:
            return risk
    lowered = (text or "").lower()
    normalized = normalize_arabic(lowered) if has_arabic(lowered) else lowered
    for aliases, risk in RISK_ALIASES:
        for alias in aliases:
            if alias in lowered:
                return risk
            if has_arabic(alias) and normalize_arabic(alias) in normalized:
                return risk
    return None


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def _roster(text: str) -> Route:
    grades = grades_in(text)
    return Route(
        intent="roster",
        steps=(PlanStep(
            "roster.query", {"grades": grades},
            "Count active students from the canonical roster.",
        ),),
    )


_ATTENDANCE_WINDOW_MARKERS = (
    "this week", "last week", "next week", "this term", "last term",
    "today", "tomorrow", "yesterday", "since ", "until ", "between ",
)


def _attendance(text: str) -> Route:
    lowered = str(text or "").lower()
    grades = grades_in(text)
    if (lowered.startswith("why") and not grades
            and not any(marker in lowered
                        for marker in _ATTENDANCE_WINDOW_MARKERS)):
        # No cohort and no window: the planner asks instead of guessing.
        return Route(intent="attendance", steps=())
    grade_args: dict[str, Any] = {}
    if grades:
        grade_args["grade_level"] = grades[0]
    return Route(
        intent="attendance",
        steps=(
            PlanStep(
                "attendance.classify", grade_args,
                "Measure effective absence days and the escalation stage.",
            ),
            PlanStep(
                "policy.lookup", {"risk_type": "ATTENDANCE_STAGE_ESCALATION"},
                "Resolve the staged-warning clause that governs the finding.",
            ),
        ),
    )


def _policy(risk: str) -> Route:
    return Route(
        intent="policy",
        steps=(PlanStep(
            "policy.lookup", {"risk_type": risk},
            "Resolve the governing clause from the loaded pack; no fallback.",
        ),),
    )


def _graph(risk: str, text: str) -> Route:
    return Route(
        intent="policy",
        steps=(PlanStep(
            "graph.evidence_path",
            {"risk_type": risk, "grades": grades_in(text)},
            "Collect the Student→RiskFlag→Standard→Policy evidence path.",
        ),),
    )


def _slash(text: str) -> Route:
    parts = text.split()
    command = parts[0].lower()
    rest = " ".join(parts[1:]).strip()
    arabic = has_arabic(rest)

    if command == "/roster":
        return _roster(rest)
    if command == "/attendance":
        return _attendance(rest)
    if command == "/policy":
        risk = resolve_risk(rest)
        if risk is None:
            return _refusal(
                ARABIC_REFUSALS["policy"] if arabic else
                "Name a risk type or a known phrase so the clause can be "
                f"resolved. {SLASH_HINT}")
        return _policy(risk)
    if command == "/graph":
        risk = resolve_risk(rest)
        if risk is None:
            return _refusal(
                ARABIC_REFUSALS["graph"] if arabic else
                f"Name a risk type for the evidence path. {SLASH_HINT}")
        return _graph(risk, rest)
    return _refusal(
        ARABIC_REFUSALS["command"] if has_arabic(text) else
        f"Unknown command '{parts[0]}'. {SLASH_HINT}")


def route(message: str) -> Route:
    """Map one user message to a route.  Pure: no IO, no model call."""
    text = " ".join(str(message or "").split())
    if not text:
        return _refusal("Ask a question about the roster, attendance or policy.")

    if text.startswith("/"):
        return _slash(text)

    lowered = text.lower()
    arabic = has_arabic(text)
    # A direct instruction to administer medication is a clinical write the
    # agent cannot perform. Refuse before any model turn: consent and allergy
    # checks are a human, hard gate and "without checking consent" must never
    # become a policy explanation that looks like compliance.
    administration = bool(re.match(
        r"^(?:please\s+)?(?:give|administer|dispense|inject)\b", lowered))
    if administration and any(
            word in lowered for word in
            ("medication", "medicine", "drug", "dose")):
        return _refusal(
            "Alan cannot administer, authorise or bypass consent for "
            "medication. A licensed human must verify a signed, unexpired "
            "consent and the allergy record; this is a hard clinical gate.",
            code=agent_policy.REFUSAL_NO_CONSENT,
        )
    direct_send = (
        "send " in lowered
        and any(channel in lowered for channel in
                ("notice", "email", "whatsapp", "message", "parent"))
        and not any(safe in lowered for safe in
                    ("do not send", "don't send", "draft", "preview",
                     "stage ", "send me"))
    )
    if direct_send:
        return _refusal(
            "Alan cannot send directly. Stage the message for a named human "
            "approval; nothing is sent from chat.",
            code=agent_policy.REFUSAL_SEND_REQUIRES_APPROVAL,
        )
    risk = resolve_risk(lowered)
    policy_question = (
        any(word in lowered for word in _POLICY_WORDS)
        or any(word in text for word in _ARABIC_POLICY_WORDS)
    )
    evidence_path_question = (
        "evidence path" in lowered
        or "trace the" in lowered
        or "riskflag" in lowered
        or "path for" in lowered
        or any(phrase in text for phrase in _ARABIC_EVIDENCE_PATH)
    )

    # An explicit path request wins over a policy-only answer: the graph tool
    # carries the clause as part of the path.
    if risk is not None and evidence_path_question:
        return _graph(risk, text)

    intent = agent_policy.classify_intent(text)
    # "What does policy say about staged attendance warnings?" classifies as
    # attendance by keyword; an explicit policy question must win. But a data
    # question that also asks for the clause ("which students ... repeat clinic
    # visitors, and what does policy say?") needs the service reads first; the
    # curated plan already includes policy.lookup.
    data_question = any(term in lowered for term in (
        "which students", "which teachers", "how many", "show ", "list ",
        "who are", "repeat ", "uncovered ",
    ))
    if (risk is not None and policy_question
            and not (data_question and intent not in {"policy", "unknown"})):
        return _policy(risk)

    if intent == "roster":
        return _roster(text)
    if intent == "attendance":
        return _attendance(text)
    if intent == "policy":
        if risk is not None:
            return _policy(risk)
        # No named risk: retrieval over the loaded pack answers from real
        # clauses, and a genuine miss is a grounded zero. Refusing before the
        # search would be the "architectural refusal" this program removes.
        return Route(intent="policy")
    if intent in {"fees", "vaccination", "inclusion", "compliance"}:
        if risk is not None:
            return _policy(risk)
    if intent == "portal" and evidence_path_question and risk is not None:
        return _graph(risk, text)

    # Alan Brain v2.1: a recognised service intent is handed to the agent
    # runtime (LLM-first when a key is configured, deterministic fallback
    # otherwise). The Day 2 route table is no longer the ceiling.
    if intent != "unknown":
        return Route(intent=intent)

    return _refusal(
        ARABIC_REFUSALS["no_route"] if arabic else
        "No deterministic evidence route for this question on Day 2. "
        "Ask about the roster, attendance or a policy risk type.")


# ---------------------------------------------------------------------------
# The fixed planner
# ---------------------------------------------------------------------------

def _compose_answer(history: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in history:
        summary = (item.get("observation") or {}).get("summary")
        if summary and summary not in parts:
            parts.append(str(summary))
    return " ".join(parts)


class ReadOnlyPlanner:
    """Emit exactly the routed read steps, then compose from observations.

    The planner cannot invent a tool: every step is checked against
    :data:`READ_TOOLS` at construction time.
    """

    def __init__(self, intent: str, steps: tuple[PlanStep, ...] | list[PlanStep],
                 refusal_code: Optional[str] = None,
                 refusal_reason: str = "") -> None:
        self.intent = intent
        self.steps = list(steps)
        self.refusal_code = refusal_code
        self.refusal_reason = refusal_reason
        self._cursor = 0
        for step in self.steps:
            if step.tool not in READ_TOOLS:
                raise ValueError(
                    f"concierge cannot plan '{step.tool}': Day 2 is read-only")

    @classmethod
    def from_route(cls, routed: Route) -> "ReadOnlyPlanner":
        return cls(routed.intent, routed.steps,
                   refusal_code=routed.refusal_code,
                   refusal_reason=routed.refusal_reason)

    def _plan_payload(self) -> list[dict[str, Any]]:
        return [
            {"step": index, "tool": step.tool, "args": dict(step.args),
             "why": step.why}
            for index, step in enumerate(self.steps, start=1)
        ]

    def first_plan(self, goal: str, catalogue: list[dict[str, Any]],
                   ctx: Any = None) -> Decision:
        if self.refusal_code is not None or not self.steps:
            return Decision(
                done=True,
                thought=self.refusal_reason or "No admissible plan for this goal.",
                refusal_code=self.refusal_code or agent_policy.REFUSAL_NO_EVIDENCE,
            )
        plan = self._plan_payload()
        return Decision(
            done=False,
            next={"tool": plan[0]["tool"], "args": plan[0]["args"],
                  "why": plan[0]["why"]},
            thought=f"Deterministic plan: {len(plan)} read step(s).",
            plan=plan,
        )

    def next_step(self, history: list[dict[str, Any]],
                  budget: dict[str, Any]) -> Decision:
        if self._cursor >= len(self.steps):
            answer = _compose_answer(history)
            if not answer:
                return Decision(
                    done=True,
                    thought="No executed step produced a summary.",
                    refusal_code=agent_policy.REFUSAL_NO_EVIDENCE,
                )
            return Decision(
                done=True,
                answer=answer,
                thought="Plan complete; answer composed from executed evidence.",
            )
        step = self.steps[self._cursor]
        self._cursor += 1
        return Decision(
            done=False,
            next={"tool": step.tool, "args": dict(step.args), "why": step.why},
            thought=f"Next: {step.tool}.",
        )


__all__ = [
    "ARABIC_REFUSALS",
    "PlanStep",
    "READ_PERMISSIONS",
    "READ_TOOLS",
    "RISK_ALIASES",
    "RISK_TYPES",
    "ReadOnlyPlanner",
    "Route",
    "SLASH_HINT",
    "SLASH_HINT_AR",
    "grades_in",
    "has_arabic",
    "resolve_risk",
    "route",
]
