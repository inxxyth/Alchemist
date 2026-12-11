"""AgentRun loop — plan, act, observe, verify, revise, propose (M3)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Optional

from . import policy, trace
from .agentic_loop import AgenticPlanner, execution_mode
from .context import (
    build_orientation,
    build_school_context,
    render_context,
    render_orientation,
)
from .grounding import verify_result_grounding
from .model_gateway import ModelGateway
from .planner import (
    Decision,
    DeterministicPlanner,
    LLMPlanner,
    PlannerTimeout,
    looks_like_question,
)
from .schema import AgentServices
from .tools import TOOLS, ToolContext, ToolResult, catalogue_for

AWAITING = "AWAITING_HUMAN"


def _digest_plan(plan: list[dict[str, Any]]) -> str:
    return json.dumps(plan or [], sort_keys=True, default=str)


def _summaries(history: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in history:
        summary = (item.get("observation") or {}).get("summary")
        if summary and summary not in parts:
            parts.append(str(summary))
    return " ".join(parts)


def _ordered_union(primary: Any, extra: list[str]) -> list[str]:
    """Merge identifier lists without inventing or dropping a produced id."""
    merged: list[str] = []
    values = primary if isinstance(primary, list) else []
    for value in [*values, *extra]:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            continue
        text = str(value).strip()
        if text and text not in merged:
            merged.append(text)
    return merged


class AgentRuntime:
    def __init__(self, *, services: AgentServices, school_id: str,
                 actor: str, role: str, permissions: frozenset[str],
                 max_steps: int = 8, max_llm_calls: int = 6,
                 deadline_s: float = 45.0,
                 planner: Any = None,
                 cancel_event: Any = None,
                 allowed_tools: Optional[frozenset[str]] = None,
                 allow_unknown_intent: bool = False,
                 force_agentic: bool = False,
                 resume_history: Optional[list[dict[str, Any]]] = None,
                 resume_plan: Optional[list[dict[str, Any]]] = None,
                 resume_plan_version: int = 1,
                 resume_seen_calls: Optional[set[tuple[str, str]]] = None,
                 resume_evidence: Optional[list[dict[str, Any]]] = None
                 ) -> None:
        self.services = services
        self.school_id = school_id
        self.actor = actor
        self.role = role
        self.permissions = permissions
        self.max_steps = max(1, int(max_steps))
        self.max_llm_calls = max(1, int(max_llm_calls))
        self.deadline_s = max(0.1, float(deadline_s))
        self.deadline_at = time.monotonic() + self.deadline_s
        self._planner_override = planner
        #: A ``threading.Event`` owned by the caller (the chat spine).  The loop
        #: checks it between steps so a human cancel stops the run instead of
        #: being reported as a success after the fact.
        self.cancel_event = cancel_event
        #: Optional specialist allowlist. A subagent can only reach the tools
        #: its contract names, even when the caller holds a wider permission.
        self.allowed_tools = (frozenset(allowed_tools)
                              if allowed_tools is not None else None)
        #: A fixed-plan subagent has a curated end state; the keyword router
        #: returning "unknown" is not a reason to refuse its own plan.
        self.allow_unknown_intent = bool(allow_unknown_intent)
        self.force_agentic = bool(force_agentic)
        #: Durable Cowork continuation state, already bounded and tenant-scoped
        #: by trace.load_goal_resume_state(). It is model context, never a new
        #: permission grant.
        self.resume_history = [
            dict(item) for item in (resume_history or [])[:60]
            if isinstance(item, dict)
        ]
        self.resume_plan = [
            dict(item) for item in (resume_plan or [])[:40]
            if isinstance(item, dict)
        ]
        self.resume_plan_version = max(1, int(resume_plan_version or 1))
        self.resume_seen_calls = set(resume_seen_calls or set())
        self.resume_evidence = [
            dict(item) for item in (resume_evidence or [])[:100]
            if isinstance(item, dict)
        ]
        self.step_no = 0

    def _catalogue(self) -> list[dict[str, Any]]:
        tools = catalogue_for(self.permissions)
        if self.allowed_tools is None:
            return tools
        return [tool for tool in tools
                if str(tool.get("name")) in self.allowed_tools]

    def _cancelled(self) -> bool:
        event = self.cancel_event
        return bool(event is not None and event.is_set())

    def _grounded(self, run_id: str, answer: str,
                  result: Optional[dict[str, Any]]) -> tuple[bool, list[str]]:
        """Verify structured claims against this run's persisted evidence."""
        # A missing structured result is not a free pass: the answer text is
        # still checked against this run's evidence. AgenticPlanner always
        # normalises a result, so this is a hardening path for custom planners
        # and resumed runs.
        if result is None:
            result = {}
        run = trace.get_run(run_id) or {}
        steps = run.get("steps") or []
        proposal_ids, artifact_ids = self._production_ids(run_id)
        # Empty catalogues are meaningful: an agentic result that names an
        # artifact or approval this run never produced must be refused. `None`
        # would skip that check, so only the production lists are passed.
        return verify_result_grounding(
            answer=answer,
            result=result,
            steps=steps,
            artifact_ids=artifact_ids,
            proposal_ids=proposal_ids,
            as_of=str(run.get("started_at") or "") or None,
        )

    def _artifact_renderer_available(self) -> bool:
        """Whether this run may render a document from its own evidence.

        Artifact renderers are read effects; the guard exists so the document
        reminder never asks for a tool the run cannot call.
        """
        for name, spec in TOOLS.items():
            if not name.startswith("artifact.") or spec.effect != "read":
                continue
            if name in {"artifacts.list", "artifacts.describe"}:
                continue
            if self.allowed_tools is not None and name not in self.allowed_tools:
                continue
            if spec.permission in self.permissions:
                return True
        return False

    def _production_ids(self, run_id: str) -> tuple[list[str], list[str]]:
        """Proposal and artifact ids this run actually produced.

        Derived from the persisted trace, not from model output: a ``propose``
        step's approval id, an approval evidence entry (multi-proposal tools),
        an artifact observation or an ``artifact:`` evidence id.  This is the
        catalogue the grounding verifier uses and the ids the final result is
        allowed to hand to the UI.
        """
        run = trace.get_run(run_id) or {}
        proposal_ids: list[str] = []
        artifact_ids: list[str] = []

        def add(bucket: list[str], value: Any) -> None:
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                return
            text = str(value).strip()
            if text and text not in bucket:
                bucket.append(text)

        for step in run.get("steps") or []:
            if not isinstance(step, dict):
                continue
            add(proposal_ids, step.get("approval_id"))
            observation = step.get("observation")
            if isinstance(observation, dict):
                add(artifact_ids, observation.get("artifact_id"))
                for key in ("approval_ids", "proposal_ids"):
                    values = observation.get(key)
                    if isinstance(values, list):
                        for value in values:
                            add(proposal_ids, value)
                values = observation.get("artifact_ids")
                if isinstance(values, list):
                    for value in values:
                        add(artifact_ids, value)
            for item in step.get("evidence") or []:
                if not isinstance(item, dict):
                    continue
                identifier = str(item.get("id") or "").strip()
                kind = str(item.get("kind") or "").strip()
                if identifier.startswith("approval:"):
                    add(proposal_ids, identifier.split(":", 1)[1])
                elif identifier.startswith("artifact:"):
                    add(artifact_ids, identifier.split(":", 1)[1])
                if kind == "approval":
                    add(proposal_ids, item.get("action_id")
                        or item.get("approval_id"))
                elif kind == "artifact":
                    add(artifact_ids, item.get("artifact_id"))
        return proposal_ids, artifact_ids

    @staticmethod
    def _merge_production(extra: Optional[dict[str, Any]],
                          proposal_ids: list[str],
                          artifact_ids: list[str]) -> Optional[dict[str, Any]]:
        if not proposal_ids and not artifact_ids:
            return extra if isinstance(extra, dict) else None
        merged = dict(extra) if isinstance(extra, dict) else {}
        if proposal_ids:
            merged["proposal_ids"] = _ordered_union(
                merged.get("proposal_ids"), proposal_ids)
        if artifact_ids:
            merged["artifact_ids"] = _ordered_union(
                merged.get("artifact_ids"), artifact_ids)
        return merged

    def _finish(self, run_id: str, answer: str,
                extra: Optional[dict[str, Any]],
                *, intent: Optional[str] = None) -> dict[str, Any]:
        """Succeed, or stop at the human gate when work was staged.

        A run that staged a proposal is never reported as SUCCEEDED even when
        its synthesis is complete: the approval decision is still outstanding,
        and the UI must show the waiting state.  Nothing has been sent and no
        school record has changed either way.
        """
        proposal_ids, artifact_ids = self._production_ids(run_id)
        merged = self._merge_production(extra, proposal_ids, artifact_ids)
        if proposal_ids:
            return trace.awaiting_human(
                run_id, answer, proposal_ids[0], extra=merged)
        return trace.succeed(run_id, answer, intent=intent, extra=merged)

    # -- persistence helpers ----------------------------------------------

    def _record(self, run_id: str, phase: str, *, tool: Optional[str] = None,
                args: Optional[dict[str, Any]] = None,
                args_digest: Optional[str] = None, status: str = "EXECUTED",
                observation: Optional[dict[str, Any]] = None,
                evidence: Optional[list[dict[str, Any]]] = None,
                error_code: Optional[str] = None,
                error_detail: Optional[str] = None,
                approval_id: Optional[str] = None,
                outbox_id: Optional[int] = None,
                duration_ms: int = 0, llm_calls_inc: int = 0,
                budget_used: Optional[int] = None) -> dict[str, Any]:
        self.step_no += 1
        return trace.record_step(
            run_id=run_id,
            school_id=self.school_id,
            step_no=self.step_no,
            phase=phase,
            tool=tool,
            args=args or {},
            args_digest=args_digest,
            status=status,
            observation=(None if observation is None
                         else policy.cap_observation(observation)),
            evidence=evidence or [],
            error_code=error_code,
            error_detail=error_detail,
            approval_id=approval_id,
            outbox_id=outbox_id,
            duration_ms=duration_ms,
            llm_calls_inc=llm_calls_inc,
            budget_used=budget_used,
        )

    def _record_plan(self, run_id: str, plan: list[dict[str, Any]],
                     intent: str, plan_version: int, llm_calls_inc: int = 0,
                     why: str = "") -> None:
        safe_plan = policy.scrub_plan(plan)
        trace.record_plan(run_id, safe_plan, intent=intent,
                          plan_version=plan_version,
                          llm_calls_inc=llm_calls_inc)
        self._record(
            run_id, "PLAN",
            observation={"plan": safe_plan, "plan_version": plan_version,
                         "why": why or "initial plan"},
            status="EXECUTED",
        )

    def _budget(self, tool_calls: int, llm_calls: int) -> dict[str, Any]:
        return {
            "steps_used": tool_calls,
            "max_steps": self.max_steps,
            "llm_calls": llm_calls,
            "max_llm_calls": self.max_llm_calls,
            "remaining_s": max(0.0, self.deadline_at - time.monotonic()),
        }

    # -- degradation -------------------------------------------------------

    def _degrade(self, run_id: str, goal: str, intent: str,
                 plan: list[dict[str, Any]], tool_calls: int,
                 llm_calls: int) -> DeterministicPlanner:
        """Replace a failed LLM planner with the deterministic shipping path."""
        det = DeterministicPlanner(goal, intent)
        if plan:
            # The LLM already produced a valid plan. If a later planner call
            # fails, execute that plan deterministically instead of throwing
            # the work away (especially for an unknown intent with no template).
            det.plan = [dict(step) for step in plan]
            det._cursor = min(tool_calls, len(det.plan))
        else:
            det.first_plan(goal, self._catalogue())
            # Continue from the work already completed under the old plan.
            det._cursor = min(tool_calls, max(0, len(det.plan) - 1))
        self._record_plan(
            run_id, det.plan, intent, plan_version=2,
            why="LLM planner unavailable or over budget; deterministic planner active",
        )
        return det

    # -- the loop ----------------------------------------------------------

    def run(self, goal: str, *, idempotency_key: Optional[str] = None,
            intent: Optional[str] = None,
            run_id: Optional[str] = None) -> dict[str, Any]:
        intent = intent or policy.classify_intent(goal)
        existing = trace.find_by_key(self.school_id, idempotency_key)
        if existing is not None:
            return existing

        run_id = run_id or uuid.uuid4().hex[:24]
        digest = trace.goal_digest(goal, idempotency_key)
        trace.start_run(
            run_id, self.school_id, self.actor, self.role, goal, digest, intent,
            max_steps=self.max_steps, max_llm_calls=self.max_llm_calls,
            deadline_s=self.deadline_s,
        )
        self.deadline_at = time.monotonic() + self.deadline_s

        # A goal that names another tenant is refused before any tool runs.
        other = policy.referenced_other_school(goal, self.school_id)
        if other is not None:
            self._record(run_id, "PLAN", observation={
                "refused_before_tools": True,
                "reason": f"goal references '{other}'",
            }, status="REFUSED", error_code=policy.REFUSAL_CROSS_SCHOOL_DENIED)
            return trace.refuse(
                run_id, policy.REFUSAL_CROSS_SCHOOL_DENIED,
                f"Goal references another school '{other}'; this run is scoped "
                f"to '{self.school_id}'.",
            )

        llm_calls = 0
        agentic_mode = self.force_agentic or (
            self._planner_override is None
            and execution_mode() == "agentic"
        )
        gateway: Optional[ModelGateway] = None
        if agentic_mode and self._planner_override is None:
            gateway = ModelGateway(
                self.services.llm,
                permissions=self.permissions,
                catalogue=self._catalogue(),
                # ``self.school_id`` is the authenticated tenant this run is
                # scoped to (traces, tools and the cross-school guard all use
                # it), so the egress choke can load that school's roster.
                school_id=self.school_id,
            )
            if not gateway.available():
                if not bool(getattr(self.services.llm, "has_api_key", False)):
                    # A keyless install keeps the complete deterministic path;
                    # MODEL_UNAVAILABLE is for a configured provider that
                    # cannot answer, not for "no provider was chosen".
                    agentic_mode = False
                    gateway = None
                else:
                    self._record(run_id, "PLAN", observation={
                        "refused_before_tools": True,
                        "reason": "agentic mode has no available reasoning model",
                    }, status="REFUSED",
                        error_code=policy.REFUSAL_MODEL_UNAVAILABLE)
                    return trace.refuse(
                        run_id, policy.REFUSAL_MODEL_UNAVAILABLE,
                        "Agentic reasoning is unavailable; the configured "
                        "provider is not available.",
                    )

        use_llm = (not agentic_mode and self._planner_override is None
                   and getattr(self.services.llm, "has_api_key", False))

        if intent == "unknown" and not use_llm and not agentic_mode and not self.allow_unknown_intent:
            self._record(run_id, "PLAN", observation={
                "refused_before_tools": True,
                "reason": "unknown intent and no live planner",
            }, status="REFUSED", error_code=policy.REFUSAL_NO_EVIDENCE)
            return trace.refuse(
                run_id, policy.REFUSAL_NO_EVIDENCE,
                "No admissible evidence source for this goal; refusing before "
                "running an unrelated tool.",
            )
        det = DeterministicPlanner(goal, intent)
        context_text = ""
        if (use_llm or agentic_mode) and self._planner_override is None:
            try:
                if agentic_mode:
                    # Counts from a pre-run snapshot are not this run's
                    # evidence. Orientation is the date only; the agent reads
                    # every school fact through a tool.
                    context_text = render_orientation(build_orientation())
                else:
                    context_text = render_context(build_school_context(
                        services=self.services, school_id=self.school_id,
                        permissions=self.permissions))
            except Exception:  # noqa: BLE001 - context is optional orientation
                context_text = ""
        if gateway is not None:
            gateway.school_context = context_text[:12000]
            initial_plan = None
            if self.resume_plan:
                initial_plan = {
                    "version": self.resume_plan_version,
                    "revision_reason": None,
                    "tasks": self.resume_plan,
                }
            planner: Any = AgenticPlanner(
                goal, gateway, permissions=self.permissions,
                initial_plan=initial_plan,
                initial_history=self.resume_history,
            )
        elif self._planner_override is not None:
            planner = self._planner_override
        elif use_llm:
            planner = LLMPlanner(
                self.services.llm, det,
                lambda: self.deadline_at - time.monotonic(),
                permissions=self.permissions,
                context=context_text)
        else:
            planner = det

        try:
            first_why = ""
            try:
                first = planner.first_plan(
                    goal, self._catalogue(),
                    ToolContext(
                        school_id=self.school_id, actor=self.actor,
                        role=self.role, permissions=self.permissions,
                        run_id=run_id, deadline_at=self.deadline_at,
                        services=self.services, intent=intent,
                    ),
                )
            except PlannerTimeout as exc:
                call_count = max(1, int(getattr(exc, "llm_calls", 1) or 1))
                llm_calls += call_count
                trace.add_llm_calls(run_id, call_count)
                if agentic_mode:
                    refusal = str(getattr(
                        exc, "refusal_code", policy.REFUSAL_MODEL_UNAVAILABLE))
                    if refusal not in {
                            policy.REFUSAL_MODEL_UNAVAILABLE,
                            policy.REFUSAL_MODEL_PROTOCOL}:
                        refusal = policy.REFUSAL_MODEL_UNAVAILABLE
                    self._record(run_id, "PLAN", observation={
                        "refused_before_tools": True,
                        "reason": str(exc)[:500],
                    }, status="REFUSED", error_code=refusal)
                    return trace.refuse(
                        run_id, refusal,
                        "The agent model did not produce a usable plan; "
                        "agentic mode does not silently fall back to a keyword "
                        "planner.",
                    )
                planner = det
                first = det.first_plan(goal, self._catalogue())
                first_why = ("LLM planner timeout at first plan; "
                             "deterministic planner active")
            if first.llm_calls:
                llm_calls += first.llm_calls
                trace.add_llm_calls(run_id, first.llm_calls)

            if first.done:
                if first.plan:
                    self._record_plan(
                        run_id, list(first.plan), intent, plan_version=1,
                        why=first_why or first.thought,
                    )
                if first.refusal_code:
                    code = (first.refusal_code
                            if first.refusal_code in policy.REFUSAL_CODES
                            else policy.REFUSAL_NO_EVIDENCE)
                    self._record(run_id, "PLAN", observation={
                        "refused_before_tools": True,
                        "reason": first.thought,
                    }, status="REFUSED", error_code=code)
                    return trace.refuse(
                        run_id, code, first.thought or code)
                if first.clarify and first.answer:
                    self._record(run_id, "PLAN", observation={
                        "needs_input": True,
                        "question": first.answer,
                        "reason": first.thought,
                    }, status="EXECUTED")
                    return trace.clarify(run_id, first.answer)
                if (first.result is not None
                        and (self.resume_history or self.resume_evidence)):
                    plan = list(first.plan or [])
                    plan_version = self.resume_plan_version
                    self._record_plan(
                        run_id, plan, intent, plan_version,
                        why="Resumed and found the existing evidence sufficient")
                    self._record(
                        run_id, "OBSERVE", tool="goal.resume_checkpoint",
                        observation={
                            "resumed": True,
                            "steps_replayed": len(self.resume_history),
                        },
                        evidence=self.resume_evidence,
                    )
                    if (agentic_mode
                            and not policy.has_domain_evidence(
                                self.resume_history)):
                        return trace.refuse(
                            run_id, policy.REFUSAL_NO_EVIDENCE,
                            "The resumed answer had no admissible evidence.",
                        )
                    grounded, violations = self._grounded(
                        run_id, first.answer, first.result)
                    if not grounded:
                        self._record(
                            run_id, "VERIFY", status="REFUSED",
                            error_code=policy.REFUSAL_NO_EVIDENCE,
                            error_detail="; ".join(violations)[:1000],
                            observation={"verified": False,
                                         "violation_count": len(violations)},
                        )
                        return trace.refuse(
                            run_id, policy.REFUSAL_NO_EVIDENCE,
                            "The resumed synthesis was not supported by the "
                            "evidence it cited.",
                        )
                    return self._finish(
                        run_id, first.answer, first.result, intent=None)
                self._record(run_id, "PLAN", observation={
                    "refused_before_tools": True,
                    "reason": first.thought,
                }, status="REFUSED", error_code=policy.REFUSAL_NO_EVIDENCE)
                return trace.refuse(
                    run_id, policy.REFUSAL_NO_EVIDENCE,
                    "The planner produced no executable step.",
                )
            plan = list(first.plan or [])
            plan_version = (
                self.resume_plan_version if self.resume_plan else 1)
            self._record_plan(run_id, plan, intent, plan_version,
                              why=(first_why or first.thought
                                   or "Resumed from durable checkpoint"))

            history: list[dict[str, Any]] = [
                dict(item) for item in self.resume_history
            ]
            seen_calls: set[tuple[str, str]] = set(self.resume_seen_calls)
            tool_calls = 0
            consecutive_failures = 0
            grounding_repairs = 0
            document_repairs = 0
            if self.resume_history or self.resume_evidence:
                # Mirror durable evidence into the current run so answer
                # verification and the work panel see the same checkpoint.
                self._record(
                    run_id, "OBSERVE", tool="goal.resume_checkpoint",
                    observation={
                        "resumed": True,
                        "steps_replayed": len(self.resume_history),
                        "plan_version": plan_version,
                    },
                    evidence=self.resume_evidence,
                )
            feedback_errors = bool(
                getattr(planner, "supports_tool_feedback", False))

            while tool_calls < self.max_steps:
                if self._cancelled():
                    return trace.cancel(
                        run_id,
                        f"Cancelled by the user before step {tool_calls + 1}",
                    )
                if time.monotonic() >= self.deadline_at:
                    return trace.budget_exceeded(
                        run_id, "DEADLINE",
                        f"Wall-clock budget exhausted before step {tool_calls + 1}",
                    )
                if (agentic_mode
                        and llm_calls >= self.max_llm_calls):
                    return trace.budget_exceeded(
                        run_id, "LLM_CALLS",
                        "The agent used its model-call budget for this wake.",
                    )
                if llm_calls >= self.max_llm_calls and isinstance(planner, LLMPlanner):
                    planner = self._degrade(run_id, goal, intent, plan,
                                            tool_calls, llm_calls)
                try:
                    decision: Decision = planner.next_step(
                        history, self._budget(tool_calls, llm_calls)
                    )
                    if decision.llm_calls:
                        llm_calls += decision.llm_calls
                        trace.add_llm_calls(run_id, decision.llm_calls)
                except PlannerTimeout as exc:
                    call_count = max(1, int(getattr(exc, "llm_calls", 1) or 1))
                    llm_calls += call_count
                    trace.add_llm_calls(run_id, call_count)
                    if agentic_mode:
                        refusal = str(getattr(
                            exc, "refusal_code",
                            policy.REFUSAL_MODEL_UNAVAILABLE))
                        if refusal not in {
                                policy.REFUSAL_MODEL_UNAVAILABLE,
                                policy.REFUSAL_MODEL_PROTOCOL}:
                            refusal = policy.REFUSAL_MODEL_UNAVAILABLE
                        self._record(run_id, "PLAN", observation={
                            "model_error": str(exc)[:500],
                            "steps_preserved": len(history),
                        }, status="REFUSED", error_code=refusal)
                        return trace.refuse(
                            run_id, refusal,
                            "The agent model stopped producing a usable "
                            "decision; completed work remains in the trace.",
                        )
                    planner = self._degrade(run_id, goal, intent, plan,
                                            tool_calls, llm_calls)
                    try:
                        decision = planner.next_step(
                            history, self._budget(tool_calls, llm_calls)
                        )
                    except Exception as exc:
                        return trace.fail(run_id, f"planner failure: {exc}")

                if decision.revised_plan is not None:
                    revised = list(decision.revised_plan or [])
                    if revised and _digest_plan(revised) != _digest_plan(plan):
                        plan = revised
                        plan_version += 1
                        safe_plan = policy.scrub_plan(plan)
                        trace.record_plan(run_id, safe_plan, intent=intent,
                                          plan_version=plan_version)
                        self._record(
                            run_id, "REVISE",
                            observation={"plan_version": plan_version,
                                         "reason": "planner revised the plan",
                                         "plan": safe_plan},
                            status="EXECUTED",
                        )
                elif (decision.plan is not None
                      and _digest_plan(decision.plan) != _digest_plan(plan)):
                    # Task status updates do not create a new plan version, but
                    # the visible plan must still reflect what the model is
                    # currently working on.
                    plan = list(decision.plan or [])
                    trace.record_plan(
                        run_id, policy.scrub_plan(plan), intent=intent,
                        plan_version=plan_version)

                if decision.done:
                    if decision.refusal_code:
                        code = (decision.refusal_code
                                if decision.refusal_code in policy.REFUSAL_CODES
                                else policy.REFUSAL_NO_EVIDENCE)
                        return trace.refuse(run_id, code, decision.thought or code)
                    if decision.clarify and decision.answer:
                        # A clarification can arrive after the model has
                        # already gathered evidence. It remains NEEDS_INPUT;
                        # the completed steps stay in the trace and the same
                        # goal can resume after the answer.
                        self._record(run_id, "PLAN", observation={
                            "needs_input": True,
                            "question": decision.answer,
                            "steps_preserved": tool_calls,
                        }, status="EXECUTED")
                        return trace.clarify(run_id, decision.answer)
                    if tool_calls == 0 and not history:
                        if decision.answer and looks_like_question(decision.answer):
                            self._record(run_id, "PLAN", observation={
                                "needs_input": True,
                                "question": decision.answer,
                            }, status="EXECUTED")
                            return trace.clarify(run_id, decision.answer)
                        return trace.refuse(
                            run_id, policy.REFUSAL_NO_EVIDENCE,
                            "Planner declared done before executing a tool.",
                        )
                    answer = decision.answer or _summaries(history)
                    extra = decision.result if decision.result is not None else None
                    # Agentic evidence is bound to the actual tools executed,
                    # not to a keyword-derived intent. Meta discovery tools
                    # alone are never sufficient evidence for an answer.
                    if agentic_mode and not policy.has_domain_evidence(history):
                        self._record(
                            run_id, "VERIFY", status="REFUSED",
                            error_code=policy.REFUSAL_NO_EVIDENCE,
                            error_detail=(
                                "agentic result had only meta-tool evidence"),
                            observation={"verified": False},
                        )
                        return trace.refuse(
                            run_id, policy.REFUSAL_NO_EVIDENCE,
                            "The final answer was not supported by an executed "
                            "school-data or policy tool.",
                        )
                    if agentic_mode:
                        grounded, violations = self._grounded(
                            run_id, answer, extra)
                        if not grounded:
                            self._record(
                                run_id, "VERIFY", status="REFUSED",
                                error_code=policy.REFUSAL_NO_EVIDENCE,
                                error_detail="; ".join(violations)[:1000],
                                observation={
                                    "verified": False,
                                    "violation_count": len(violations),
                                },
                            )
                            if grounding_repairs < 1:
                                # A rejected synthesis is an observation, not
                                # the end of the investigation. Give the model
                                # exactly one correction turn with the concrete
                                # violations; it may add a source or remove an
                                # unsupported claim. The same verifier runs
                                # again, so this cannot weaken grounding.
                                grounding_repairs += 1
                                advice = (
                                    "The previous final result was rejected by "
                                    "evidence verification: "
                                    + "; ".join(violations[:8])
                                    + ". Findings are facts only. Put "
                                    "operational actions (notify, contact, "
                                    "brief, engage) in recommendations and "
                                    "missing sources in gaps. Never mention a "
                                    "domain (attendance, clinic, family, staff, "
                                    "grading, policy) in a finding unless its "
                                    "cited evidence covers that domain. Cite "
                                    "only exact ids from the EVIDENCE CATALOGUE, "
                                    "and remove dates the cited evidence does "
                                    "not contain. Do not put a timestamp or "
                                    "'as of' phrase in a finding; provenance "
                                    "belongs in the answer. You may call one "
                                    "more tool if a source is missing."
                                )
                                history.append({
                                    "step_no": self.step_no,
                                    "tool": "grounding.verify",
                                    "status": "REJECTED",
                                    "error_code": policy.REFUSAL_NO_EVIDENCE,
                                    "observation": {"summary": advice[:1500]},
                                    "evidence": [],
                                })
                                continue
                            return trace.refuse(
                                run_id, policy.REFUSAL_NO_EVIDENCE,
                                "The synthesis cited evidence that does not "
                                "support its concrete claims.")
                        # A goal that asks for a brief, report or pack is not
                        # complete as prose alone. Give the model exactly one
                        # reminder to render the document from this run's
                        # evidence. Rendering is a read effect, so this cannot
                        # create an unapproved write or a send.
                        if (document_repairs < 1
                                and policy.requests_document(goal)
                                and self._artifact_renderer_available()
                                and llm_calls < self.max_llm_calls
                                and tool_calls + 1 < self.max_steps):
                            _proposals, _artifacts = self._production_ids(run_id)
                            if not _artifacts:
                                document_repairs += 1
                                self._record(
                                    run_id, "VERIFY",
                                    status="REFUSED",
                                    error_code="ARTIFACT_REQUIRED",
                                    error_detail=(
                                        "goal requests a document but the run "
                                        "produced no artifact"),
                                    observation={"verified": False},
                                )
                                history.append({
                                    "step_no": self.step_no,
                                    "tool": "document.verify",
                                    "status": "REJECTED",
                                    "error_code": "ARTIFACT_REQUIRED",
                                    "observation": {"summary": (
                                        "This goal asks for a document "
                                        "(brief, report, pack or deck). Render "
                                        "the matching artifact tool "
                                        "(artifact.pdf, artifact.docx, "
                                        "artifact.pptx or artifact.xlsx) from "
                                        "this run's persisted evidence before "
                                        "finishing, then cite its artifact id. "
                                        "Rendering is a read effect: it never "
                                        "sends, submits or writes a school "
                                        "record.")},
                                    "evidence": [],
                                })
                                continue
                        _proposals, _artifacts = self._production_ids(run_id)
                        if (policy.requests_document(goal) and not _artifacts
                                and isinstance(extra, dict)):
                            # The reminder did not produce a document. Say so
                            # instead of implying a file exists.
                            gaps = extra.get("gaps")
                            gaps = list(gaps) if isinstance(gaps, list) else []
                            note = (
                                "The requested document could not be rendered "
                                "in this run; the answer is text only.")
                            if note not in gaps:
                                gaps.append(note)
                            extra = {**extra, "gaps": gaps}
                    evidence_intent = None if agentic_mode else intent
                    return self._finish(
                        run_id, answer, extra, intent=evidence_intent)

                call = decision.next or {}
                tool_name = str(call.get("tool") or "")
                args = call.get("args") or {}
                if not isinstance(args, dict):
                    args = {}

                if self._cancelled():
                    return trace.cancel(
                        run_id,
                        f"Cancelled by the user before '{tool_name}' executed",
                    )

                if (self.allowed_tools is not None
                        and tool_name not in self.allowed_tools):
                    self._record(
                        run_id, "ACT", tool=tool_name, args=args,
                        args_digest=policy.canonical_args_digest(args),
                        status="REJECTED",
                        error_code=policy.REFUSAL_TOOL_NOT_PERMITTED,
                        error_detail=(
                            "tool is outside this specialist's contract"),
                    )
                    return trace.refuse(
                        run_id, policy.REFUSAL_TOOL_NOT_PERMITTED,
                        f"Tool '{tool_name}' is outside this specialist's "
                        "contract.",
                    )
                spec = TOOLS.get(tool_name)
                if spec is None:
                    tool_calls += 1
                    consecutive_failures += 1
                    self._record(
                        run_id, "ACT", tool=tool_name,
                        args=policy.scrub_args(args),
                        args_digest=policy.canonical_args_digest(args),
                        status="REJECTED",
                        error_code=policy.REFUSAL_TOOL_UNKNOWN,
                        error_detail=call.get("why") or "unknown tool",
                        budget_used=tool_calls,
                    )
                    if feedback_errors and consecutive_failures < 3:
                        history.append({
                            "step_no": self.step_no, "tool": tool_name,
                            "status": "REJECTED",
                            "error_code": policy.REFUSAL_TOOL_UNKNOWN,
                            "observation": {
                                "summary": f"Unknown tool '{tool_name}'."},
                            "evidence": [],
                        })
                        continue
                    if feedback_errors:
                        return trace.refuse(
                            run_id, policy.REFUSAL_TOOL_FAILURE_BUDGET,
                            "Three consecutive rejected tool proposals.",
                        )
                    return trace.refuse(
                        run_id, policy.REFUSAL_TOOL_UNKNOWN,
                        f"Unknown tool '{tool_name}'",
                    )
                try:
                    admitted, code, reason = policy.validate_step_proposal(
                        tool_name, args, TOOLS, self.permissions, seen_calls
                    )
                except policy.AgentGuardrailError:
                    self._record(
                        run_id, "ACT", tool=tool_name, args=args,
                        args_digest=policy.canonical_args_digest(args),
                        status="REJECTED", error_code="WRITE_EFFECT_BLOCKED",
                        error_detail="effect='write' is unreachable from the loop",
                    )
                    raise
                if not admitted:
                    tool_calls += 1
                    consecutive_failures += 1
                    self._record(
                        run_id, "ACT", tool=tool_name,
                        args=policy.scrub_args(args),
                        args_digest=policy.canonical_args_digest(args),
                        status="REJECTED", error_code=code,
                        error_detail=reason or "",
                        budget_used=tool_calls,
                    )
                    rejection_code = code or policy.REFUSAL_ARGS_INVALID
                    if feedback_errors and consecutive_failures < 3:
                        history.append({
                            "step_no": self.step_no, "tool": tool_name,
                            "status": "REJECTED",
                            "error_code": rejection_code,
                            "observation": {
                                "summary": reason or "Tool proposal rejected."},
                            "evidence": [],
                        })
                        continue
                    if feedback_errors:
                        return trace.refuse(
                            run_id, policy.REFUSAL_TOOL_FAILURE_BUDGET,
                            "Three consecutive rejected tool proposals.",
                        )
                    return trace.refuse(run_id, rejection_code,
                                        reason or "step rejected")

                digest_args = policy.canonical_args_digest(args)
                seen_calls.add((tool_name, digest_args))
                ctx = ToolContext(
                    school_id=self.school_id, actor=self.actor, role=self.role,
                    permissions=self.permissions, run_id=run_id,
                    deadline_at=self.deadline_at, services=self.services,
                    intent=intent,
                )
                started = time.perf_counter()
                try:
                    result: ToolResult = spec.handler(ctx, args)
                except Exception as exc:
                    duration = int((time.perf_counter() - started) * 1000)
                    tool_calls += 1
                    consecutive_failures += 1
                    self._record(
                        run_id, "ACT", tool=tool_name,
                        args=policy.scrub_args(args, spec.redact_args),
                        args_digest=digest_args, status="ERROR",
                        error_code="TOOL_ERROR",
                        error_detail=f"{type(exc).__name__}: {exc}"[:400],
                        duration_ms=duration, budget_used=tool_calls,
                    )
                    failure_limit = 3 if feedback_errors else 2
                    if consecutive_failures >= failure_limit:
                        return trace.refuse(
                            run_id, policy.REFUSAL_TOOL_FAILURE_BUDGET,
                            f"{failure_limit} consecutive tool failures; "
                            "refusing to keep trying.",
                        )
                    history.append({
                        "step_no": self.step_no, "tool": tool_name,
                        "status": "ERROR",
                        "error_code": "TOOL_ERROR",
                        "observation": {
                            "summary": "The tool failed before returning "
                                       "school data."},
                        "evidence": [],
                    })
                    continue

                duration = int((time.perf_counter() - started) * 1000)
                tool_calls += 1
                consecutive_failures = 0
                status = "REFUSED" if result.refusal_code else "EXECUTED"
                self._record(
                    run_id, "ACT", tool=tool_name,
                    args=policy.scrub_args(args, spec.redact_args),
                    args_digest=digest_args, status=status,
                    observation=result.observation, evidence=result.evidence,
                    error_code=result.refusal_code,
                    error_detail=result.refusal_reason or None,
                    approval_id=result.approval_id, outbox_id=result.outbox_id,
                    duration_ms=duration, llm_calls_inc=result.llm_calls,
                    budget_used=tool_calls,
                )
                llm_calls += result.llm_calls
                history.append({
                    "step_no": self.step_no, "tool": tool_name,
                    "status": status, "observation": result.observation,
                    "evidence": result.evidence,
                })

                if result.refusal_code:
                    # A tool that needs a missing scope (for example "which
                    # teacher is out?") is a clarification, not a crash and not
                    # a bare refusal. NEEDS_INPUT is a run status, not a closed
                    # refusal code, so it is handled before trace.refuse.
                    if result.refusal_code == "NEEDS_INPUT":
                        return trace.clarify(
                            run_id,
                            result.refusal_reason
                            or "One more detail is needed to continue.",
                        )
                    # Evidence policy 2.0: in a multi-step plan, a missing
                    # category is a partial gap, not a reason to throw away
                    # evidence already collected. The agentic planner may try
                    # another admissible source; the legacy planner keeps its
                    # first-step refusal behavior.
                    if (result.refusal_code == policy.REFUSAL_NO_EVIDENCE
                            and (feedback_errors
                                 or any(item.get("evidence")
                                        for item in history))):
                        history.append({
                            "step_no": self.step_no, "tool": tool_name,
                            "status": "REFUSED",
                            "error_code": result.refusal_code,
                            "observation": result.observation,
                            "evidence": [],
                        })
                        continue
                    return trace.refuse(run_id, result.refusal_code,
                                        result.refusal_reason or result.refusal_code)

                self._record(
                    run_id, "OBSERVE", tool=tool_name,
                    args=policy.scrub_args(args, spec.redact_args),
                    args_digest=digest_args,
                    observation=result.observation, evidence=result.evidence,
                )
                if policy.detect_contradiction(
                    [{"observation": result.observation,
                      "evidence": result.evidence}]
                ):
                    self._record(
                        run_id, "VERIFY", tool=tool_name,
                        args=policy.scrub_args(args, spec.redact_args),
                        args_digest=digest_args, status="REFUSED",
                        error_code=policy.REFUSAL_EVIDENCE_CONTRADICTED,
                        observation=result.observation,
                    )
                    return trace.refuse(
                        run_id, policy.REFUSAL_EVIDENCE_CONTRADICTED,
                        "Observation contradicts a prior verified claim.",
                    )
                self._record(
                    run_id, "VERIFY", tool=tool_name,
                    args=policy.scrub_args(args, spec.redact_args),
                    args_digest=digest_args, status="EXECUTED",
                    observation={
                        "verified": True,
                        "evidence_count": len(result.evidence),
                        "evidence_kinds": sorted(
                            {e.get("kind") for e in result.evidence if e.get("kind")}
                        ),
                    },
                    evidence=result.evidence,
                )

                if spec.effect == "propose":
                    self._record(
                        run_id, "PROPOSE", tool=tool_name,
                        args=policy.scrub_args(args, spec.redact_args),
                        args_digest=digest_args, status="PROPOSED",
                        observation=result.observation, evidence=result.evidence,
                        approval_id=result.approval_id,
                        outbox_id=result.outbox_id,
                    )
                    # A proposal is a handoff, not necessarily the end of the
                    # investigation. The planner may still need to render an
                    # artifact or finish its synthesis; the terminal status is
                    # decided from the trace in ``_finish``. This never sends,
                    # executes or mutates a school record.
                    continue

            return trace.budget_exceeded(
                run_id, "STEPS",
                f"Tool budget exhausted after {tool_calls} execution(s)",
            )
        except policy.AgentGuardrailError as exc:
            trace.fail(run_id, f"AgentGuardrailError: {exc}")
            raise
        except Exception as exc:
            trace.fail(run_id, f"{type(exc).__name__}: {exc}")
            raise


def run_agent(goal: str, *, school_id: str, services: AgentServices,
              actor: str = "service", role: str = "service",
              permissions: Optional[frozenset[str]] = None,
              idempotency_key: Optional[str] = None,
              max_steps: int = 8, max_llm_calls: int = 6,
              deadline_s: float = 45.0, intent: Optional[str] = None,
              planner: Any = None) -> dict[str, Any]:
    """Public entry point used by ``POST /api/v1/agent/run``."""
    runtime = AgentRuntime(
        services=services, school_id=school_id, actor=actor, role=role,
        permissions=frozenset(permissions or ()), max_steps=max_steps,
        max_llm_calls=max_llm_calls, deadline_s=deadline_s, planner=planner,
    )
    try:
        return runtime.run(goal, idempotency_key=idempotency_key, intent=intent)
    finally:
        trace.close_thread_connection()
