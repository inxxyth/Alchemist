"""Planner implementations for AgentRun (M3).

``DeterministicPlanner`` is the shipping planner: it produces the same contract
with fixed per-intent templates and no network. ``LLMPlanner`` is the optional
bonus; the first transport failure or timeout degrades the run to the
deterministic planner for the rest of its life.
"""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import pii_guard
from llm_client import TASK_POLICY_SYNTHESIS
from substitute_ranking import SUBJECT_ALIASES

from . import policy
from .tools import catalogue_for


class PlannerError(RuntimeError):
    """Planner output could not be used."""


class PlannerTimeout(PlannerError):
    """The LLM planner failed or exceeded its per-call budget."""


@dataclass
class Decision:
    done: bool
    next: Optional[dict[str, Any]] = None
    thought: str = ""
    answer: str = ""
    refusal_code: Optional[str] = None
    revised_plan: Optional[list[dict[str, Any]]] = None
    plan: Optional[list[dict[str, Any]]] = None
    clarify: bool = False
    #: Structured final result for the agentic planner.  The runtime still
    #: verifies its answer before a run can succeed.
    result: Optional[dict[str, Any]] = None
    llm_calls: int = 0


_QUESTION_STARTS = (
    "which", "what", "when", "where", "who", "whom", "whose", "why", "how",
    "do ", "does ", "did ", "can ", "could ", "would ", "should ", "is ",
    "are ", "was ", "were ", "will ", "please specify", "please confirm",
    "please tell", "could you", "can you", "would you",
    "هل", "ما ", "ماذا", "أي", "متى", "كيف", "لماذا", "أين", "من ",
)


def looks_like_question(text: str) -> bool:
    """True only for genuinely interrogative text.

    ``NEEDS_INPUT`` is a clarification, not a refusal. A planner answer with no
    evidence is only a clarification when it actually asks the caller for the
    missing scope; a bare factual claim ("the number is 41") must stay a
    refusal so the no-invented-facts guardrail is not weakened.
    """
    clean = str(text or "").strip()
    if not clean:
        return False
    # Strip trailing quotes/brackets so ``"Which week?"`` still counts.
    if clean.rstrip("\"')]").endswith("?"):
        return True
    lowered = clean.lower()
    return any(lowered.startswith(prefix) for prefix in _QUESTION_STARTS)


def _grade_scope(goal: str) -> list[int]:
    from llm_client import parse_grade_scope
    return list(parse_grade_scope(goal).get("grades") or [])


