"""Iterative model planner for the existing AgentRun state machine.

``AgentRuntime`` already calls ``next_step(history, budget)`` after every tool
observation and already supports ``revised_plan``.  This module replaces the
plan-once LLM planner for the agentic execution mode: every turn consults the
model with the complete observation history.

The runtime remains responsible for tool admission, tenant scope, budget,
cancellation, evidence verification, trace persistence and proposal terminal
states.
"""

from __future__ import annotations

import os
import time
from typing import Any, Optional

from llm_client import external_inference_allowed

from .model_gateway import ModelGateway, ModelGatewayError, ModelProtocolError
from .planner import Decision, PlannerTimeout
from .result import normalize_final_result


EXECUTION_MODE_ENV = "MSOE_ALAN_EXECUTION_MODE"
_MODES = frozenset({"agentic", "legacy", "deterministic"})


def execution_mode() -> str:
    """Return the configured execution mode.

    Agentic is the product default. The explicit offline profile
    (``MSOE_LLM_EXTERNAL=off``) uses the deterministic compatibility path so
    the offline product remains complete and never reports model absence as
    missing school evidence. ``legacy`` remains available for migration tests.
    """
    raw = os.environ.get(EXECUTION_MODE_ENV, "agentic").strip().lower()
    if raw not in _MODES:
        raw = "agentic"
    if raw == "agentic" and not external_inference_allowed():
        return "deterministic"
    return raw


def _task_plan(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Store the visible task plan without exposing private reasoning."""
    return [
        {
            "step": index,
            "id": task.get("id") or f"task-{index}",
            "title": task.get("title") or "Task",
            "status": task.get("status") or "pending",
            "depends_on": list(task.get("depends_on") or []),
            "why": task.get("title") or "",
        }
        for index, task in enumerate(tasks, start=1)
    ]


class AgenticPlanner:
    """Model-driven planner plugged into ``AgentRuntime``.

    One ``next_step`` call equals one model decision followed by at most one
    tool execution.  The next call sees that execution in ``history``, so the
    model can continue, revise the plan, ask, refuse or synthesize.
    """

    supports_tool_feedback = True
    name = "agentic"

    def __init__(self, goal: str, gateway: ModelGateway, *,
                 permissions: frozenset[str] = frozenset(),
                 initial_plan: Optional[dict[str, Any]] = None,
                 initial_history: Optional[list[dict[str, Any]]] = None
                 ) -> None:
        self.goal = goal
        self.gateway = gateway
        self.permissions = frozenset(permissions)
        self.plan_state: Optional[dict[str, Any]] = (
            dict(initial_plan) if isinstance(initial_plan, dict) else None)
        self._initial_history = list(initial_history or [])
        # AgentRuntime asks first_plan() for the visible plan, then calls
        # next_step() to obtain the first executable action. Cache the first
        # model decision so the model is not charged twice for one turn.
        self._pending: Optional[Decision] = None

    def _decide(self, history: list[dict[str, Any]],
                remaining_s: Optional[float] = None) -> Decision:
        first = self.plan_state is None
        timeout = None
        if remaining_s is not None:
            timeout = max(0.001, float(remaining_s))
        repair = ""
        for item in reversed(history):
            if (item.get("tool") == "grounding.verify"
                    and item.get("status") == "REJECTED"):
                repair = str((item.get("observation") or {}).get("summary")
                             or "")[:1500]
                break
        try:
            turn = self.gateway.decide(
                goal=self.goal,
                history=history,
                plan=self.plan_state,
                timeout=timeout,
                repair=repair,
            )
        except TypeError:
            # Compatibility with a narrow test gateway that predates the
            # timeout/repair keywords; production ModelGateway accepts both.
            turn = self.gateway.decide(
                goal=self.goal,
                history=history,
                plan=self.plan_state,
            )
        except ModelProtocolError as exc:
            timeout = PlannerTimeout(str(exc))
            timeout.refusal_code = "MODEL_PROTOCOL"
            timeout.llm_calls = int(getattr(exc, "llm_calls", 2) or 2)
            raise timeout from exc
        except ModelGatewayError as exc:
            timeout = PlannerTimeout(str(exc))
            timeout.refusal_code = "MODEL_UNAVAILABLE"
            timeout.llm_calls = int(getattr(exc, "llm_calls", 1) or 1)
            raise timeout from exc

        decision = turn.decision
        self.plan_state = dict(decision["plan"])
        plan = _task_plan(self.plan_state.get("tasks") or [])
        action = decision["action"]
        thought = str(decision.get("public_summary") or "")[:500]
        llm_calls = int(turn.llm_calls or 1)
        revised = (
            plan if decision.get("plan_changed") and not first else None
        )

        if action["kind"] == "tool":
            return Decision(
                done=False,
                next={
                    "tool": action["name"],
                    "args": action.get("args") or {},
                    "why": decision.get("public_summary") or "",
                },
                thought=thought,
                plan=plan,
                revised_plan=revised,
                llm_calls=llm_calls,
            )

        if action["kind"] == "ask_user":
            return Decision(
                done=True,
                answer=action["question"],
                thought=thought,
                clarify=True,
                plan=plan,
                revised_plan=revised,
                llm_calls=llm_calls,
            )

        if action["kind"] == "wait":
            # The durable worker supplies real wait states.  Until that adapter
            # is active, a wait is presented as a grounded request for input.
            return Decision(
                done=True,
                answer=action["reason"],
                thought=thought,
                clarify=True,
                plan=plan,
                revised_plan=revised,
                llm_calls=llm_calls,
            )

        if action["kind"] == "refuse":
            return Decision(
                done=True,
                refusal_code=action.get("code"),
                thought=action.get("reason") or thought,
                plan=plan,
                revised_plan=revised,
                llm_calls=llm_calls,
            )

        result = normalize_final_result(action.get("result") or {})
        return Decision(
            done=True,
            answer=result["answer"],
            thought=thought,
            plan=plan,
            revised_plan=revised,
            result=result,
            llm_calls=llm_calls,
        )

    def first_plan(self, goal: str, catalogue: list[dict[str, Any]],
                   ctx: Any = None) -> Decision:
        # ``goal`` is the same text supplied to the constructor. Keeping it in
        # the method signature preserves the runtime's planner protocol.
        remaining = None
        if ctx is not None and getattr(ctx, "deadline_at", None) is not None:
            remaining = max(0.0, float(ctx.deadline_at) - time.monotonic())
        decision = self._decide(self._initial_history, remaining)
        self._pending = decision
        return decision

    def next_step(self, history: list[dict[str, Any]],
                  budget: dict[str, Any]) -> Decision:
        if self._pending is not None:
            decision = self._pending
            self._pending = None
            return decision
        return self._decide(
            history, budget.get("remaining_s") if isinstance(budget, dict) else None)


__all__ = ["AgenticPlanner", "EXECUTION_MODE_ENV", "execution_mode"]
