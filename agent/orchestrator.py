"""Bounded in-process subagents and parallel dispatch (Alan Brain v2.1 Phase 3).

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

The orchestrator is deliberately small and auditable:

* a broad goal is decomposed into at most **three** specialists;
* every specialist has a **fixed, read-only tool plan** and a tool allowlist;
* specialists run **in parallel** under their own child ``agent_runs`` row;
* the parent records ``ROUTE → SUBAGENT* → SYNTHESIS`` and succeeds only with
  the combined, citable evidence.

A specialist cannot call another specialist, cannot plan freely, cannot reach a
propose tool and cannot write: its plan is a tuple of ``read`` tools checked at
construction time, and ``AgentRuntime`` rejects any tool outside the allowlist.
This keeps the human approval gate and the no-invented-facts rule intact while
giving Alan a real workspace of parallel workstreams.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Optional

from . import policy, trace
from .planner import Decision
from .runtime import AgentRuntime
from .tools import TOOLS


@dataclass(frozen=True)
class SubagentSpec:
    name: str
    label: str
    description: str
    tool_names: frozenset[str]
    max_seconds: float = 20.0


@dataclass(frozen=True)
class SubagentTask:
    spec: SubagentSpec
    goal: str
    steps: tuple[dict[str, Any], ...]


def _step(tool: str, args: Optional[dict[str, Any]] = None,
          why: str = "") -> dict[str, Any]:
    return {"tool": tool, "args": dict(args or {}), "why": why}


#: Specialist contracts. The tool names are the real registry entries; the
#: allowlist is the specialist's whole world.
SPECIALISTS: dict[str, SubagentSpec] = {
    "data": SubagentSpec(
        name="data",
        label="Data analyst",
        description="Roster, risk, attendance and ROI baseline.",
        tool_names=frozenset({
            "roster.query", "risk.scan", "attendance.classify",
            "policy.lookup", "policy.search", "graph.evidence_path",
            "roi.summary", "overview.brief",
        }),
    ),
    "clinic": SubagentSpec(
        name="clinic",
        label="Clinic",
        description="Clinic visits, patterns and coded episodes.",
        tool_names=frozenset({
            "clinic.visits.summary", "clinic.pattern_scan", "clinic.timeline",
            "clinic.medication_check", "clinic.evidence_pack",
            "policy.lookup", "policy.search",
        }),
    ),
    "ops": SubagentSpec(
        name="ops",
        label="Operations",
        description="Staff leave, timetable coverage and cover candidates.",
        tool_names=frozenset({
            "staff.leave.summary", "timetable.coverage.summary",
            "timetable.repair", "substitute.rank", "sports.entries",
        }),
    ),
    "compliance": SubagentSpec(
        name="compliance",
        label="Compliance",
        description="Risk flags, policy evidence and SEN gaps.",
        tool_names=frozenset({
            "risk.scan", "policy.lookup", "policy.search",
            "graph.evidence_path", "sen.gaps",
        }),
    ),
    "grading": SubagentSpec(
        name="grading",
        label="Grading",
        description="Moderation queue, rubric gaps and analytics.",
        tool_names=frozenset({
            "grading.queue_scan", "grading.submission_summary",
            "grading.rubric_gap_scan", "grading.analytics",
        }),
    ),
    "comms": SubagentSpec(
        name="comms",
        label="Comms",
        description="WhatsApp cluster, Teams draft and campaign preview.",
        tool_names=frozenset({
            "comms.whatsapp", "comms.teams", "campaigns.preview",
        }),
    ),
    "workspace": SubagentSpec(
        name="workspace",
        label="Workspace",
        description="Approvals, audit trail, artifacts and worklog.",
        tool_names=frozenset({
            "approvals.list", "approvals.detail", "audit.recent",
            "artifacts.list", "artifacts.describe", "worklog.summary",
            "roi.summary", "memory.get", "proactive.latest",
        }),
    ),
    "teacher": SubagentSpec(
        name="teacher",
        label="Teacher studio",
        description="Lesson plan and rubric spec.",
        tool_names=frozenset({
            "lesson.plan", "rubric.evaluate", "policy.lookup", "policy.search",
        }),
    ),
}

#: Fixed plans. They are reads only; a plan is rejected at construction if a
#: tool is unknown or has a propose effect.
PLANS: dict[str, tuple[dict[str, Any], ...]] = {
    "data": (
        _step("roster.query", {}, "Baseline active student population."),
        _step("risk.scan", {}, "Attendance/fee/vaccination risk flags."),
        _step("attendance.classify", {}, "Effective absence days and stages."),
        _step("roi.summary", {}, "Recorded minutes returned in the window."),
    ),
    "clinic": (
        _step("clinic.pattern_scan", {"days": 7, "limit": 20},
              "Repeat visits, outbreak, safeguarding and incomplete episodes."),
        _step("clinic.visits.summary", {"window": "this_week"},
              "Distinct visitors and visits this week."),
    ),
    "ops": (
        _step("staff.leave.summary", {"window": "next_week"},
              "Teacher leave days next week."),
        _step("timetable.coverage.summary", {"window": "next_week"},
              "Classes with uncovered periods next week."),
        _step("substitute.rank", {"periods": 1},
              "Available internal cover candidates."),
    ),
    "compliance": (
        _step("risk.scan", {}, "Compliance risk queue."),
        _step("sen.gaps", {}, "IEP and intervention gaps."),
        _step("policy.lookup", {"risk_type": "CHRONIC_ATTENDANCE"},
              "Governing attendance clause."),
    ),
    "grading": (
        _step("grading.queue_scan", {"limit": 20},
              "Submissions awaiting moderation."),
        _step("grading.rubric_gap_scan", {}, "Criteria with weak coverage."),
        _step("grading.analytics", {}, "Distribution and review rate."),
    ),
    "comms": (
        _step("comms.whatsapp", {"mode": "inbox"},
              "Inbound WhatsApp attendance cluster."),
        _step("campaigns.preview", {"audience": "family", "language": "auto"},
              "Recipient, skip, language and curfew preview."),
    ),
    "workspace": (
        _step("approvals.list", {"limit": 20}, "Approvals waiting for a human."),
        _step("worklog.summary", {"limit": 10}, "Runs, steps and artifacts."),
        _step("artifacts.list", {"limit": 20}, "Registered artifacts."),
    ),
    "teacher": (
        _step("lesson.plan", {"topic": "school goal"},
              "Lesson deck and rubric specification."),
    ),
}

#: Priority order when a broad goal names more domains than the three-agent cap.
_PRIORITY: tuple[str, ...] = (
    "data", "clinic", "ops", "compliance", "grading", "comms", "workspace",
    "teacher",
)

_DOMAIN_CUES: dict[str, tuple[str, ...]] = {
    "data": ("attendance", "absence", "absent", "roster", "enrolment",
             "enrollment", "risk", "policy", "graph", "fee", "fees",
             "vaccination", "roi", "student", "students"),
    "clinic": ("clinic", "nurse", "sick", "medical", "flu", "outbreak",
               "allergy", "allergies"),
    "ops": ("staff", "staffing", "teacher", "teachers", "leave", "cover",
            "substitute", "timetable", "period", "sports", "fixture",
            "team sheet"),
    "compliance": ("sen", "iep", "inclusion", "determination", "compliance"),
    "grading": ("grading", "marks", "moderation", "rubric", "assessment",
                "submission"),
    "comms": ("whatsapp", "teams", "channel", "calendar", "parent message",
              "circular", "campaign", "communication"),
    "workspace": ("approval", "approvals", "audit", "artifact", "artifacts",
                  "worklog", "memory"),
    "teacher": ("lesson", "worksheet", "slide", "curriculum"),
}

_BROAD_CUES: tuple[str, ...] = (
    # "leadership" alone is a channel/audience word, not a request for a
    # cross-domain brief: "For the leadership meeting, how many clinic
    # visits?" must stay a focused clinic read.
    "brief", "prepare", "plan", "next week", "tomorrow",
    "what should we do", "overview", "review", "readiness",
)

#: Goals that are already a proposal or an outbound plan. The single-agent
#: curated plan stages the right approval; a read-only specialist must not
#: replace it with a pile of reads.
_STAGING_CUES: tuple[str, ...] = (
    "parent communication plan", "parent outreach plan", "stage the parent",
    "stage a parent", "stage parent", "do not send", "parent emails",
)

MAX_AGENTS = 3
MAX_EVIDENCE = 40


def _has_cue(text: str, cue: str) -> bool:
    return re.search(rf"\b{re.escape(cue)}\b", text,
                     re.IGNORECASE | re.UNICODE) is not None


def _domains_in(goal: str) -> list[str]:
    text = str(goal or "").lower()
    found = [
        name for name, cues in _DOMAIN_CUES.items()
        if any(_has_cue(text, cue) for cue in cues)
    ]
    return [name for name in _PRIORITY if name in found]


def _is_broad(goal: str) -> bool:
    text = str(goal or "").lower()
    return any(_has_cue(text, cue) for cue in _BROAD_CUES)


def _planned_steps(name: str, permissions: frozenset[str]) -> tuple[dict[str, Any], ...]:
    steps = []
    for step in PLANS.get(name, ()):
        spec = TOOLS.get(str(step["tool"]))
        if spec is None or spec.effect != "read":
            continue
        if spec.permission not in permissions:
            continue
        steps.append(dict(step))
    return tuple(steps)


def plan_subagent_tasks(goal: str,
                        permissions: frozenset[str]) -> list[SubagentTask]:
    """Decompose a goal into at most three bounded, read-only specialists.

    A focused single-domain question returns ``[]`` and keeps the existing
    single-agent path. A broad goal with two or more real domains, or a generic
    leadership brief with no domain at all, is dispatched in parallel.
    """
    text = str(goal or "").lower()
    if any(cue in text for cue in _STAGING_CUES):
        return []
    domains = _domains_in(goal)
    broad = _is_broad(goal)
    if broad and (len(domains) >= 2
                  or (not domains
                      and any(_has_cue(text, cue)
                              for cue in ("brief", "leadership", "school")))):
        selected = list(domains)
        if not selected:
            selected = ["data", "clinic", "ops"]
        elif "data" not in selected:
            selected.insert(0, "data")
    elif not broad and len(domains) >= 3:
        selected = list(domains)
    else:
        return []

    ordered = [name for name in _PRIORITY if name in selected]
    tasks: list[SubagentTask] = []
    for name in ordered[:MAX_AGENTS]:
        spec = SPECIALISTS.get(name)
        if spec is None:
            continue
        steps = _planned_steps(name, permissions)
        if not steps:
            continue
        tasks.append(SubagentTask(
            spec=spec,
            goal=f"{spec.label}: {str(goal or '')[:180]}".strip(),
            steps=steps,
        ))
    return tasks if len(tasks) >= 2 else []


def _summaries(history: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in history:
        summary = (item.get("observation") or {}).get("summary")
        if summary and str(summary) not in parts:
            parts.append(str(summary))
    return " ".join(parts)


class FixedPlanPlanner:
    """Execute a curated read-only plan; never invent a step."""

    def __init__(self, steps: tuple[dict[str, Any], ...]) -> None:
        self.steps: list[dict[str, Any]] = []
        for step in steps:
            name = str(step.get("tool") or "")
            spec = TOOLS.get(name)
            if spec is None:
                raise policy.AgentGuardrailError(
                    f"subagent plan names unknown tool '{name}'")
            if spec.effect != "read":
                raise policy.AgentGuardrailError(
                    f"subagent plan names non-read tool '{name}'")
            self.steps.append({
                "tool": name,
                "args": dict(step.get("args") or {}),
                "why": str(step.get("why") or ""),
            })
        self._cursor = 0

    def _plan_payload(self) -> list[dict[str, Any]]:
        return [
            {"step": index, "tool": step["tool"], "args": dict(step["args"]),
             "why": step["why"]}
            for index, step in enumerate(self.steps, start=1)
        ]

    def first_plan(self, goal: str, catalogue: list[dict[str, Any]],
                   ctx: Any = None) -> Decision:
        if not self.steps:
            return Decision(
                done=True, thought="Specialist has no admissible read step.",
                refusal_code=policy.REFUSAL_NO_EVIDENCE,
            )
        return Decision(
            done=False,
            next={"tool": self.steps[0]["tool"],
                  "args": dict(self.steps[0]["args"]),
                  "why": self.steps[0]["why"]},
            thought=f"Specialist plan: {len(self.steps)} read step(s).",
            plan=self._plan_payload(),
        )

    def next_step(self, history: list[dict[str, Any]],
                  budget: dict[str, Any]) -> Decision:
        if self._cursor >= len(self.steps):
            answer = _summaries(history)
            if not answer:
                return Decision(
                    done=True, thought="No executed step produced a summary.",
                    refusal_code=policy.REFUSAL_NO_EVIDENCE,
                )
            return Decision(
                done=True, answer=answer,
                thought="Specialist plan complete; answer composed from evidence.",
            )
        step = self.steps[self._cursor]
        self._cursor += 1
        return Decision(
            done=False,
            next={"tool": step["tool"], "args": dict(step["args"]),
                  "why": step["why"]},
            thought=f"Next: {step['tool']}.",
        )


def _child_evidence(run: dict[str, Any]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    for step in run.get("steps") or []:
        if str(step.get("phase")) != "ACT":
            continue
        if str(step.get("status")) != "EXECUTED":
            continue
        for item in step.get("evidence") or []:
            if isinstance(item, dict) and item.get("kind"):
                evidence.append(item)
    return evidence


def _dedupe_evidence(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= MAX_EVIDENCE:
            break
    return out


def _child_answer(run: dict[str, Any]) -> str:
    outcome = run.get("outcome") or {}
    return str(outcome.get("answer") or outcome.get("question") or "").strip()


def _child_status(run: dict[str, Any]) -> str:
    status = str(run.get("status") or "FAILED")
    if status == "SUCCEEDED":
        return "EXECUTED"
    if status == "REFUSED":
        return "REFUSED"
    if status == "CANCELLED":
        return "SKIPPED"
    if status in {"PLANNING", "RUNNING"}:
        return "ERROR"
    return "ERROR"


class AlanOrchestrator:
    """Parallel specialist dispatch with a synthesis step and child runs."""

    def __init__(self, *, services: Any, school_id: str, actor: str, role: str,
                 permissions: frozenset[str], run_id: str,
                 thread_id: Optional[str] = None, deadline_s: float = 60.0,
                 cancel_event: Any = None) -> None:
        self.services = services
        self.school_id = school_id
        self.actor = actor
        self.role = role
        self.permissions = permissions
        self.run_id = run_id
        self.thread_id = thread_id
        self.deadline_at = time.monotonic() + max(1.0, float(deadline_s))
        self.cancel_event = cancel_event
        self.step_no = 0

    def _cancelled(self) -> bool:
        return bool(self.cancel_event is not None and self.cancel_event.is_set())

    def _record(self, phase: str, tool: str, status: str,
                observation: dict[str, Any],
                evidence: Optional[list[dict[str, Any]]] = None) -> None:
        self.step_no += 1
        trace.record_step(
            run_id=self.run_id,
            school_id=self.school_id,
            step_no=self.step_no,
            phase=phase,
            tool=tool,
            args={},
            args_digest=None,
            status=status,
            observation=policy.cap_observation(observation),
            evidence=evidence or [],
        )

    def _run_child(self, task: SubagentTask) -> dict[str, Any]:
        child_run_id = uuid.uuid4().hex[:24]
        remaining = max(1.0, self.deadline_at - time.monotonic())
        child_deadline = min(float(task.spec.max_seconds), remaining)
        try:
            trace.start_run(
                child_run_id, self.school_id, self.actor, self.role,
                task.goal, trace.goal_digest(task.goal), "unknown",
                max_steps=max(1, len(task.steps) + 1), max_llm_calls=1,
                deadline_s=child_deadline,
                # A child is workspace activity, not a chat turn: only the
                # parent owns the thread, so the one-active-run-per-thread
                # index stays a real guarantee.
                thread_id=None,
                parent_run_id=self.run_id, agent_name=task.spec.name,
            )
            runtime = AgentRuntime(
                services=self.services,
                school_id=self.school_id,
                actor=self.actor,
                role=self.role,
                permissions=self.permissions,
                max_steps=max(1, len(task.steps) + 1),
                max_llm_calls=1,
                deadline_s=child_deadline,
                planner=FixedPlanPlanner(task.steps),
                cancel_event=self.cancel_event,
                allowed_tools=task.spec.tool_names,
                allow_unknown_intent=True,
            )
            run = runtime.run(task.goal, intent="unknown", run_id=child_run_id)
            return {"task": task, "run": run}
        except Exception as exc:  # noqa: BLE001 - one specialist cannot kill the parent
            return {
                "task": task,
                "run": {
                    "run_id": child_run_id, "status": "FAILED",
                    "agent_name": task.spec.name,
                    "outcome": {},
                    "refusal_code": None,
                    "refusal_reason": f"{type(exc).__name__}: {exc}"[:400],
                    "steps": [],
                },
            }

    def run(self, goal: str, *, intent: Optional[str] = None) -> Optional[dict[str, Any]]:
        tasks = plan_subagent_tasks(goal, self.permissions)
        if len(tasks) < 2:
            return None

        if self._cancelled():
            return trace.cancel(self.run_id, "Cancelled before specialist dispatch")

        plan = [
            {"step": index, "tool": f"subagent.{task.spec.name}",
             "args": {"goal": task.goal[:200]},
             "why": task.spec.description}
            for index, task in enumerate(tasks, start=1)
        ]
        trace.record_plan(self.run_id, policy.scrub_plan(plan),
                          intent=intent or "unknown", plan_version=1)
        self._record("ROUTE", "concierge", "EXECUTED", {
            "agents": [task.spec.name for task in tasks],
            "parallel": True,
            "max_agents": MAX_AGENTS,
            "why": "The goal spans independent school domains.",
        })

        with ThreadPoolExecutor(max_workers=min(MAX_AGENTS, len(tasks))) as pool:
            results = list(pool.map(self._run_child, tasks))

        if self._cancelled():
            return trace.cancel(self.run_id, "Cancelled during specialist dispatch")

        combined: list[dict[str, Any]] = []
        summaries: list[dict[str, Any]] = []
        gaps: list[str] = []
        successful = 0
        for result in results:
            task = result["task"]
            run = result.get("run") or {}
            status = _child_status(run)
            answer = _child_answer(run)
            evidence = _child_evidence(run)
            combined.extend(evidence)
            if status == "EXECUTED":
                successful += 1
            else:
                code = run.get("refusal_code") or run.get("status") or "FAILED"
                gaps.append(f"{task.spec.label}: {code}")
            summaries.append({
                "agent": task.spec.name,
                "label": task.spec.label,
                "run_id": run.get("run_id"),
                "status": str(run.get("status") or "FAILED"),
                "steps_used": int(run.get("steps_used") or 0),
                "summary": answer[:600],
                "evidence_count": len(evidence),
            })
            observation = {
                "agent_name": task.spec.name,
                "child_run_id": run.get("run_id"),
                "status": run.get("status"),
                "steps_used": int(run.get("steps_used") or 0),
                "summary": answer[:600],
                "evidence_count": len(evidence),
            }
            if status != "EXECUTED":
                observation["error"] = str(
                    run.get("refusal_reason")
                    or run.get("refusal_code")
                    or run.get("status") or "specialist failed")[:400]
            self._record("SUBAGENT", f"subagent.{task.spec.name}", status,
                         observation)

        combined = _dedupe_evidence(combined)
        if successful == 0 or not combined:
            return trace.refuse(
                self.run_id, policy.REFUSAL_NO_EVIDENCE,
                "No specialist produced citable evidence for this goal.",
            )

        parts = [
            f"{item['label']}: {item['summary']}"
            for item in summaries
            if item["status"] == "SUCCEEDED" and item["summary"]
        ]
        answer = " ".join(parts).strip()
        if gaps:
            answer = (answer + " " if answer else "") + (
                "Gaps: " + "; ".join(gaps) + ".")
        if not answer:
            return trace.refuse(
                self.run_id, policy.REFUSAL_NO_EVIDENCE,
                "The specialists produced evidence but no composable answer.",
            )

        if self._cancelled():
            return trace.cancel(self.run_id, "Cancelled before synthesis")
        if time.monotonic() >= self.deadline_at:
            return trace.budget_exceeded(
                self.run_id, "DEADLINE",
                "The specialist deadline was exhausted before synthesis.",
            )

        self._record("SYNTHESIS", "concierge.synthesis", "EXECUTED", {
            "agents": summaries,
            "gaps": gaps,
            "evidence_count": len(combined),
            "answer": answer[:1000],
        }, evidence=combined)

        return trace.succeed(self.run_id, answer, intent=None)


__all__ = [
    "AlanOrchestrator",
    "FixedPlanPlanner",
    "MAX_AGENTS",
    "PLANS",
    "SPECIALISTS",
    "SubagentSpec",
    "SubagentTask",
    "plan_subagent_tasks",
]