def _subject_from_goal(goal: str) -> str:
    text = str(goal or "").lower()
    for alias in sorted(SUBJECT_ALIASES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", text):
            return SUBJECT_ALIASES[alias]
    return ""


def _student_id_from_goal(goal: str) -> Optional[int]:
    match = re.search(r"\bstudent\s+(?:id\s*)?#?(\d{1,8})\b", str(goal or ""),
                      re.IGNORECASE)
    return int(match.group(1)) if match else None


def _submission_id_from_goal(goal: str) -> Optional[int]:
    match = re.search(r"\bsubmission\s+(?:id\s*)?#?(\d{1,8})\b",
                      str(goal or ""), re.IGNORECASE)
    return int(match.group(1)) if match else None


def _assessment_id_from_goal(goal: str) -> Optional[int]:
    match = re.search(r"\bassessment\s+(?:id\s*)?#?(\d{1,8})\b",
                      str(goal or ""), re.IGNORECASE)
    return int(match.group(1)) if match else None


def _action_id_from_goal(goal: str) -> Optional[str]:
    match = re.search(r"\b(ACT-\d{1,8})\b", str(goal or ""), re.IGNORECASE)
    return match.group(1).upper() if match else None


def _artifact_id_from_goal(goal: str) -> Optional[str]:
    match = re.search(r"\bartifact\s+(?:id\s*)?([a-f0-9]{8,24})\b",
                      str(goal or ""), re.IGNORECASE)
    return match.group(1).lower() if match else None


def _since_from_goal(goal: str) -> Optional[str]:
    """A concrete ISO start date for a workspace read, or ``None``.

    The tools default to a small recent window; an explicit "today", "this
    week" or "last month" must widen or narrow it rather than be ignored. GST
    (UTC+4) decides the calendar date because the school day does.
    """
    text = str(goal or "").lower()
    today = (datetime.now(timezone.utc) + timedelta(hours=4)).date()
    if "today" in text:
        return today.isoformat()
    if "yesterday" in text:
        return (today - timedelta(days=1)).isoformat()
    if "last week" in text or "previous week" in text:
        return (today - timedelta(days=14)).isoformat()
    if "this week" in text or "past week" in text:
        return (today - timedelta(days=7)).isoformat()
    if "last month" in text or "previous month" in text:
        return (today - timedelta(days=62)).isoformat()
    if "this month" in text or "past month" in text:
        return (today - timedelta(days=31)).isoformat()
    return None


_CLINIC_MEDICATION_ALIASES = {
    "paracetamol": "paracetamol",
    "acetaminophen": "paracetamol",
    "ibuprofen": "ibuprofen",
    "antihistamine": "antihistamine",
    "cetirizine": "antihistamine",
    "loratadine": "antihistamine",
    "salbutamol": "salbutamol",
    "albuterol": "salbutamol",
    "adrenaline": "adrenaline_autoinjector",
    "epipen": "adrenaline_autoinjector",
    "insulin": "insulin",
}


def _window_from_goal(goal: str) -> str:
    text = str(goal or "").lower()
    if "next week" in text or "coming week" in text:
        return "next_week"
    if "last week" in text or "previous week" in text:
        return "last_week"
    return "this_week"


def _proactive_workflow_from_goal(goal: str) -> Optional[str]:
    text = str(goal or "").lower()
    if "end-of-day" in text or "end of day" in text or "wrap" in text:
        return "end_of_day"
    if "grading" in text or "moderation" in text or "backlog" in text:
        return "grading_scan"
    if "clinic" in text:
        return "clinic_scan"
    if "attendance" in text:
        return "attendance_scan"
    return None


def _medication_from_goal(goal: str) -> Optional[str]:
    text = str(goal or "").lower()
    for alias in sorted(_CLINIC_MEDICATION_ALIASES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", text):
            return _CLINIC_MEDICATION_ALIASES[alias]
    return None


def _plan_step(no: int, tool: str, args: dict[str, Any], why: str) -> dict[str, Any]:
    return {"step": no, "tool": tool, "args": args, "why": why}


class DeterministicPlanner:
    """Fixed intent→plan templates; behavioural parity with the LLM planner."""

    def __init__(self, goal: str, intent: str) -> None:
        self.goal = goal
        self.intent = intent
        self.grades = _grade_scope(goal)
        self.subject = _subject_from_goal(goal)
        self.plan: list[dict[str, Any]] = []
        self._cursor = 0

    # -- plan construction -------------------------------------------------

    def _attendance_plan(self) -> list[dict[str, Any]]:
        grade = self.grades[0] if self.grades else None
        grade_args = {"grade_level": grade} if grade is not None else {}
        return [
            _plan_step(1, "attendance.classify", grade_args,
                       "Measure effective absence days for the requested cohort."),
            _plan_step(2, "policy.lookup",
                       {"risk_type": "ATTENDANCE_STAGE_ESCALATION"},
                       "Find the staged-warning clause that governs the finding."),
            _plan_step(3, "graph.evidence_path",
                       {"risk_type": "CHRONIC_ATTENDANCE",
                        "grades": self.grades},
                       "Prove the Student→RiskFlag→Standard→Policy path."),
            _plan_step(4, "substitute.rank",
                       {"periods": 1},
                       "Check whether internal cover exists for the staffing gap."),
            _plan_step(5, "notification.draft",
                       {"student_id": None, "risk_type": "CHRONIC_ATTENDANCE"},
                       "Stage a parent notification for human approval."),
        ]

    def _portal_plan(self) -> list[dict[str, Any]]:
        # M7.0: the split-screen demo stages a real ADEK eSIS excusal from
        # the top absence the run just measured. student_id / the absence
        # date are resolved from history at execution time; nothing is
        # invented (see _decision_at_cursor).
        grade = self.grades[0] if self.grades else None
        grade_args = {"grade_level": grade} if grade is not None else {}
        return [
            _plan_step(1, "attendance.classify", grade_args,
                       "Measure effective absence days for the requested cohort."),
            _plan_step(2, "policy.lookup",
                       {"risk_type": "ATTENDANCE_STAGE_ESCALATION"},
                       "Find the staged-warning clause that governs the finding."),
            _plan_step(3, "portal.sink",
                       {"portal_target": "adek_esis",
                        "student_id": None,
                        "fields": {"attendance_date": None, "status": "absent",
                                   "minutes_present": 0}},
                       "Stage the ADEK eSIS absence excusal for human approval."),
        ]

    def _risk_plan(self, risk_type: str, policy_risk: str,
                   propose: bool = True) -> list[dict[str, Any]]:
        grade = self.grades[0] if self.grades else None
        scan_args: dict[str, Any] = {}
        if grade is not None:
            scan_args["grade_level"] = grade
        scan_args["risk_type"] = risk_type
        steps = [
            _plan_step(1, "risk.scan", scan_args,
                       f"Read {risk_type} flags and their governing clauses."),
            _plan_step(2, "policy.lookup", {"risk_type": policy_risk},
                       "Resolve the governing clause without a fallback."),
            _plan_step(3, "graph.evidence_path",
                       {"risk_type": risk_type, "grades": self.grades},
                       "Collect the four-hop evidence path."),
        ]
        if propose:
            steps.append(_plan_step(4, "notification.draft",
                                    {"student_id": None, "risk_type": risk_type},
                                    "Stage a parent notification for human approval."))
        return steps

    def _grading_plan(self) -> list[dict[str, Any]]:
        text = str(self.goal or "").lower()
        assessment_id = _assessment_id_from_goal(self.goal)
        if "rubric" in text and ("gap" in text or "weak" in text):
            args: dict[str, Any] = {}
            if assessment_id is not None:
                args["assessment_id"] = assessment_id
            return [_plan_step(1, "grading.rubric_gap_scan", args,
                               "Find rubric criteria with weak evidence coverage.")]
        if any(term in text for term in ("analytics", "distribution",
                                         "difficulty", "review rate")):
            args = {}
            if assessment_id is not None:
                args["assessment_id"] = assessment_id
            return [_plan_step(1, "grading.analytics", args,
                               "Summarise the assessment distribution and review rate.")]
        submission_id = _submission_id_from_goal(self.goal)
        if submission_id is not None:
            return [_plan_step(1, "grading.submission_summary",
                               {"submission_id": submission_id},
                               "Show per-question grading evidence for one submission.")]
        return [_plan_step(1, "grading.queue_scan", {"limit": 20},
                           "List the grading submissions that need moderation.")]

    def _clinic_plan(self) -> list[dict[str, Any]]:
        return [
            _plan_step(1, "clinic.pattern_scan", {"days": 30},
                       "Measure repeat visits, outbreak clusters and incomplete episodes."),
            _plan_step(2, "policy.lookup", {"risk_type": "CLINIC_REPEAT_VISIT"},
                       "Resolve the governing clinic clause without a fallback."),
            _plan_step(3, "clinic.notification_draft",
                       {"episode_id": None, "channel": "email",
                        "priority": "ROUTINE"},
                       "Stage a grounded clinic follow-up for human approval."),
        ]

    def _clinic_medication_plan(self) -> list[dict[str, Any]]:
        student_id = _student_id_from_goal(self.goal)
        medication_code = _medication_from_goal(self.goal)
        if student_id is None or not medication_code:
            return []
        return [
            _plan_step(1, "clinic.medication_check",
                       {"student_id": student_id,
                        "medication_code": medication_code},
                       "Check consent and allergies before any medication action."),
        ]

    def _base_plan(self) -> list[dict[str, Any]]:
        if self.intent == "safeguarding_prevention":
            return [
                _plan_step(
                    1, "safeguarding.prevention_plan",
                    {"goal": self.goal[:300]},
                    "Build a prevention plan from the safeguarding clauses and "
                    "mark local awareness actions as proposals."),
            ]
        if self.intent == "proactive":
            args: dict[str, Any] = {}
            workflow = _proactive_workflow_from_goal(self.goal)
            if workflow:
                args["workflow"] = workflow
            return [
                _plan_step(1, "proactive.latest", args,
                           "Read the latest scheduled scans and task proposals."),
            ]
        if self.intent == "clinic_visits":
            return [
                _plan_step(1, "clinic.visits.summary",
                           {"window": _window_from_goal(self.goal)},
                           "Count distinct clinic visitors and visits from the real episode rows."),
            ]
        if self.intent == "teacher_lesson":
            text = self.goal.lower()
            subject = ("Physics" if any(word in text for word in
                                        ("force", "forces", "physics", "motion"))
                       else "Science")
            args: dict[str, Any] = {"topic": self.goal, "subject": subject}
            if self.grades:
                args["grade"] = str(self.grades[0])
            return [
                _plan_step(1, "lesson.plan", args,
                           "Draft the lesson deck spec and its rubric."),
            ]
        if self.intent == "parent_plan":
            args: dict[str, Any] = {"limit": 1}
            if self.grades:
                args["grade_level"] = self.grades[0]
            return [
                _plan_step(1, "comms.parent_plan", args,
                           "Stage parent notifications for the real risk cases."),
            ]
        if self.intent == "teams":
            text = self.goal.lower()
            mode = ("meeting_brief" if "meeting brief" in text
                    or "calendar" in text else "draft")
            channel = ("leadership" if "leadership" in text
                       else "grade 9" if "grade 9" in text else "")
            args: dict[str, Any] = {"mode": mode, "topic": self.goal}
            if channel:
                args["channel"] = channel
            return [
                _plan_step(1, "comms.teams", args,
                           "Read the Teams channel draft or meeting brief."),
            ]
        if self.intent == "whatsapp":
            text = self.goal.lower()
            mode = ("inbox" if any(term in text for term in
                                   ("unread", "cluster", "inbox"))
                    else "draft")
            args: dict[str, Any] = {"mode": mode}
            if self.grades:
                args["grade_level"] = self.grades[0]
            return [
                _plan_step(1, "comms.whatsapp", args,
                           "Read the WhatsApp draft or inbound cluster."),
            ]
        if self.intent == "timetable":
            text = self.goal.lower()
            day = ("today" if "today" in text
                   else "tomorrow" if "tomorrow" in text else "tomorrow")
            args: dict[str, Any] = {"day": day}
            return [
                _plan_step(1, "timetable.repair", args,
                           "Cover the day's absent lessons and protect statutory minutes."),
            ]
        if self.intent == "sen":
            args: dict[str, Any] = {}
            if self.grades:
                args["grade_level"] = self.grades[0]
            student_id = _student_id_from_goal(self.goal)
            if student_id is not None:
                args["student_id"] = student_id
            return [
                _plan_step(1, "sen.gaps", args,
                           "Read SEN profiles and their regulator-visible gaps."),
            ]
        if self.intent == "sports":
            return [
                _plan_step(1, "sports.entries",
                           {"event_query": self.goal},
                           "Resolve the event and read its clearance blockers."),
            ]
        if self.intent == "overview_brief":
            return [
                _plan_step(1, "overview.brief", {},
                           "Read the school's morning brief and change view."),
            ]
        if self.intent == "campaign_preview":
            args: dict[str, Any] = {"audience": "family", "language": "auto"}
            if self.grades:
                args["grade_level"] = self.grades[0]
            if "student" in self.goal.lower() and "family" not in self.goal.lower():
                args["audience"] = "student"
            return [
                _plan_step(1, "campaigns.preview", args,
                           "Preview the real cohort, skips, languages and curfew."),
            ]
        if self.intent == "staff_leave":
            plans = [
                _plan_step(1, "staff.leave.summary",
                           {"window": _window_from_goal(self.goal)},
                           "Count teacher leave days from the real leave rows."),
            ]
            if any(term in self.goal.lower()
                   for term in ("class", "uncovered", "cover", "period")):
                plans.append(_plan_step(
                    2, "timetable.coverage.summary",
                    {"window": _window_from_goal(self.goal)},
                    "Match leave days to timetable slots and name uncovered classes."))
            return plans
        if self.intent == "approvals":
            action_id = _action_id_from_goal(self.goal)
            if action_id:
                return [
                    _plan_step(1, "approvals.detail", {"action_id": action_id},
                               "Read one approval's status and safe metadata."),
                ]
            return [
                _plan_step(1, "approvals.list", {"limit": 20},
                           "List the approvals waiting for a named human."),
            ]
        if self.intent == "audit":
            args: dict[str, Any] = {"limit": 20}
            since = _since_from_goal(self.goal)
            if since:
                args["since"] = since
            return [
                _plan_step(1, "audit.recent", args,
                           "Read recent audit decisions and side effects."),
            ]
        if self.intent == "artifacts":
            artifact_id = _artifact_id_from_goal(self.goal)
            if artifact_id:
                return [
                    _plan_step(1, "artifacts.describe",
                               {"artifact_id": artifact_id},
                               "Describe one registered artifact's structure."),
                ]
            return [
                _plan_step(1, "artifacts.list", {"limit": 20},
                           "List the artifacts registered for this school."),
            ]
        if self.intent == "worklog":
            args = {"limit": 10}
            since = _since_from_goal(self.goal)
            if since:
                args["since"] = since
            return [
                _plan_step(1, "worklog.summary", args,
                           "Summarise Alan's runs, approvals and artifacts."),
            ]
        if self.intent == "grading":
            return self._grading_plan()
        if self.intent == "clinic":
            return self._clinic_plan()
        if self.intent == "clinic_medication":
            return self._clinic_medication_plan()
        if self.intent == "portal":
            return self._portal_plan()
        if self.intent == "attendance":
            return self._attendance_plan()
        if self.intent == "fees":
            return self._risk_plan("FEE_OVERDUE", "FEE_OVERDUE")
        if self.intent == "vaccination":
            return self._risk_plan("VACCINATION_EXPIRED", "VACCINATION_EXPIRED")
        if self.intent == "inclusion":
            return [
                _plan_step(1, "graph.evidence_path",
                           {"risk_type": "SEN_IEP_OVERDUE",
                            "grades": self.grades},
                           "Collect the SEN Student→RiskFlag→Standard→Policy path."),
                _plan_step(2, "policy.lookup",
                           {"risk_type": "SEN_IEP_OVERDUE"},
                           "Resolve the IEP review clause."),
                _plan_step(3, "notification.draft",
                           {"student_id": None,
                            "risk_type": "SEN_IEP_OVERDUE"},
                           "Stage a parent notification for human approval."),
            ]
        if self.intent == "compliance":
            return self._risk_plan("CHRONIC_ATTENDANCE", "CHRONIC_ATTENDANCE")
        if self.intent == "coverage":
            args: dict[str, Any] = {"periods": 1}
            if self.subject:
                args["subject_needed"] = self.subject
            return [
                _plan_step(1, "substitute.rank", args,
                           "Rank available internal and agency cover candidates."),
            ]
        if self.intent == "roster":
            return [
                _plan_step(1, "roster.query", {"grades": self.grades},
                           "Count the active roster for the requested grade."),
            ]
        if self.intent == "policy":
            # A named risk is resolved by the deterministic route before the
            # runtime; a free-text policy question is retrieved from the pack.
            return [
                _plan_step(1, "policy.search", {"query": self.goal[:200]},
                           "Retrieve real clauses matching the question."),
            ]
        if self.intent == "roi":
            args = {}
            since = _since_from_goal(self.goal)
            if since:
                args["since"] = since
            return [
                _plan_step(1, "roi.summary", args,
                           "Read recorded minutes returned from the ROI ledger."),
            ]
        return []

    def first_plan(self, goal: str, catalogue: list[dict[str, Any]],
                   ctx: Any = None) -> Decision:
        # "How many teachers are on leave?" has no week. Asking is better than
        # silently choosing one; the runtime renders this as NEEDS_INPUT.
        if (self.intent == "attendance" and not self.grades
                and self.goal.lower().startswith("why")
                and not _has_explicit_window(goal)):
            return Decision(
                done=True,
                clarify=True,
                answer=("Which grade and time window should I use for the "
                        "attendance drop?"),
                thought="The causal attendance goal has no cohort or window.",
            )
        if self.intent == "staff_leave" and not _has_explicit_window(goal):
            return Decision(
                done=True,
                clarify=True,
                answer=("Which week should I use for the leave count — this "
                        "week, last week, or next week?"),
                thought="The leave goal has no explicit time window.",
            )
        self.plan = self._base_plan()
        if not self.plan:
            return Decision(
                done=True, thought="No admissible plan for this goal.",
                refusal_code=policy.REFUSAL_NO_EVIDENCE,
            )
        return Decision(
            done=False,
            next=self.plan[0],
            thought=f"Plan v1: {len(self.plan)} step(s) for intent '{self.intent}'.",
            plan=self.plan,
        )

    # -- execution ---------------------------------------------------------

    def _resolve_student_id(self, history: list[dict[str, Any]]) -> Optional[int]:
        # Prefer the PostgreSQL-backed tools over the graph: Neo4j can retain
        # students that the tenant roster no longer has, and a proposal must
        # resolve a real parent record before it is staged.
        for tool in ("attendance.classify", "risk.scan", "graph.evidence_path"):
            for item in reversed(history):
                if item.get("tool") != tool:
                    continue
                value = (item.get("observation") or {}).get("top_student_id")
                if value is None:
                    continue
                try:
                    return int(value)
                except (TypeError, ValueError):
                    continue
        return None

    def _resolve_absence_date(self, history: list[dict[str, Any]]):
        for item in reversed(history):
            if item.get("tool") != "attendance.classify":
                continue
            value = (item.get("observation") or {}).get("top_absence_date")
            if value:
                return str(value)
        return None

    def _resolve_clinic_episode_id(self, history: list[dict[str, Any]]):
        for item in reversed(history):
            if item.get("tool") != "clinic.pattern_scan":
                continue
            observation = item.get("observation") or {}
            value = observation.get("top_notification_episode_id")
            if value is None:
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
        return None

    def _compose_answer(self, history: list[dict[str, Any]]) -> str:
        """Compose one concise answer from executed observations.

        Risk scans are merged into a single line instead of repeating the same
        "examined N students" sentence for every risk type. Other tool summaries
        keep their order and are de-duplicated.
        """
        risk_counts: dict[str, int] = {}
        risk_scanned = 0
        for item in history:
            if item.get("tool") != "risk.scan":
                continue
            observation = item.get("observation") or {}
            try:
                risk_scanned = max(risk_scanned, int(observation.get("scanned") or 0))
            except (TypeError, ValueError):
                pass
            for key, value in (observation.get("risk_counts") or {}).items():
                try:
                    risk_counts[str(key)] = int(value)
                except (TypeError, ValueError):
                    continue

        parts: list[str] = []
        risk_added = False
        for item in history:
            observation = item.get("observation") or {}
            tool = str(item.get("tool") or "")
            if tool == "risk.scan":
                if risk_added:
                    continue
                risk_added = True
                if risk_scanned:
                    detail = ", ".join(
                        f"{key.replace('_', ' ').lower()} {value}"
                        for key, value in sorted(risk_counts.items())
                        if value
                    )
                    parts.append(
                        f"Risk scan examined {risk_scanned} flagged student(s)"
                        + (f": {detail}." if detail else ".")
                    )
                continue
            summary = observation.get("summary")
            if summary and str(summary) not in parts:
                parts.append(str(summary))
        if not parts:
            return ""
        return " ".join(parts)

    def _decision_at_cursor(self, history: list[dict[str, Any]]) -> Decision:
        if self._cursor >= len(self.plan):
            return Decision(
                done=True,
                answer=self._compose_answer(history),
                thought="Plan complete; answer composed from executed evidence.",
            )
        step = self.plan[self._cursor]
        args = dict(step.get("args") or {})
        if step["tool"] == "notification.draft" and args.get("student_id") is None:
            student_id = self._resolve_student_id(history)
            if student_id is None:
                return Decision(
                    done=True,
                    answer=self._compose_answer(history),
                    thought="No PostgreSQL student id to propose against.",
                )
            args["student_id"] = student_id
        if step["tool"] == "clinic.notification_draft":
            episode_id = self._resolve_clinic_episode_id(history)
            if episode_id is None:
                return Decision(
                    done=True,
                    answer=self._compose_answer(history),
                    thought=("No notifiable clinic episode; surfacing the "
                             "pattern for human follow-up rather than messaging."),
                )
            args["episode_id"] = episode_id
        if step["tool"] == "portal.sink":
            # M7.0: only stage when the run actually observed a student and
            # their latest absence. Missing evidence is a refusal, never a
            # made-up student or a hardcoded demo date.
            student_id = self._resolve_student_id(history)
            absence_date = self._resolve_absence_date(history)
            if student_id is None or not absence_date:
                return Decision(
                    done=True,
                    thought=("No observed student absence to stage in the "
                             "portal; refusing rather than inventing one."),
                    refusal_code=policy.REFUSAL_NO_EVIDENCE,
                )
            fields = dict(args.get("fields") or {})
            fields.update(attendance_date=absence_date, status="absent",
                          minutes_present=0)
            args["student_id"] = student_id
            args["portal_target"] = args.get("portal_target") or "adek_esis"
            args["fields"] = fields
        if step["tool"] == "substitute.rank" and not args.get("subject_needed"):
            args.setdefault("periods", 1)
        return Decision(
            done=False,
            next={"tool": step["tool"], "args": args,
                  "why": step.get("why", "")},
            thought=f"Next: {step['tool']}.",
        )

    def next_step(self, history: list[dict[str, Any]],
                  budget: dict[str, Any]) -> Decision:
        decision = self._decision_at_cursor(history)
        if not decision.done:
            self._cursor += 1
        return decision


_BROAD_CUES = (
    "brief", "leadership", "overview", "summary", "prepare", "plan",
    "what should we do", "what needs", "next week", "tomorrow",
)


def _is_broad_goal(goal: str) -> bool:
    text = str(goal or "").lower()
    return any(cue in text for cue in _BROAD_CUES)


_BRIEF_CUES = (
    "morning brief", "what needs me", "what changed", "since yesterday",
    "leadership meeting",
)


_WINDOW_MARKERS = (
    "this week", "last week", "next week", "today", "tomorrow", "yesterday",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "since ", "until ", "between ",
)


def _has_explicit_window(goal: str) -> bool:
    text = str(goal or "").lower()
    return any(marker in text for marker in _WINDOW_MARKERS)


def _is_brief_goal(goal: str) -> bool:
    text = str(goal or "").lower()
    return any(cue in text for cue in _BRIEF_CUES)


def _brief_plan() -> list[dict[str, Any]]:
    """Deterministic brief route when the model returns no usable plan."""
    return [_plan_step(1, "overview.brief", {},
                       "Read the school's morning brief and change view.")]


def _broad_coverage_steps() -> list[dict[str, Any]]:
    """Cross-domain read coverage for a leadership brief.

    These are real tools, not a canned answer. The model's own plan is kept;
    this only fills in the domains a one-line plan tends to miss.
    """
    return [
        _plan_step(1, "roster.query", {},
                   "Baseline active student population."),
        _plan_step(2, "risk.scan", {},
                   "Compliance risk flags across the school."),
        _plan_step(3, "attendance.classify", {},
                   "Cohort absence days and escalation stages."),
        _plan_step(4, "clinic.pattern_scan", {"days": 7, "limit": 20},
                   "Repeat visits, outbreak, safeguarding and incomplete episodes."),
        _plan_step(5, "staff.leave.summary", {"window": "next_week"},
                   "Teacher leave and coverage exposure."),
        _plan_step(6, "policy.lookup", {"risk_type": "CHRONIC_ATTENDANCE"},
                   "Governing clause for the attendance risk."),
        _plan_step(7, "roi.estimate",
                   {"unit": "executive_briefing_composed", "quantity": 1},
                   "Time returned by composing the brief."),
    ]


class LLMPlanner:
    """JSON planner over ``llm_client.chat_json`` with deterministic fallback."""

    def __init__(self, llm: Any, deterministic: DeterministicPlanner,
                 timeout_fn: Callable[[], float],
                 permissions: Optional[frozenset[str]] = None,
                 context: str = "",
                 school_id: str = "") -> None:
        self.llm = llm
        self.deterministic = deterministic
        self._timeout_fn = timeout_fn
        self.permissions = frozenset(permissions or ())
        self.context = str(context or "")[:2000]
        # Tenant scope for the central PII choke. Call sites that have a
        # ToolContext pass its school_id; the LLM client does the scrub.
        self.school_id = str(school_id or "")[:64]

    def _catalogue(self) -> list[dict[str, Any]]:
        if not self.permissions:
            return catalogue_for(frozenset(
                {"dashboard", "compliance", "curriculum", "substitutes",
                 "executive", "approvals", "audit", "graph", "clinic",
                 "curriculum"}
            ))
        return catalogue_for(self.permissions)

    def _timeout(self) -> float:
        try:
            return max(0.5, min(20.0, float(self._timeout_fn())))
        except Exception:
            return 1.0

    def _school_id(self, ctx: Any = None) -> str:
        """Tenant scope for the PII choke: the run's context, else the ctor."""
        value = getattr(ctx, "school_id", "") if ctx is not None else ""
        return str(value or self.school_id or "")[:64]

    @staticmethod
    def _accepts_school_id(fn: Any) -> bool:
        try:
            signature = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        return (
            "school_id" in signature.parameters
            or any(param.kind == inspect.Parameter.VAR_KEYWORD
                   for param in signature.parameters.values())
        )

    def _history_text(self, history: list[dict[str, Any]]) -> str:
        lines: list[str] = []
        for item in history[-10:]:
            observation = item.get("observation") or {}
            compact = json.dumps(observation, sort_keys=True, default=str)
            if len(compact) > 900:
                compact = compact[:900] + "…"
            lines.append(
                f"step {item.get('step_no', '?')} | {item.get('tool') or '-'} | "
                f"{item.get('status', '?')} | obs: {compact}"
            )
        return "\n".join(lines) or "none"

    def _prompt(self, goal: str, catalogue: list[dict[str, Any]],
                history: list[dict[str, Any]], budget: dict[str, Any],
                *, first: bool) -> str:
        clean_goal = pii_guard.redact_free_text(goal)[0]
        tools = json.dumps(catalogue, sort_keys=True, default=str)[:5000]
        context_block = (
            f"SCHOOL CONTEXT (orientation only; cite tool evidence):\n"
            f"{self.context}\n" if self.context else ""
        )
        schema = (
            '{"thought": string, "next": {"tool": string, "args": object} | null, '
            '"done": boolean, "answer": string|null, "refusal_code": string|null'
            + (', "plan": [{"step": int, "tool": string, "args": object, '
               '"why": string}]' if first else "")
            + "}"
        )
        return (
            f"GOAL: {clean_goal}\n"
            f"PERMISSIONS: {sorted(self.permissions)}\n"
            f"BUDGET: steps {budget.get('steps_used', 0)}/{budget.get('max_steps')}, "
            f"llm {budget.get('llm_calls', 0)}/{budget.get('max_llm_calls')}, "
            f"deadline in {budget.get('remaining_s', 0):.1f}s\n"
            f"{context_block}"
            f"TOOLS: {tools}\n"
            f"HISTORY:\n{self._history_text(history)}\n\n"
            f"Return STRICT JSON only, schema: {schema}\n"
            "Never name a tool outside the catalogue. Never write; if the goal "
            "needs a change, choose notification.draft or portal.sink. If the "
            "evidence does not support an answer, set done=true with refusal_code "
            "\"NO_EVIDENCE\".\n"
            "PLANNING RULES: a simple factual question may use one tool. A brief, "
            "analysis, 'what should we do', or leadership goal must decompose into "
            "3-8 read steps across the relevant services (roster, risk, attendance, "
            "clinic, staffing, policy, ROI). Do not stop at the first read when the "
            "goal asks for a cross-domain view. If the goal is genuinely ambiguous "
            "(missing grade, date, week, student or scope), do not guess: return "
            "done=true, plan=[], and one concise clarifying question in answer.\n"
            "SERVICE ROUTING: teacher leave or uncovered classes -> "
            "staff.leave.summary and timetable.coverage.summary; morning brief, "
            "what changed or what needs me -> overview.brief; circular, campaign "
            "or \"who would receive\" -> campaigns.preview. Use roster.query only "
            "for student counts and grading.* only for grading goals."
        )

    @staticmethod
    def _fallback(first):
        def _fn() -> dict[str, Any]:
            decision = first
            if decision.plan is not None:
                return {
                    "thought": decision.thought,
                    "plan": decision.plan,
                    "next": decision.next,
                    "done": False,
                }
            return {
                "thought": decision.thought,
                "next": decision.next,
                "done": decision.done,
                "answer": decision.answer,
                "revised_plan": decision.revised_plan,
            }
        return _fn

    def _brief_decision(self, goal: str, catalogue: list[dict[str, Any]],
                        thought: str = "") -> Optional[Decision]:
        """A brief goal always reads the real brief, never a model claim.

        Used when the model returns an empty/unusable plan, a bare unevidenced
        answer, or times out. The tools are real reads; no answer is invented.
        """
        if not _is_brief_goal(goal):
            return None
        allowed = {
            str(tool.get("name"))
            for tool in catalogue
            if isinstance(tool, dict) and tool.get("name")
        }
        if allowed and "overview.brief" not in allowed:
            return None
        candidate = _brief_plan()
        self.deterministic.plan = candidate
        # Next_step advances the cursor when it hands out step 1; advancing it
        # here would make the plan look already complete and refuse.
        self.deterministic._cursor = 0
        return Decision(
            done=False,
            next={"tool": candidate[0]["tool"],
                  "args": dict(candidate[0]["args"]),
                  "why": candidate[0]["why"]},
            thought=thought[:500],
            plan=candidate,
            llm_calls=1,
        )

    def first_plan(self, goal: str, catalogue: list[dict[str, Any]],
                   ctx: Any = None) -> Decision:
        fallback = self.deterministic.first_plan(goal, catalogue, ctx)
        # A recognised service has a curated, permission-safe route built from
        # its own real reads. Use it and reserve the model for goals no
        # template covers: that is where generalisation actually pays, and it
        # stops a model from drifting to unrelated tools for a simple question.
        if self.deterministic.intent != "unknown" and not fallback.done:
            return fallback
        # An unknown goal is exactly where the LLM router is most useful: the
        # keyword classifier has no plan, but the model can choose from the
        # catalogue. It still returns NO_EVIDENCE if no tool fits.
        if fallback.done and self.deterministic.intent != "unknown":
            return fallback
        # The client scrubs the prompt at the network boundary. Passing the
        # run's school_id makes that scrub roster-aware for this tenant, which
        # is what removes historical student names from the planner prompt.
        school_id = self._school_id(ctx)
        school_kwargs = (
            {"school_id": school_id}
            if school_id and self._accepts_school_id(self.llm.chat_json)
            else {}
        )
        try:
            raw = self.llm.chat_json(
                "You are the MSOE AgentRun planner. Plan read/propose steps only.",
                self._prompt(goal, catalogue, [], {
                    "steps_used": 0, "max_steps": 8,
                    "llm_calls": 0, "max_llm_calls": 6,
                    "remaining_s": self._timeout(),
                }, first=True),
                required_keys=("plan", "next", "done"),
                fallback_fn=self._fallback(fallback),
                task_tier=TASK_POLICY_SYNTHESIS,
                timeout=self._timeout(),
                raise_on_error=True,
                allow_fallback_model=False,
                **school_kwargs,
            )
        except Exception as exc:
            brief = self._brief_decision(
                goal, catalogue,
                "LLM planner failed; reading the real brief.")
            if brief is not None:
                return brief
            raise PlannerTimeout(str(exc)) from exc

        thought = str(raw.get("thought") or "")
        answer = str(raw.get("answer") or "").strip()
        allowed_tools = {
            str(tool.get("name"))
            for tool in catalogue
            if isinstance(tool, dict) and tool.get("name")
        }
        if raw.get("done") and answer:
            clarify = (bool(raw.get("needs_input"))
                       or looks_like_question(answer))
            # A bare unevidenced claim is never an answer. For a brief goal,
            # execute the real brief read; otherwise keep the refusal path.
            if clarify or not _is_brief_goal(goal):
                return Decision(
                    done=True,
                    answer=answer[:1000],
                    thought=thought[:500],
                    clarify=clarify,
                    llm_calls=1,
                )
            brief = self._brief_decision(goal, catalogue, thought)
            if brief is not None:
                return brief

        plan = raw.get("plan")
        if not isinstance(plan, list) or not plan:
            brief = self._brief_decision(goal, catalogue, thought)
            if brief is not None:
                return brief
            fallback.llm_calls = 1
            return fallback
        cleaned: list[dict[str, Any]] = []
        for index, item in enumerate(plan[:8], start=1):
            if not isinstance(item, dict) or not isinstance(item.get("tool"), str):
                continue
            if allowed_tools and item["tool"] not in allowed_tools:
                continue
            cleaned.append({
                "step": int(item.get("step") or index),
                "tool": item["tool"],
                "args": item.get("args") or {},
                "why": str(item.get("why") or "")[:240],
            })
        if not cleaned:
            brief = self._brief_decision(goal, catalogue, thought)
            if brief is not None:
                return brief
            fallback.llm_calls = 1
            return fallback
        present = {str(step.get("tool")) for step in cleaned}
        # overview.brief already reads every brief domain; augmenting it
        # would double the work and exhaust the chat budget.
        if (_is_broad_goal(goal) and len(cleaned) < 3
                and "overview.brief" not in present):
            for step in _broad_coverage_steps():
                if step["tool"] in present:
                    continue
                if allowed_tools and step["tool"] not in allowed_tools:
                    continue
                cleaned.append(step)
                present.add(step["tool"])
            for index, step in enumerate(cleaned[:8], start=1):
                step["step"] = index
            cleaned = cleaned[:8]
        self.deterministic.plan = cleaned
        self.deterministic._cursor = 0
        return Decision(
            done=False,
            next={"tool": cleaned[0]["tool"], "args": cleaned[0]["args"],
                  "why": cleaned[0].get("why", "")},
            thought=str(raw.get("thought") or "")[:500],
            plan=cleaned,
            llm_calls=1,
        )

    def next_step(self, history: list[dict[str, Any]],
                  budget: dict[str, Any]) -> Decision:
        """Execute the LLM plan deterministically, then synthesize its evidence.

        The model plans once. Re-asking it after every tool call was slow,
        expensive and let it stop after the first step. The audited loop now
        executes the complete plan; the answer is composed from every executed
        observation's summary. A future verifier can re-plan explicitly.
        """
        decision = self.deterministic._decision_at_cursor(history)
        if not decision.done:
            self.deterministic._cursor += 1
        return decision
