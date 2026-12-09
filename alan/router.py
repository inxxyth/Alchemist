"""Alan chat API (Day 2).

Mounted with one ``app.include_router(...)`` call.  The router is a thin HTTP
boundary: identity comes from the authenticated session/middleware state, the
persistence lives in :mod:`alan.chat_service`, and the run is executed by the
existing :class:`agent.runtime.AgentRuntime`.

The plugin and the standalone chat surface use the same endpoints.  There is
no write endpoint, no approval execution and no send: the only side effects are
a thread row, a message row, an audited agent run and an audit event.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

import audit_log

from . import artifact_edit
from . import artifact_registry
from . import artifact_render
from . import artifact_service
from . import attendance_outreach
from . import chat_service
from . import data_health as data_health_service
from . import family_shield
from . import goals as goal_service
from . import grading_moderation
from . import portal_cosign
from . import proactive_worker
from . import sen_binder
from . import sports as sports_service
from . import teacher_studio
from . import templates
from . import timetable as timetable_service
from . import welfare
from . import worker as brief_worker
from .overview import overview as overview_summary
from .constants import (
    EVENT_CHAT,
    PERMISSION_CHAT,
    PERMISSION_COMPLIANCE,
    PERMISSION_SPORTS,
    PERMISSION_TIMETABLE_GENERATE,
    PERMISSION_TIMETABLE_SELF,
)

#: The stream polls persisted rows; a terminal run ends it immediately.
SSE_POLL_S = 0.5
SSE_MAX_S = 120.0

#: A follow-up that clearly refers back to the caught item may inherit the
#: item's domain for the offline planner. An unrelated question ("who won the
#: world cup") must stay unknown and refuse honestly instead of being answered
#: from the event's clinic context.
_EVENT_FOLLOW_UP_RE = re.compile(
    r"\b(?:summarise|summarize|summary|explain|details?|what happened|"
    r"tell me more|this (?:visit|event|message|submission|case|item)|"
    r"the (?:visit|event|message|submission|case|item)|"
    r"what should i do|next steps?|follow[- ]?up)\b",
    re.IGNORECASE,
)


class ThreadCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    mode: str = Field("chat", pattern="^(chat|cowork)$")
    effort: str = Field("high", pattern="^(quick|high|deep)$")
    goal_id: Optional[str] = Field(None, max_length=24)
    # The proactive rail sends the caught item's plain-English description as
    # run context.  It is not persisted as a user message; the durable goal
    # and the transcript keep the principal's own words.
    context: Optional[str] = Field(None, max_length=600)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


class BriefRunRequest(BaseModel):
    force: bool = Field(
        False,
        description="Refresh today's brief in place instead of returning it",
    )


class ProactiveRunRequest(BaseModel):
    workflow: Optional[str] = Field(
        None, max_length=64,
        description="One workflow, or every proactive workflow when omitted",
    )
    force: bool = Field(
        False,
        description="Refresh today's scan in place instead of returning it",
    )


class RepairRequest(BaseModel):
    day_of_week: int = Field(ge=0, le=6)
    absent_teacher_refs: list[str] = Field(min_length=1, max_length=20)
    term: str = Field("TERM-1", max_length=32)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


class ExamSpec(BaseModel):
    subject: str = Field(min_length=1, max_length=64)
    grade_level: int = Field(ge=1, le=12)
    candidates: int = Field(1, ge=1, le=5000)


class RoomSpec(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    capacity: int = Field(0, ge=0, le=5000)


class ExamProposalRequest(BaseModel):
    window_start: date
    window_end: date
    exams: list[ExamSpec] = Field(min_length=1, max_length=40)
    rooms: list[RoomSpec] = Field(min_length=1, max_length=50)
    invigilators: list[str] = Field(min_length=1, max_length=100)
    term: str = Field("TERM-1", max_length=32)
    max_per_day: int = Field(1, ge=1, le=6)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


class ArtifactEditItem(BaseModel):
    find: str = Field(..., min_length=1, max_length=200)
    replace: str = Field("", max_length=500)


class ArtifactEditRequest(BaseModel):
    edits: list[ArtifactEditItem] = Field(..., min_length=1, max_length=10)


class SenBinderRequest(BaseModel):
    grade_level: Optional[int] = Field(None, ge=1, le=12)
    student_id: Optional[int] = None
    reference_date: Optional[date] = None
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


class TeacherStudioRequest(BaseModel):
    """A structured lesson plan.  Every field is supplied, none is invented."""

    title: str = Field(..., min_length=1, max_length=200)
    subject: str = Field("", max_length=128)
    grade: str = Field("", max_length=64)
    curriculum_track: str = Field("British", max_length=32)
    owner: str = Field("", max_length=128)
    objectives: list[str] = Field(default_factory=list)
    prior_knowledge: list[str] = Field(default_factory=list)
    concept: list[str] = Field(default_factory=list)
    example: list[str] = Field(default_factory=list)
    guided_practice: list[str] = Field(default_factory=list)
    independent_practice: list[str] = Field(default_factory=list)
    differentiation: list[str] = Field(default_factory=list)
    assessment: list[Any] = Field(default_factory=list)
    worksheet_questions: list[Any] = Field(default_factory=list)
    homework: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    rubric: Optional[dict[str, Any]] = None
    mark_scheme: Optional[dict[str, Any]] = None
    max_marks: Optional[float] = None
    total_marks: Optional[float] = None
    as_of: Optional[str] = Field(None, max_length=64)
    school_id: Optional[str] = Field(
        None, description="Ignored unless it matches the session tenant",
    )


def _require_permission(request: Request, permission: str,
                        action: str) -> tuple[str, str]:
    """Identity plus one explicit permission.  Denials are audited."""
    school_id, person_id, _role, permissions = _identity(request)
    if permission in permissions:
        return school_id, person_id
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="permission_denied",
        actor=person_id,
        school_id=school_id,
        detail={"required_permission": permission},
    )
    raise HTTPException(
        status_code=403,
        detail=f"Permission '{permission}' is required",
    )


def _identity(request: Request) -> tuple[str, str, str, frozenset[str]]:
    school_id = str(getattr(request.state, "school_id", "") or "")
    person_id = str(getattr(request.state, "person_id", "") or "")
    role = str(getattr(request.state, "role", "") or "service")
    permissions = frozenset(getattr(request.state, "permissions", []) or [])
    if not school_id or not person_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return school_id, person_id, role, permissions


def _reject_body_school(request: Request, school_id: str, person_id: str,
                        requested: Optional[str], action: str) -> None:
    """Mirror ``main._reject_cross_school`` for a client-supplied tenant.

    The body never selects the tenant; this only turns an attempted override
    into an explicit, audited 403 instead of silently ignoring it.
    """
    if requested is None:
        return
    target = str(requested)[:64]
    if target == school_id:
        return
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome="cross_school_denied",
        actor=person_id,
        school_id=school_id,
        detail={"requested_school_id": target},
    )
    raise HTTPException(
        status_code=403,
        detail=f"Cross-school request refused: session is scoped to '{school_id}'",
    )


def _run_view(run: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not run:
        return None
    return {
        "run_id": run.get("run_id"),
        "status": run.get("status"),
        "intent": run.get("intent"),
        "steps_used": run.get("steps_used"),
        "refusal_code": run.get("refusal_code"),
        "refusal_reason": run.get("refusal_reason"),
        "started_at": run.get("started_at"),
        "ended_at": run.get("ended_at"),
    }


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


def build_router(services_factory: Callable[[], Any]) -> APIRouter:
    """Build the chat router around a callable returning ``AgentServices``.

    ``services_factory`` is ``main._agent_services``; injecting it avoids an
    import cycle and keeps ``alan/`` free of a dependency on the API module.
    """
    router = APIRouter(prefix="/api/v1/chat", tags=["alan"])

    @router.post("/threads", status_code=201)
    def create_thread(body: ThreadCreate, request: Request) -> dict[str, Any]:
        school_id, person_id, _role, _permissions = _identity(request)
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/chat/threads")
        thread = chat_service.create_thread(school_id, person_id, body.title)
        audit_log.record(
            EVENT_CHAT, "chat.thread.create", "OK",
            actor=person_id, school_id=school_id,
            detail={"thread_id": thread["thread_id"]},
        )
        return {"status": "OK", "thread": thread}

    @router.get("/threads")
    def list_threads(request: Request, limit: int = 50) -> dict[str, Any]:
        school_id, person_id, _role, _permissions = _identity(request)
        threads = chat_service.list_threads(school_id, person_id, limit)
        return {"status": "OK", "school_id": school_id,
                "count": len(threads), "threads": threads}

    @router.get("/threads/{thread_id}")
    def get_thread(thread_id: str, request: Request) -> dict[str, Any]:
        school_id, person_id, _role, _permissions = _identity(request)
        try:
            thread = chat_service.require_thread(school_id, person_id, thread_id)
        except chat_service.ThreadNotFound as exc:
            raise HTTPException(status_code=404,
                                detail="Thread not found") from exc
        messages = chat_service.list_messages(thread_id, school_id)
        run = chat_service.latest_run(thread_id, school_id)
        if run is not None:
            # Mirror the SSE snapshot: the workspace and the benchmark both
            # need the executed tool names, not just the status.
            run["steps"] = chat_service.run_steps(str(run["run_id"]))
        return {"status": "OK", "thread": thread, "messages": messages,
                "run": run}

    @router.post("/threads/{thread_id}/messages", status_code=202)
    def post_message(thread_id: str, body: MessageCreate,
                     request: Request) -> dict[str, Any]:
        school_id, person_id, role, permissions = _identity(request)
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/chat/threads/{id}/messages")
        try:
            thread = chat_service.require_thread(school_id, person_id, thread_id)
        except chat_service.ThreadNotFound as exc:
            raise HTTPException(status_code=404,
                                detail="Thread not found") from exc

        content = body.content.strip()
        if not content:
            raise HTTPException(status_code=422, detail="Message is empty")

        active = chat_service.active_run(thread_id, school_id)
        if active is not None:
            raise HTTPException(
                status_code=409,
                detail={"code": "RUN_IN_PROGRESS",
                        "run_id": active["run_id"]},
            )

        new_goal = False
        try:
            if body.goal_id:
                goal = goal_service.require_goal(
                    school_id, body.goal_id, actor=person_id)
                if goal.get("thread_id") != thread_id:
                    raise goal_service.GoalNotFound(body.goal_id)
                if goal["status"] in goal_service.TERMINAL_GOAL_STATUSES:
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "GOAL_TERMINAL",
                                "goal_id": goal["goal_id"]},
                    )
                if goal["status"] == "PAUSED":
                    goal = goal_service.resume(school_id, goal["goal_id"],
                                               person_id)
            else:
                goal = goal_service.create_goal(
                    school_id=school_id,
                    actor=person_id,
                    goal_text=content,
                    thread_id=thread_id,
                    mode=body.mode,
                    session_role=role,
                    permissions=permissions,
                    budget={"effort": body.effort},
                )
                new_goal = True
        except goal_service.GoalNotFound as exc:
            raise HTTPException(status_code=404,
                                detail="Goal not found") from exc
        except goal_service.GoalError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        message = chat_service.append_message(
            thread_id, school_id, "user", content)
        title = None
        if (thread.get("title") or "").strip() in ("", chat_service.DEFAULT_TITLE):
            title = chat_service._title_for(content)
        chat_service.touch_thread(thread_id, school_id, title)

        run_goal = content
        if body.context and body.context.strip():
            run_goal = f"{body.context.strip()}\n\n{content}"
        # The keyword route is a guardrail and the offline planner's hint. Route
        # the person's own words first; only a clear reference back to the
        # caught item may borrow the event context ("Summarise the visit").
        # "who won the world cup" must stay unknown and refuse honestly rather
        # than inherit the clinic plan. The context cannot introduce a write:
        # the tool registry and the approval gate are unchanged.
        routed = chat_service.route_message(content)
        if (routed.intent == "unknown"
                and body.context and body.context.strip()
                and _EVENT_FOLLOW_UP_RE.search(content)):
            routed = chat_service.route_message(run_goal)
        # The agent may read and stage text/metadata proposals. The tool
        # registry still enforces each tool's declared permission and effect;
        # no write-effect tool exists, and every propose result stops at the
        # named-human approval gate. Legacy/read-only routes remain limited by
        # ReadOnlyPlanner to READ_TOOLS.
        run_permissions = permissions
        try:
            run_id, run, attached_goal = chat_service.start_run_for_thread(
                thread_id=thread_id,
                school_id=school_id,
                actor=person_id,
                role=role,
                permissions=run_permissions,
                goal=run_goal,
                routed=routed,
                services=services_factory(),
                goal_id=goal["goal_id"],
                mode=body.mode,
                effort=body.effort,
            )
        except chat_service.ActiveRunExists as exc:
            if new_goal:
                try:
                    goal_service.cancel(school_id, goal["goal_id"], person_id)
                except Exception:
                    pass
            raise HTTPException(
                status_code=409,
                detail={"code": "RUN_IN_PROGRESS", "run_id": exc.run_id},
            ) from exc
        except goal_service.GoalError as exc:
            # The goal is attached before the executor thread starts, so this
            # is a rejected precondition, not a run that already completed.
            if new_goal:
                try:
                    goal_service.cancel(school_id, goal["goal_id"], person_id)
                except Exception:
                    pass
            chat_service.cancel_thread(school_id, person_id, thread_id)
            raise HTTPException(
                status_code=409,
                detail={"code": "GOAL_ATTACH_FAILED",
                        "goal_id": goal["goal_id"],
                        "reason": str(exc)[:200]},
            ) from exc
        except Exception:
            if new_goal:
                try:
                    goal_service.cancel(school_id, goal["goal_id"], person_id)
                except Exception:
                    pass
            chat_service.cancel_thread(school_id, person_id, thread_id)
            raise

        goal = attached_goal or goal

        chat_service.attach_message_run(message["message_id"], thread_id,
                                        school_id, run_id)
        audit_log.record(
            EVENT_CHAT, "chat.message", "OK",
            actor=person_id, school_id=school_id,
            detail={"thread_id": thread_id, "run_id": run_id,
                    "goal_id": goal["goal_id"],
                    "intent": routed.intent, "chars": len(content),
                    "context_chars": len(run_goal) - len(content)},
        )
        return {
            "status": "ACCEPTED",
            "thread": chat_service.get_thread(school_id, person_id, thread_id),
            "message": {**message, "run_id": run_id},
            "run": _run_view(run),
            "goal": goal,
        }

    @router.get("/threads/{thread_id}/events")
    def thread_events(thread_id: str, request: Request,
                      after: Optional[str] = None) -> StreamingResponse:
        school_id, person_id, _role, _permissions = _identity(request)
        try:
            chat_service.require_thread(school_id, person_id, thread_id)
        except chat_service.ThreadNotFound as exc:
            raise HTTPException(status_code=404,
                                detail="Thread not found") from exc
        if after is not None:
            try:
                datetime.fromisoformat(after.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail="after must be an ISO timestamp") from exc

        def generate():
            sent: set[str] = set()
            last_signature: Optional[tuple[Any, ...]] = None
            first = True
            started = time.monotonic()
            try:
                while True:
                    snapshot = chat_service.events_snapshot(
                        thread_id, school_id, after)
                    messages = snapshot["messages"]
                    run = snapshot["run"]

                    if first and after is None:
                        yield _sse("reset", {
                            "thread_id": thread_id,
                            "messages": messages,
                            "run": run,
                        })
                        sent.update(m["message_id"] for m in messages)
                    else:
                        for message in messages:
                            if message["message_id"] in sent:
                                continue
                            yield _sse("message", message)
                            sent.add(message["message_id"])

                    # Emit on any progress change, not only on status change:
                    # each executed step updates the plan/step list so the UI
                    # can show "step 3 of 8".
                    signature = None
                    if run is not None:
                        signature = (
                            run.get("status"),
                            run.get("steps_used"),
                            tuple(
                                (step.get("step_no"), step.get("status"),
                                 step.get("tool"))
                                for step in (run.get("steps") or [])
                            ),
                            # A specialist row appears as soon as the child run
                            # starts, so the UI can show parallel activity
                            # before the parent's synthesis step exists.
                            tuple(
                                (child.get("run_id"), child.get("agent_name"),
                                 child.get("status"))
                                for child in (run.get("subagents") or [])
                            ),
                        )
                    if run is not None and signature != last_signature:
                        yield _sse("run", run)
                        last_signature = signature

                    terminal = (
                        run is None
                        or str(run.get("status")) in chat_service.TERMINAL_RUN_STATUSES
                    )
                    answered = run is None or snapshot["answer_message_id"]
                    if terminal and answered:
                        yield _sse("done", {"thread_id": thread_id})
                        return
                    if time.monotonic() - started > SSE_MAX_S:
                        yield _sse("done", {"thread_id": thread_id,
                                            "reason": "TIMEOUT"})
                        return
                    first = False
                    time.sleep(SSE_POLL_S)
            except Exception as exc:  # pragma: no cover - transport failure
                yield _sse("error", {"message": type(exc).__name__})

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/threads/{thread_id}/cancel")
    def cancel_run(thread_id: str, request: Request) -> dict[str, Any]:
        school_id, person_id, _role, _permissions = _identity(request)
        try:
            chat_service.require_thread(school_id, person_id, thread_id)
        except chat_service.ThreadNotFound as exc:
            raise HTTPException(status_code=404,
                                detail="Thread not found") from exc
        result = chat_service.cancel_thread(school_id, person_id, thread_id)
        return {"status": "OK", **result}

    @router.get("/overview")
    def overview(request: Request) -> dict[str, Any]:
        school_id, person_id, _role, _permissions = _identity(request)
        return overview_summary(school_id, person_id=person_id)

    # ALAN-1 Day 4 — the proactive brief.  Both endpoints are read-only: the
    # on-demand run produces a brief and its run row, and stages nothing.
    @router.post("/briefs/run")
    def run_brief(request: Request,
                  body: Optional[BriefRunRequest] = None) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_CHAT, "POST /api/v1/chat/briefs/run")
        result = brief_worker.run_morning_brief(
            school_id, actor=person_id, force=bool(body and body.force))
        return {"status": "OK", "school_id": school_id, **result}

    @router.get("/briefs/latest")
    def latest_brief(request: Request) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/briefs/latest")
        return brief_worker.latest_brief(school_id)

    # Brain v2.1 Phase 5 — proactive scans.  Every endpoint is read-only: a
    # scan produces a payload, a run row and one message, and stages nothing.
    @router.post("/proactive/run")
    def run_proactive(request: Request,
                      body: Optional[ProactiveRunRequest] = None
                      ) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_CHAT, "POST /api/v1/chat/proactive/run")
        workflow = (body.workflow if body else None) or None
        force = bool(body and body.force)
        try:
            if workflow:
                result = proactive_worker.run_workflow(
                    school_id, workflow, actor=person_id, force=force)
                return {"status": "OK", "school_id": school_id, **result}
            results = proactive_worker.run_all(
                school_id, actor=person_id, force=force)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "OK", "school_id": school_id, "results": results}

    @router.get("/proactive/latest")
    def latest_proactive(request: Request,
                         workflow: Optional[str] = None) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/proactive/latest")
        try:
            return proactive_worker.latest_proactive(school_id, workflow)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ALAN-1 Day 5 — the two deterministic case cards. Read-only; no write
    # endpoint, no stage, no send. Both are tenant-scoped from the session.
    @router.get("/welfare/cases")
    def welfare_cases(request: Request) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/welfare/cases")
        return welfare.scan_welfare_cases(school_id)

    # ALAN-1 Day 6 — attendance outreach counts and the family anti-fatigue
    # shield. Both are read-only previews: staging and sending stay behind the
    # human approval path.
    @router.get("/attendance/outreach")
    def attendance_outreach_summary(request: Request,
                                    channel: str = "email") -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/attendance/outreach")
        return attendance_outreach.summary(school_id, channel=channel)

    @router.get("/families/digests")
    def family_digests(request: Request,
                       family_id: Optional[str] = None) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/families/digests")
        return family_shield.preview_digests(school_id, family_id=family_id)

    @router.get("/data-health")
    def data_health(request: Request,
                    grade_level: Optional[int] = None) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/data-health")
        grades = [grade_level] if grade_level is not None else None
        return data_health_service.assess(school_id, grade_levels=grades)

    # ALAN-1 Day 7 — grading moderation counts and the portal co-sign matrix.
    # Both are read-only: no publish, approve, submit or export pack.
    @router.get("/grading/moderation")
    def moderation(request: Request) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/grading/moderation")
        return grading_moderation.summary(school_id)

    @router.get("/sinker/readiness")
    def sinker_readiness(request: Request,
                         portal_target: str = portal_cosign.DEFAULT_PORTAL,
                         drift: Optional[str] = None) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/sinker/readiness")
        try:
            return portal_cosign.readiness(
                school_id, portal_target=portal_target, drift=drift,
                actor=person_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    # ALAN-1 Day 8 — timetable repair, exam proposal and the sports clearance
    # gate. These are deterministic drafts: no slot is written, no entry is
    # updated, no consent is issued and no approval/outbox row is created.
    @router.get("/timetable/self")
    def timetable_self(request: Request, term: Optional[str] = None,
                       day_of_week: Optional[int] = None) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_TIMETABLE_SELF, "GET /api/v1/chat/timetable/self")
        return timetable_service.read_self(
            school_id, teacher_ref=person_id, term=term,
            day_of_week=day_of_week)

    @router.post("/timetable/repair")
    def timetable_repair(body: RepairRequest,
                         request: Request) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_TIMETABLE_GENERATE,
            "POST /api/v1/chat/timetable/repair")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/chat/timetable/repair")
        try:
            return timetable_service.repair(
                school_id, day_of_week=body.day_of_week,
                absent_teacher_refs=body.absent_teacher_refs,
                term=body.term, actor=person_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/timetable/exams/proposal")
    def exam_proposal(body: ExamProposalRequest,
                      request: Request) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_TIMETABLE_GENERATE,
            "POST /api/v1/chat/timetable/exams/proposal")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/chat/timetable/exams/proposal")
        try:
            return timetable_service.exam_proposal(
                school_id,
                window_start=body.window_start,
                window_end=body.window_end,
                exams=[exam.model_dump() for exam in body.exams],
                rooms=[room.model_dump() for room in body.rooms],
                invigilators=body.invigilators,
                term=body.term,
                max_per_day=body.max_per_day,
                actor=person_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/sports/team-sheet")
    def sports_team_sheet(request: Request, event_id: int) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_SPORTS, "GET /api/v1/chat/sports/team-sheet")
        return sports_service.team_sheet(school_id, event_id=event_id)

    # ALAN-1 Day 9 — the SEN binder. The preview is a read; the POST renders
    # DOCX/XLSX/PDF, reopens each file and registers it. No approval/outbox.
    @router.get("/sen/binder")
    def sen_binder_preview(
        request: Request,
        grade_level: Optional[int] = None,
        student_id: Optional[int] = None,
        reference_date: Optional[date] = None,
    ) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_COMPLIANCE, "GET /api/v1/chat/sen/binder")
        try:
            return sen_binder.build_dataset(
                school_id, grade_level=grade_level, student_id=student_id,
                reference_date=reference_date)
        except sen_binder.SenBinderError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": exc.message},
            ) from exc

    @router.post("/sen/binder")
    def sen_binder_render(body: SenBinderRequest,
                          request: Request) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_COMPLIANCE, "POST /api/v1/chat/sen/binder")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/chat/sen/binder")
        try:
            return sen_binder.render_binder(
                school_id, grade_level=body.grade_level,
                student_id=body.student_id,
                reference_date=body.reference_date, actor=person_id)
        except sen_binder.SenBinderError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": exc.message},
            ) from exc

    # ALAN-1 Day 10 — Teacher Studio v1. The render is deterministic over the
    # supplied plan: it writes files and registry rows, and creates no approval,
    # outbox or send. A refusal is audited and returned with its closed code.
    @router.post("/teacher-studio/render")
    def teacher_studio_render(body: TeacherStudioRequest,
                              request: Request) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_CHAT,
            "POST /api/v1/chat/teacher-studio/render")
        _reject_body_school(request, school_id, person_id, body.school_id,
                            "POST /api/v1/chat/teacher-studio/render")
        try:
            return teacher_studio.render_teacher_studio(
                school_id, body.model_dump(), actor=person_id)
        except teacher_studio.TeacherStudioError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": exc.code, "message": exc.message},
            ) from exc

    # The artifact viewer lists the caller's files newest first. The counts are
    # a reopen of each file, not a trust-me value; a stale row is marked
    # unavailable instead of failing the whole list.
    @router.get("/artifacts")
    def artifact_list(request: Request, limit: int = 50) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/artifacts")
        rows = artifact_registry.list_artifacts(school_id, limit)
        items = [artifact_registry.describe(row) for row in rows]
        return {
            "status": "OK",
            "school_id": school_id,
            "count": len(items),
            "artifacts": items,
        }

    @router.get("/artifacts/{artifact_id}")
    def artifact_download(artifact_id: str, request: Request,
                          inline: bool = False) -> FileResponse:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/artifacts/{id}")
        row = artifact_registry.get_artifact(school_id, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if str(row.get("status")) != "READY":
            raise HTTPException(status_code=410, detail="Artifact is not ready")
        try:
            path = artifact_registry.artifact_path(row)
        except artifact_registry.ArtifactRegistryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(
            path,
            media_type=str(row.get("mime_type") or "application/octet-stream"),
            filename=str(row.get("filename") or path.name),
            content_disposition_type="inline" if inline else "attachment",
        )

    @router.get("/artifacts/{artifact_id}/preview")
    def artifact_preview(artifact_id: str, request: Request) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT, "GET /api/v1/chat/artifacts/{id}/preview")
        row = artifact_registry.get_artifact(school_id, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if str(row.get("status")) != "READY":
            raise HTTPException(status_code=410, detail="Artifact is not ready")
        try:
            path = artifact_registry.artifact_path(row)
            detail = artifact_edit.preview(path, str(row.get("kind") or ""))
        except artifact_registry.ArtifactRegistryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except artifact_edit.ArtifactEditError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "status": "OK",
            "school_id": school_id,
            "artifact_id": row.get("artifact_id"),
            "filename": row.get("filename"),
            **detail,
        }

    @router.get("/artifacts/{artifact_id}/render.pdf")
    def artifact_render_pdf(artifact_id: str, request: Request) -> FileResponse:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT,
            "GET /api/v1/chat/artifacts/{id}/render.pdf")
        row = artifact_registry.get_artifact(school_id, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if str(row.get("status")) != "READY":
            raise HTTPException(status_code=410, detail="Artifact is not ready")
        try:
            path = artifact_registry.artifact_path(row)
            rendered = artifact_render.preview_pdf(path, str(row.get("kind") or ""))
        except artifact_registry.ArtifactRegistryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except artifact_render.ArtifactRenderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return FileResponse(
            rendered,
            media_type="application/pdf",
            filename=f"{Path(row.get('filename') or 'artifact').stem}.pdf",
            content_disposition_type="inline",
        )

    @router.get("/artifacts/{artifact_id}/pages")
    def artifact_pages(artifact_id: str, request: Request) -> dict[str, Any]:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT,
            "GET /api/v1/chat/artifacts/{id}/pages")
        row = artifact_registry.get_artifact(school_id, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if str(row.get("status")) != "READY":
            raise HTTPException(status_code=410, detail="Artifact is not ready")
        try:
            path = artifact_registry.artifact_path(row)
            rendered = artifact_render.preview_pages(
                path, str(row.get("kind") or ""))
        except artifact_registry.ArtifactRegistryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except artifact_render.ArtifactRenderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        base = f"/api/v1/chat/artifacts/{artifact_id}/pages"
        return {
            "status": "OK",
            "artifact_id": row.get("artifact_id"),
            "filename": row.get("filename"),
            "kind": row.get("kind"),
            "count": len(rendered),
            "pages": [
                {"page": index, "url": f"{base}/{index}"}
                for index in range(1, len(rendered) + 1)
            ],
        }

    @router.get("/artifacts/{artifact_id}/pages/{page}")
    def artifact_page(artifact_id: str, page: int, request: Request) -> FileResponse:
        school_id, _person_id = _require_permission(
            request, PERMISSION_CHAT,
            "GET /api/v1/chat/artifacts/{id}/pages/{page}")
        row = artifact_registry.get_artifact(school_id, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if str(row.get("status")) != "READY":
            raise HTTPException(status_code=410, detail="Artifact is not ready")
        try:
            path = artifact_registry.artifact_path(row)
            rendered = artifact_render.preview_pages(
                path, str(row.get("kind") or ""))
        except artifact_registry.ArtifactRegistryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except artifact_render.ArtifactRenderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if page < 1 or page > len(rendered):
            raise HTTPException(status_code=404, detail="Page not found")
        return FileResponse(rendered[page - 1], media_type="image/png")

    @router.post("/artifacts/{artifact_id}/edit")
    def artifact_edit_endpoint(artifact_id: str, body: ArtifactEditRequest,
                               request: Request) -> dict[str, Any]:
        school_id, person_id = _require_permission(
            request, PERMISSION_CHAT, "POST /api/v1/chat/artifacts/{id}/edit")
        row = artifact_registry.get_artifact(school_id, artifact_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if str(row.get("status")) != "READY":
            raise HTTPException(status_code=410, detail="Artifact is not ready")
        try:
            path = artifact_registry.artifact_path(row)
            result = artifact_edit.edit_artifact(
                path, str(row.get("kind") or ""),
                [item.model_dump() for item in body.edits])
        except artifact_registry.ArtifactRegistryError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except artifact_edit.ArtifactEditError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        artifact_result = artifact_service.ArtifactResult(
            kind=result["kind"],
            filename=result["filename"],
            path=str(result["path"]),
            mime_type=str(row.get("mime_type") or "application/octet-stream"),
            bytes=int(result["bytes"]),
            sha256=str(result["sha256"]),
            spec_hash=str(row.get("spec_hash") or ""),
            pages=int(result["pages"]),
            slides=int(result["slides"]),
            sheets=int(result["sheets"]),
            has_macros=bool(result["has_macros"]),
            has_external_links=bool(result["has_external_links"]),
            footer=str(result["footer"] or ""),
            template_id=row.get("template_id"),
            template_version=row.get("template_version"),
        )
        new_row = templates.TemplateStore().register_artifact(
            school_id=school_id,
            result=artifact_result,
            created_by=str(person_id or "unknown"),
            thread_id=row.get("thread_id"),
            run_id=row.get("run_id"),
            citations=row.get("citations") or [],
            as_of=row.get("as_of"),
        )
        audit_log.record(
            audit_log.EVENT_SIDE_EFFECT,
            action="artifact.edit",
            outcome="edited",
            actor=str(person_id or "unknown"),
            school_id=school_id,
            detail={
                "source_artifact_id": row.get("artifact_id"),
                "artifact_id": new_row.get("artifact_id"),
                "filename": new_row.get("filename"),
                "replacements": int(result["replacements"]),
            },
        )
        detail = artifact_registry.describe(new_row)
        detail["download_path"] = (
            f"/api/v1/chat/artifacts/{new_row.get('artifact_id')}")
        return {
            "status": "OK",
            "artifact": detail,
            "replacements": int(result["replacements"]),
        }

    return router


__all__ = ["build_router", "BriefRunRequest", "MessageCreate", "ThreadCreate"]
