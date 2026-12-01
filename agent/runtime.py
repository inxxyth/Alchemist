"""AgentRun loop — plan, act, observe, verify, revise, propose (M3)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Optional

from . import policy, trace
from .context import build_school_context, render_context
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


class AgentRuntime:
    def __init__(self, *, services: AgentServices, school_id: str,
                 actor: str, role: str, permissions: frozenset[str],
                 max_steps: int = 8, max_llm_calls: int = 6,
                 deadline_s: float = 45.0,
                 planner: Any = None,
                 cancel_event: Any = None,
                 allowed_tools: Optional[frozenset[str]] = None,
                 allow_unknown_intent: bool = False) -> None:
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
                     intent: str, version: int, llm_calls_inc: int = 0,
                     why: str = "") -> None:
        safe_plan = policy.scrub_plan(plan)
        trace.record_plan(run_id, safe_plan, intent=intent, plan_version=version,
                          llm_calls_inc=llm_calls_inc)
        self._record(
            run_id, "PLAN",
            observation={"plan": safe_plan, "plan_version": version,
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
            run_id, det.plan, intent, version=2,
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
        use_llm = (self._planner_override is None
                   and getattr(self.services.llm, "has_api_key", False))

        if intent == "unknown" and not use_llm and not self.allow_unknown_intent:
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
        if use_llm and self._planner_override is None:
            try:
                context_text = render_context(build_school_context(
                    services=self.services, school_id=self.school_id,
                    permissions=self.permissions))
            except Exception:  # noqa: BLE001 - context is optional orientation
                context_text = ""
        planner: Any = self._planner_override or (
            LLMPlanner(self.services.llm, det,
                       lambda: self.deadline_at - time.monotonic(),
                       permissions=self.permissions,
                       context=context_text)
            if use_llm else det
        )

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
            except PlannerTimeout:
                llm_calls += 1
                trace.add_llm_calls(run_id, 1)
                planner = det
                first = det.first_plan(goal, self._catalogue())
                first_why = ("LLM planner timeout at first plan; "
                             "deterministic planner active")
            if first.llm_calls:
                llm_calls += first.llm_calls
                trace.add_llm_calls(run_id, first.llm_calls)

            if first.done and not first.plan:
                if first.answer and (first.clarify
                                     or looks_like_question(first.answer)):
                    self._record(run_id, "PLAN", observation={
                        "needs_input": True,
                        "question": first.answer,
                        "reason": first.thought,
                    }, status="EXECUTED")
                    return trace.clarify(run_id, first.answer)
                self._record(run_id, "PLAN", observation={
                    "refused_before_tools": True,
                    "reason": first.thought,
                }, status="REFUSED", error_code=policy.REFUSAL_NO_EVIDENCE)
                return trace.refuse(
                    run_id, policy.REFUSAL_NO_EVIDENCE,
                    "The planner produced no executable step.",
                )
            plan = list(first.plan or [])
            plan_version = 1
            self._record_plan(run_id, plan, intent, plan_version,
                              why=first_why or first.thought)

            history: list[dict[str, Any]] = []
            seen_calls: set[tuple[str, str]] = set()
            tool_calls = 0
            consecutive_failures = 0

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
                except PlannerTimeout:
                    llm_calls += 1
                    trace.add_llm_calls(run_id, 1)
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

                if decision.done:
                    if decision.refusal_code:
                        code = (decision.refusal_code
                                if decision.refusal_code in policy.REFUSAL_CODES
                                else policy.REFUSAL_NO_EVIDENCE)
                        return trace.refuse(run_id, code, decision.thought or code)
                    if tool_calls == 0:
                        if decision.answer and (
                                decision.clarify
                                or looks_like_question(decision.answer)):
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
                    return trace.succeed(run_id, answer, intent=intent)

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
                    self._record(
                        run_id, "ACT", tool=tool_name, args=args,
                        args_digest=policy.canonical_args_digest(args),
                        status="REJECTED",
                        error_code=policy.REFUSAL_TOOL_UNKNOWN,
                        error_detail=call.get("why") or "unknown tool",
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
                    self._record(
                        run_id, "ACT", tool=tool_name, args=args,
                        args_digest=policy.canonical_args_digest(args),
                        status="REJECTED", error_code=code,
                        error_detail=reason or "",
                    )
                    return trace.refuse(run_id, code or policy.REFUSAL_ARGS_INVALID,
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
                    if consecutive_failures >= 2:
                        return trace.refuse(
                            run_id, policy.REFUSAL_TOOL_FAILURE_BUDGET,
                            "Two consecutive tool failures; refusing to keep trying.",
                        )
                    history.append({
                        "step_no": self.step_no, "tool": tool_name,
                        "status": "ERROR", "observation": {},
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
                    # evidence already collected. A first-step miss still
                    # refuses; a later miss is recorded and the plan continues.
                    if (result.refusal_code == policy.REFUSAL_NO_EVIDENCE
                            and any(item.get("evidence") for item in history)):
                        history.append({
                            "step_no": self.step_no, "tool": tool_name,
                            "status": "REFUSED",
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
                    answer = (result.observation or {}).get("summary") or (
                        f"Staged approval {result.approval_id}; nothing sent."
                    )
                    return trace.awaiting_human(
                        run_id, answer, result.approval_id, outbox_id=None,
                    )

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
