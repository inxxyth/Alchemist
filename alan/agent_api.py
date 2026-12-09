"""Read/propose API for durable Alan goals.

The routes are a thin authenticated boundary over :mod:`alan.goals`.  They do
not execute a school write, stage an approval or send anything.  Goal pause,
resume and cancel change only Alan workspace state and are audited.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import audit_log
from agent import trace
from agent.agentic_loop import execution_mode

from . import caught
from . import goals
from .constants import EVENT_CHAT, PERMISSION_CHAT
from .router import _identity, _require_permission

SSE_POLL_S = 0.5
SSE_MAX_S = 120.0


class GoalAnswer(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


def _model_status(services: Any) -> dict[str, Any]:
    llm = getattr(services, "llm", None)
    external = bool(getattr(llm, "external_allowed", False))
    has_key = bool(getattr(llm, "has_api_key", False))
    return {
        "execution_mode": execution_mode(),
        "model_available": bool(llm is not None and external and has_key),
        "provider_class": type(llm).__name__ if llm is not None else None,
    }


def _worker_status() -> dict[str, Any]:
    configured = os.environ.get(
        "MSOE_ALAN_DURABLE_WORKER", "off").lower() in {
            "on", "1", "true", "yes",
        }
    event_configured = os.environ.get(
        "MSOE_ALAN_EVENT_WORKER", "off").lower() in {
            "on", "1", "true", "yes",
        }
    # Configuration is not liveness. This endpoint runs inside the API
    # process; it has no heartbeat from the worker threads, so it reports the
    # honest deployment state instead of claiming RUNNING.
    return {
        "configured": configured,
        "status": "CONFIGURED" if configured else "NOT_STARTED",
        "event_worker": {
            "configured": event_configured,
            "status": "CONFIGURED" if event_configured else "NOT_STARTED",
        },
        "detail": (
            "Durable goal and event workers are enabled at boot; check the "
            "worker log or lease activity for liveness."
            if configured and event_configured else
            "Set MSOE_ALAN_DURABLE_WORKER=on and "
            "MSOE_ALAN_EVENT_WORKER=on, or run the worker modules."
        ),
    }


def _not_found(goal_id: str) -> HTTPException:
    # The same response for another tenant and a missing id: goal existence is
    # not leaked to a caller from a different school.
    return HTTPException(status_code=404, detail=f"Goal '{goal_id}' not found")


def _audit(request: Request, action: str, outcome: str, *,
           goal_id: str) -> None:
    school_id, actor, _role, _permissions = _identity(request)
    audit_log.record(
        EVENT_CHAT, action=action, outcome=outcome, actor=actor,
        school_id=school_id, detail={"goal_id": goal_id},
    )


def build_router(services_factory: Callable[[], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/v1/agent", tags=["alan-agent"])

    @router.get("/home")
    def agent_home(request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/agent/home")
        payload = goals.home(school_id, actor)
        payload["agent"] = _model_status(services_factory())
        payload["worker"] = _worker_status()
        return payload

    @router.get("/goals")
    def agent_goals(request: Request, status: Optional[str] = None,
                    limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/agent/goals")
        statuses = [part.strip() for part in (status or "").split(",")
                    if part.strip()]
        try:
            rows = goals.list_goals(
                school_id, actor=actor, statuses=statuses, limit=limit)
        except goals.GoalError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "OK", "school_id": school_id,
                "count": len(rows), "goals": rows}

    @router.get("/goals/{goal_id}")
    def agent_goal(goal_id: str, request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/agent/goals/{goal_id}")
        goal = goals.get_goal(school_id, goal_id, actor=actor)
        if goal is None:
            _audit(request, "agent.goal.read", "not_found", goal_id=goal_id)
            raise _not_found(goal_id)
        events = goals.list_events(
            school_id, goal_id, after_seq=0, limit=100, tail=True)
        return {
            "status": "OK",
            "school_id": school_id,
            "goal": goal,
            "latest_run": trace.latest_goal_run(school_id, goal_id),
            "events": events,
        }

    @router.get("/goals/{goal_id}/events")
    def agent_goal_events(goal_id: str, request: Request,
                          after: int = Query(0, ge=0)) -> StreamingResponse:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT,
            "GET /api/v1/agent/goals/{goal_id}/events")
        try:
            goal = goals.require_goal(school_id, goal_id, actor=actor)
        except goals.GoalNotFound as exc:
            _audit(request, "agent.goal.events", "not_found", goal_id=goal_id)
            raise _not_found(goal_id) from exc

        def generate():
            cursor = int(after)
            started = time.monotonic()
            try:
                while True:
                    events = goals.list_events(
                        school_id, goal_id, after_seq=cursor, limit=200)
                    for event in events:
                        cursor = max(cursor, int(event["seq"]))
                        yield _sse("event", event)
                    current = goals.get_goal(school_id, goal_id, actor=actor)
                    if current is None:
                        yield _sse("error", {"code": "GOAL_NOT_FOUND"})
                        return
                    if (current["status"] in goals.TERMINAL_GOAL_STATUSES
                            and not events):
                        yield _sse("done", {"goal_id": goal_id})
                        return
                    if time.monotonic() - started > SSE_MAX_S:
                        yield _sse("done", {"goal_id": goal_id,
                                            "reason": "TIMEOUT"})
                        return
                    time.sleep(SSE_POLL_S)
            except Exception as exc:  # noqa: BLE001 - transport must close
                yield _sse("error", {"message": type(exc).__name__})

        # The initial existence/ownership check above makes the stream an
        # authenticated read before the first byte.
        _ = goal
        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                     "X-Accel-Buffering": "no"},
        )

    @router.post("/goals/{goal_id}/answer")
    def answer_goal(goal_id: str, body: GoalAnswer,
                    request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT,
            "POST /api/v1/agent/goals/{goal_id}/answer")
        try:
            goal = goals.answer_goal(school_id, goal_id, actor, body.content)
        except goals.GoalNotFound as exc:
            _audit(request, "agent.goal.answer", "not_found", goal_id=goal_id)
            raise _not_found(goal_id) from exc
        except goals.GoalError as exc:
            _audit(request, "agent.goal.answer", "rejected", goal_id=goal_id)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _audit(request, "agent.goal.answer", "OK", goal_id=goal_id)
        return {"status": "OK", "goal": goal}

    @router.post("/goals/{goal_id}/pause")
    def pause_goal(goal_id: str, request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT,
            "POST /api/v1/agent/goals/{goal_id}/pause")
        try:
            goal = goals.pause(school_id, goal_id, actor)
        except goals.GoalNotFound as exc:
            _audit(request, "agent.goal.pause", "not_found", goal_id=goal_id)
            raise _not_found(goal_id) from exc
        except goals.GoalError as exc:
            _audit(request, "agent.goal.pause", "rejected", goal_id=goal_id)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _audit(request, "agent.goal.pause", "OK", goal_id=goal_id)
        return {"status": "OK", "goal": goal}

    @router.post("/goals/{goal_id}/resume")
    def resume_goal(goal_id: str, request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT,
            "POST /api/v1/agent/goals/{goal_id}/resume")
        try:
            goal = goals.resume(school_id, goal_id, actor)
        except goals.GoalNotFound as exc:
            _audit(request, "agent.goal.resume", "not_found", goal_id=goal_id)
            raise _not_found(goal_id) from exc
        except goals.GoalError as exc:
            _audit(request, "agent.goal.resume", "rejected", goal_id=goal_id)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _audit(request, "agent.goal.resume", "OK", goal_id=goal_id)
        return {"status": "OK", "goal": goal}

    @router.post("/goals/{goal_id}/cancel")
    def cancel_goal(goal_id: str, request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT,
            "POST /api/v1/agent/goals/{goal_id}/cancel")
        try:
            goal = goals.cancel(school_id, goal_id, actor)
        except goals.GoalNotFound as exc:
            _audit(request, "agent.goal.cancel", "not_found", goal_id=goal_id)
            raise _not_found(goal_id) from exc
        except goals.GoalError as exc:
            _audit(request, "agent.goal.cancel", "rejected", goal_id=goal_id)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _audit(request, "agent.goal.cancel", "OK", goal_id=goal_id)
        return {"status": "OK", "goal": goal}

    @router.get("/pulse")
    def agent_pulse(request: Request,
                    limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        school_id, _actor = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/agent/pulse")
        events = goals.list_pulse(school_id, limit=limit)
        return {"status": "OK", "school_id": school_id,
                "count": len(events), "events": events}

    @router.post("/pulse/{event_id}/thread")
    def caught_thread(event_id: int, request: Request) -> dict[str, Any]:
        """Open the plain-English conversation for one caught item.

        This creates Alan workspace state only: a thread and its first
        assistant message.  It never stages an approval, sends a message or
        writes a school record.
        """
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT,
            "POST /api/v1/agent/pulse/{event_id}/thread")
        try:
            result = caught.open_thread(school_id, actor, event_id)
        except caught.CaughtNotFound as exc:
            _audit(request, "chat.caught.open", "not_found",
                   goal_id=f"event:{event_id}")
            raise HTTPException(
                status_code=404,
                detail="Proactive item not found",
            ) from exc
        audit_log.record(
            EVENT_CHAT, "chat.caught.open", "OK",
            actor=actor, school_id=school_id,
            detail={
                "event_id": int(event_id),
                "thread_id": result["thread"]["thread_id"],
                "created": bool(result["created"]),
            },
        )
        return {
            "status": "OK",
            "school_id": school_id,
            "event": result["event"],
            "thread": result["thread"],
            "messages": result["messages"],
            "created": bool(result["created"]),
        }

    @router.get("/status")
    def agent_status(request: Request) -> dict[str, Any]:
        school_id, actor = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/agent/status")
        payload = goals.home(school_id, actor)
        return {
            "status": "OK",
            "school_id": school_id,
            "agent": _model_status(services_factory()),
            "worker": _worker_status(),
            "active_goals": len(payload["active_goals"]),
            "waiting_goals": len(payload["waiting_goals"]),
            "pulse_count": payload["pulse_count"],
        }

    return router


__all__ = ["build_router"]
