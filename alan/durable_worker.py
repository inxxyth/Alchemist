"""Durable Alan goal worker.

This is the long-horizon execution plane, not the existing scheduled brief
worker.  It claims one due goal with a database lease, runs the same AgentRuntime
used by chat, persists the answer and reflects the terminal run state back into
the durable goal.  A process restart can recover an expired lease without
creating a second run on the same thread.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from typing import Any, Callable, Optional

from agent import AgentRuntime, policy, trace
from agent.schema import AgentServices
from llm_client import external_inference_allowed

from tenant_context import school_scoped, tenant_scope

from . import chat_service
from . import goals as goal_service
from .ddl import ensure_schema

WORKER_ID = os.environ.get("MSOE_ALAN_WORKER_ID", "") or (
    f"alan-{uuid.uuid4().hex[:10]}")
DEFAULT_LEASE_SECONDS = max(
    15, int(os.environ.get("MSOE_ALAN_WORKER_LEASE_S", "90")))
DEFAULT_HEARTBEAT_SECONDS = max(
    5, int(os.environ.get("MSOE_ALAN_WORKER_HEARTBEAT_S", "15")))
DEFAULT_WAKE_SECONDS = max(
    30, int(os.environ.get("MSOE_ALAN_WAKE_DEADLINE_S", "300")))
DEFAULT_WORKER_STEPS = max(
    8, int(os.environ.get("MSOE_ALAN_COWORK_MAX_TOOLS", "24")))


class DurableWorker:
    """Lease-based worker over durable goals."""

    def __init__(
        self,
        services_factory: Callable[[], AgentServices],
        *,
        worker_id: Optional[str] = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        heartbeat_seconds: int = DEFAULT_HEARTBEAT_SECONDS,
        executor: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
    ) -> None:
        self.services_factory = services_factory
        self.worker_id = (worker_id or WORKER_ID)[:128]
        self.lease_seconds = max(15, int(lease_seconds))
        self.heartbeat_seconds = max(5, int(heartbeat_seconds))
        self.executor = executor

    # -- lease helpers -----------------------------------------------------

    def _heartbeat_loop(self, school_id: str, goal_id: str,
                        stop: threading.Event, lease_lost: threading.Event) -> None:
        # Phase C2: a fresh thread does not inherit the caller's ContextVar,
        # so set the tenant inside this thread from the claimed goal's
        # school_id. (heartbeat_goal is also @school_scoped in goals.py;
        # nesting the same scope here keeps the contract local to the
        # thread that owns the loop.)
        while not stop.wait(self.heartbeat_seconds):
            try:
                with tenant_scope(school_id):
                    renewed = goal_service.heartbeat_goal(
                        school_id, goal_id, self.worker_id, self.lease_seconds)
            except Exception:
                renewed = False
            if not renewed:
                # A replacement worker may own the goal now. Stop the runtime
                # and let the fenced finalizer discard this worker's result.
                lease_lost.set()
                return

    def recover(self, school_id: Optional[str] = None
                ) -> list[dict[str, Any]]:
        """Recover expired leases and cancel any stranded runs.

        A worker scoped to one school must not clear another tenant's leases.
        ``school_id=None`` recovery runs on the system connection inside
        goals.recover_expired_goals (recovery/claim only); each stranded
        run is then cancelled under that goal's own tenant scope.
        """
        recovered = goal_service.recover_expired_goals(
            self.worker_id, school_id=school_id)
        for goal in recovered:
            run_id = goal.get("active_run_id")
            if run_id:
                try:
                    with tenant_scope(str(goal.get("school_id") or "")):
                        trace.cancel(str(run_id),
                                     "Expired worker lease recovered")
                except Exception:
                    pass
        return recovered

    # -- execution ---------------------------------------------------------

    def _execute_goal(self, goal: dict[str, Any],
                      lease_lost: Optional[threading.Event] = None
                      ) -> dict[str, Any]:
        school_id = str(goal["school_id"])
        goal_id = str(goal["goal_id"])
        identity = goal_service.load_execution_identity(school_id, goal_id)
        if not identity["permissions"]:
            goal_service.sync_from_run(
                school_id=school_id, goal_id=goal_id,
                run_id=goal_id[:24],
                run_status="FAILED",
                refusal_reason="No currently admissible permissions.",
                lease_owner=self.worker_id,
                expected_version=int(goal.get("version") or 0),
            )
            return {
                "run_id": None,
                "status": "FAILED",
                "refusal_reason": "No currently admissible permissions.",
                "_goal_finalized": True,
            }
        prompt_text = str(goal.get("goal_text") or "")
        clarification = str(goal.get("clarification") or "").strip()
        if clarification:
            prompt_text += f"\n\nUser clarification:\n{clarification}"
        services = self.services_factory()
        agentic_live = bool(
            external_inference_allowed()
            and getattr(services.llm, "has_api_key", False)
        )
        run_intent = "agentic" if agentic_live else policy.classify_intent(
            prompt_text)
        resume = trace.load_goal_resume_state(school_id, goal_id)
        thread_id = goal.get("thread_id")
        if not thread_id:
            thread = chat_service.create_thread(
                school_id, identity["actor"],
                title=str(goal.get("goal_text") or "Alan goal")[:200])
            thread_id = thread["thread_id"]
            goal_service.attach_thread(school_id, goal_id, thread_id)

        run_id = uuid.uuid4().hex[:24]
        expected_version = int(goal.get("version") or 0)
        cowork_budget = chat_service._run_budget("cowork")
        try:
            trace.start_run(
                run_id, school_id, identity["actor"], identity["role"],
                prompt_text,
                trace.goal_digest(prompt_text, goal_id),
                run_intent,
                max_steps=DEFAULT_WORKER_STEPS,
                max_llm_calls=cowork_budget.model_calls,
                deadline_s=DEFAULT_WAKE_SECONDS,
                thread_id=thread_id,
                goal_id=goal_id,
            )
            goal_service.attach_run(
                school_id=school_id, goal_id=goal_id, run_id=run_id,
                actor=identity["actor"],
                lease_owner=self.worker_id,
                expected_version=int(goal.get("version") or 0))
            leased_goal = goal_service.require_goal(school_id, goal_id)
            runtime = AgentRuntime(
                services=services,
                school_id=school_id,
                actor=identity["actor"],
                role=identity["role"],
                permissions=identity["permissions"],
                max_steps=DEFAULT_WORKER_STEPS,
                max_llm_calls=cowork_budget.model_calls,
                deadline_s=DEFAULT_WAKE_SECONDS,
                cancel_event=lease_lost,
                # Offline remains a complete deterministic path. A live
                # provider uses the iterative loop; no configured provider
                # leaves the deterministic planner available.
                force_agentic=agentic_live,
                resume_history=resume["history"],
                resume_plan=leased_goal.get("current_plan") or [],
                resume_plan_version=int(
                    leased_goal.get("plan_version") or 1),
                resume_seen_calls=resume["seen_calls"],
                resume_evidence=resume["evidence"],
            )
            run = runtime.run(
                prompt_text, run_id=run_id,
                intent=run_intent)
            # Plan turns legitimately advance the goal row (current_plan and
            # version). Use the version we hold under the lease so the
            # finalization fence is not stale; lease_owner is still checked
            # atomically, so a takeover cannot finalize over the new owner.
            expected_version = int(
                goal_service.require_goal(school_id, goal_id).get("version") or 0)
        except Exception as exc:  # noqa: BLE001 - finalize a failed goal
            current = trace.get_run(run_id) or {}
            if current.get("status") in {"PLANNING", "RUNNING"}:
                try:
                    trace.fail(run_id, f"{type(exc).__name__}: {exc}")
                except Exception:
                    pass
            run = trace.get_run(run_id) or {
                "run_id": run_id, "status": "FAILED",
                "refusal_reason": f"{type(exc).__name__}: {exc}"[:500],
            }
        finally:
            try:
                trace.close_thread_connection()
            except Exception:
                pass

        if lease_lost is not None and lease_lost.is_set():
            return run
        try:
            chat_service._persist_answer(run, thread_id, school_id)
        except Exception:
            # The durable goal still records the terminal state even if the
            # transcript projection fails; the run row remains inspectable.
            pass
        goal_service.sync_from_run(
            school_id=school_id, goal_id=goal_id, run_id=run_id,
            run_status=str(run.get("status") or "FAILED"),
            answer=(str((run.get("outcome") or {}).get("answer") or "")
                    if run.get("status") == "SUCCEEDED" else ""),
            refusal_reason=str(run.get("refusal_reason") or ""),
            refusal_code=str(run.get("refusal_code") or ""),
            evidence_refs=[
                str(item.get("id"))
                for step in run.get("steps") or []
                for item in step.get("evidence") or []
                if isinstance(item, dict) and item.get("id")
            ][:100],
            plan=run.get("plan") if isinstance(run.get("plan"), list) else [],
            plan_version=run.get("plan_version"),
            lease_owner=self.worker_id,
            expected_version=expected_version,
            allow_retry=True,
        )
        run["_goal_finalized"] = True
        return run

    @school_scoped
    def run_once(self, school_id: Optional[str] = None) -> dict[str, Any]:
        """Recover, claim and execute at most one goal."""
        self.recover(school_id)
        goal = goal_service.claim_next_goal(
            self.worker_id, self.lease_seconds, school_id=school_id)
        if goal is None:
            return {"claimed": False, "worker_id": self.worker_id}
        stop = threading.Event()
        lease_lost = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat_loop,
            args=(str(goal["school_id"]), str(goal["goal_id"]), stop,
                  lease_lost),
            name=f"alan-heartbeat-{str(goal['goal_id'])[:8]}",
            daemon=True,
        )
        heartbeat.start()
        finalized = False
        try:
            # Execution runs under the claimed goal's tenant and goals.py
            # query connections are runtime-role + GUC stamped. The
            # claim/recover above is cross-school when school_id is None
            # (system connection, claim only). The heartbeat thread sets
            # its own tenant_scope inside _heartbeat_loop.
            with tenant_scope(str(goal["school_id"])):
                if self.executor is not None:
                    result = self.executor(goal)
                    finalized = True
                else:
                    result = self._execute_goal(goal, lease_lost)
                    finalized = bool(result.get("_goal_finalized"))
            return {
                "claimed": True,
                "worker_id": self.worker_id,
                "goal_id": goal["goal_id"],
                "result": result,
            }
        finally:
            stop.set()
            heartbeat.join(timeout=self.heartbeat_seconds + 1)
            if finalized:
                try:
                    with tenant_scope(str(goal["school_id"])):
                        goal_service.release_goal(
                            str(goal["school_id"]), str(goal["goal_id"]),
                            self.worker_id)
                except Exception:
                    pass
            # A failed finalization deliberately retains the lease. Once it
            # expires, recover() takes over instead of stranding the goal.

    def run_forever(self, school_id: Optional[str] = None,
                    poll_seconds: float = 2.0) -> None:
        while True:
            result = self.run_once(school_id)
            if not result.get("claimed"):
                time.sleep(max(0.2, float(poll_seconds)))


def main() -> None:
    """CLI entry point: ``python -m alan.durable_worker``."""
    ensure_schema()
    from main import _agent_services

    worker = DurableWorker(_agent_services)
    worker.run_forever()


__all__ = ["DurableWorker"]
