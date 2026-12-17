#!/usr/bin/env python3
"""Preview API bridge for the enterprise review harness.

Serves the additive enterprise namespace used by the Vite preview:
  GET  /api/enterprise/v1/catalog
  POST /api/enterprise/v1/investigate   {"question": "...", "overrides": {...}}

This is a preview harness process only; Phase 1 production routes live behind
the authenticated app sessions.  The OpenRouter API key is read from the
environment or the repo's .env file and is never logged or returned.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(dotenv_path=ROOT / ".env", override=False)
except Exception:  # pragma: no cover - dotenv is optional in deployment
    pass

import secrets  # noqa: E402
from datetime import timedelta  # noqa: E402

from alan_platform.tenancy import ActorContext, PrivilegeViolation  # noqa: E402
from agent_core.skill_commands import SkillCommandOutcome, SkillCommandService  # noqa: E402
from agent_core.workspace import (  # noqa: E402
    Citation,
    Message,
    Source,
    Thread,
    ThreadMode,
    ToolTrace,
)
from domain_engines.investigation.ai_planner import investigate_with_ai  # noqa: E402
from domain_engines.investigation.approval_inbox import (  # noqa: E402
    ApprovalInboxService,
    friendly_gate_error,
)
from domain_engines.investigation.ask_agent import ask_with_ai  # noqa: E402
from domain_engines.investigation.planner import build_catalog  # noqa: E402
from domain_engines.investigation.today_board import project_today  # noqa: E402
from domain_engines.investigation.work_agent import (  # noqa: E402
    WORK_EXAMPLES,
    connected_systems,
    work_action_types,
    work_with_ai,
)
from domain_engines.skills.engine import (  # noqa: E402
    SkillEngine,
    SkillRegistry,
)
from domain_engines.skills.p0 import P0_SKILLS  # noqa: E402
from evals.synthetic import AS_OF, generate  # noqa: E402
from gate.action_classifier import ActionClass, AutonomyLevel  # noqa: E402
from gate.approvals import ApprovalService, GateError  # noqa: E402
from gate.audit import AuditLog  # noqa: E402

DATASET = generate()
ACTOR = ActorContext(
    actor_id="syn-actor-alpha-principal",
    actor_type="staff",
    role_ids=("principal",),
    group_id="syn-group-001",
    school_id="syn-school-alpha",
    scopes=("school:syn-school-alpha",),
    session_id="syn-session-preview",
)
_PREVIEW_CLOCK = lambda: AS_OF  # noqa: E731
AUDIT = AuditLog(clock=_PREVIEW_CLOCK)
APPROVALS = ApprovalService(
    audit=AUDIT,
    signing_secret=secrets.token_hex(32),
    clock=_PREVIEW_CLOCK,
)


def _seed_preview_approvals() -> None:
    """Seed the three review items shown on Today into the real Gate."""
    attendance_officer = ActorContext(
        actor_id="syn-actor-alpha-attendance-officer",
        actor_type="staff",
        role_ids=("attendance_officer",),
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha",),
        session_id="syn-session-preview-seed",
    )
    nurse = ActorContext(
        actor_id="syn-actor-alpha-nurse",
        actor_type="staff",
        role_ids=("nurse",),
        group_id="syn-group-001",
        school_id="syn-school-alpha",
        scopes=("school:syn-school-alpha",),
        session_id="syn-session-preview-seed",
    )
    seeds = (
        {
            "proposer": attendance_officer,
            "action_type": "attendance_followup_task",
            "action_class": ActionClass.INTERNAL_WRITE,
            "autonomy_level": AutonomyLevel.L2,
            "destination": "internal://work-queue",
            "idempotency_key": "preview-seed-attendance-followup",
            "evidence_ids": ("ev_000009",),
            "recommendation": "Create attendance follow-up task for section 8B",
            "risk_notes": (
                "Nothing is sent externally by this action.",
                "A named staff member with authority must approve it.",
            ),
            "payload": {
                "title": "Create attendance follow-up task for section 8B",
                "summary": "Confirm the attendance pattern and resolve any unmarked sessions in the most affected section.",
                "rationale": "Attendance in Section 8B fell sharply while the rest of the grade stayed steady. The unmarked sessions should be checked before any family follow-up is decided.",
                "channel": "internal",
                "channel_label": "Internal task list",
                "audience": "Attendance Officer",
                "subject": "",
                "body": "Open an attendance review task for Section 8B. Check the counted absence pattern, confirm which sessions have no attendance mark, and record the suggested next step for a named staff member to review.",
                "linked_investigation_summaries": [
                    "Attendance · Grade 8 · Section 8B · weeks 6–8 compared with weeks 1–4"
                ],
                "origin": "seed",
                "origin_label": "Attendance review",
                "preview_only": True,
            },
        },
        {
            "proposer": attendance_officer,
            "action_type": "attendance_letter_draft",
            "action_class": ActionClass.DRAFT_INTERNAL,
            "autonomy_level": AutonomyLevel.L2,
            "destination": "internal://drafts",
            "idempotency_key": "preview-seed-attendance-letters",
            "evidence_ids": ("ev_000009", "ev_000008"),
            "recommendation": "Draft attendance letter batch for section 8B",
            "risk_notes": (
                "Nothing is sent until a named staff member approves.",
                "Recipient list and template must be verified before dispatch.",
            ),
            "payload": {
                "title": "Draft attendance letter batch for section 8B",
                "summary": "Students meeting the effective absence thresholds need letters; nothing is sent until a named human approves.",
                "rationale": "Families of students who have reached the school's attendance thresholds should receive a clear, factual letter before the next review.",
                "channel": "internal",
                "channel_label": "Draft folder for staff review",
                "audience": "Families of students meeting the attendance threshold in Section 8B",
                "subject": "Attendance follow-up letter",
                "body": "Draft an attendance letter for families whose children have reached the school's attendance threshold in Section 8B. State the counted absence days, the next threshold and how to contact the school office about support. Nothing is sent until a named staff member approves the batch.",
                "linked_investigation_summaries": [
                    "Attendance · Grade 8 · Section 8B · weeks 6–8 compared with weeks 1–4"
                ],
                "origin": "seed",
                "origin_label": "Attendance review",
                "preview_only": True,
            },
        },
        {
            "proposer": nurse,
            "action_type": "clinic_parent_notice_draft",
            "action_class": ActionClass.DRAFT_INTERNAL,
            "autonomy_level": AutonomyLevel.L2,
            "destination": "internal://drafts",
            "idempotency_key": "preview-seed-clinic-notice",
            "evidence_ids": ("ev_000031",),
            "recommendation": "Draft clinic health notice for affected section",
            "risk_notes": (
                "Health records are private; no diagnosis or individual detail may appear.",
                "The school nurse must review the draft before any release.",
            ),
            "payload": {
                "title": "Draft clinic health notice for affected section",
                "summary": "Clinic visits overlap the drop window; a nurse must review any health communication.",
                "rationale": "Clinic visits were recorded in the most affected section during the same weeks. Health records are private, and this is a correlation rather than a confirmed cause.",
                "channel": "internal",
                "channel_label": "Draft folder for staff review",
                "audience": "Families in the affected section",
                "subject": "School clinic support notice",
                "body": "Draft a short, warm notice to families explaining that the school clinic is available to support students who are unwell and how to contact the school office. Do not include diagnoses, student names or individual health details. Route the draft to the school nurse for review before any release.",
                "linked_investigation_summaries": [
                    "Attendance · Grade 8 · weeks 6–8 compared with weeks 1–4"
                ],
                "origin": "seed",
                "origin_label": "Attendance review",
                "preview_only": True,
            },
        },
    )
    for seed in seeds:
        APPROVALS.stage(
            seed["proposer"],
            action_type=seed["action_type"],
            action_class=seed["action_class"],
            autonomy_level=seed["autonomy_level"],
            payload=seed["payload"],
            destination=seed["destination"],
            recipients=(),
            idempotency_key=seed["idempotency_key"],
            expires_at=AS_OF + timedelta(hours=24),
            recommendation=seed["recommendation"],
            risk_notes=seed["risk_notes"],
            evidence_ids=seed["evidence_ids"],
            now=AS_OF,
        )


_seed_preview_approvals()
INBOX = ApprovalInboxService(approvals=APPROVALS, actor=ACTOR)

SKILL_REGISTRY = SkillRegistry(audit=AUDIT, clock=_PREVIEW_CLOCK)
SKILL_ENGINE = SkillEngine(registry=SKILL_REGISTRY, audit=AUDIT, clock=_PREVIEW_CLOCK)
for _package in P0_SKILLS:
    SKILL_REGISTRY.register(ACTOR, _package, now=AS_OF)
SKILL_COMMANDS = SkillCommandService(
    registry=SKILL_REGISTRY,
    engine=SKILL_ENGINE,
    audit=AUDIT,
    clock=_PREVIEW_CLOCK,
)


def _preview_verified_thread() -> Thread:
    return Thread(
        thread_id="preview-thread",
        group_id=ACTOR.group_id,
        school_id=ACTOR.school_id,
        owner_actor_id=ACTOR.actor_id,
        mode=ThreadMode.WORK,
        title="Preview verified context",
        project_id=None,
        messages=(
            Message(
                message_id="msg_000001",
                role="assistant",
                content=(
                    "Verified synthetic school context from the preview dataset "
                    "with cited metrics."
                ),
                citations=(
                    Citation(
                        source="metrics_registry",
                        revision="attendance_rate@1.0",
                    ),
                ),
                evidence_ids=("ev_000001",),
                tool_trace=(ToolTrace(tool_name="metrics.query", kind="read"),),
                created_at=AS_OF.isoformat(),
            ),
        ),
        outputs=(),
        sources=(
            Source(
                source_id="src_000001",
                kind="metrics_registry",
                ref="attendance_rate@1.0",
                title="Attendance rate definition",
                as_of=AS_OF.isoformat(),
            ),
        ),
        approval_ids=(),
        created_at=AS_OF.isoformat(),
        updated_at=AS_OF.isoformat(),
    )


def _skill_command_payload(outcome: SkillCommandOutcome) -> dict[str, Any]:
    view = outcome.to_view()
    view["invoked"] = outcome.kind == "skill_invoked"
    return view


def _ask_skill_command_response(
    outcome: SkillCommandOutcome, question: str
) -> dict[str, Any]:
    if outcome.refusal is not None:
        return {
            "status": "refusal",
            "question": question,
            "answer": "",
            "message": outcome.refusal.message,
            "results": [],
            "refusal": outcome.refusal.to_dict(),
            "follow_ups": list(outcome.next_steps),
            "planner": {
                "provider": "skill_commands",
                "model": "slash-command",
                "used_model": "slash-command",
                "tool_calls": 0,
                "steps": 0,
            },
            "skill_command": _skill_command_payload(outcome),
        }
    return {
        "status": "answer",
        "question": question,
        "answer": outcome.message,
        "message": outcome.message,
        "results": [],
        "follow_ups": list(outcome.next_steps),
        "planner": {
            "provider": "skill_commands",
            "model": "slash-command",
            "used_model": "slash-command",
            "tool_calls": 0,
            "steps": 0,
        },
        "skill_command": _skill_command_payload(outcome),
    }


def _work_skill_command_response(
    outcome: SkillCommandOutcome, goal: str
) -> dict[str, Any]:
    if outcome.refusal is not None:
        return {
            "status": "refusal",
            "goal": goal,
            "message": outcome.refusal.message,
            "refusal": outcome.refusal.to_dict(),
            "suggestions": list(outcome.next_steps),
            "actions": [],
            "results": [],
            "questions": [],
            "follow_ups": [],
            "planner": {
                "provider": "skill_commands",
                "model": "slash-command",
                "used_model": "slash-command",
                "tool_calls": 0,
                "steps": 0,
            },
            "skill_command": _skill_command_payload(outcome),
        }
    return {
        "status": "plan",
        "goal": goal,
        "message": outcome.message,
        "steps": [],
        "actions": [],
        "results": [],
        "follow_ups": list(outcome.next_steps),
        "planner": {
            "provider": "skill_commands",
            "model": "slash-command",
            "used_model": "slash-command",
            "tool_calls": 0,
            "steps": 0,
        },
        "skill_command": _skill_command_payload(outcome),
    }


def _investigate_skill_command_response(
    outcome: SkillCommandOutcome, question: str
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "question": question,
        "interpretation": "",
        "steps": [],
        "results": [],
        "needs": [],
        "options": {},
        "follow_ups": list(outcome.next_steps),
        "planner": {
            "provider": "skill_commands",
            "model": "slash-command",
            "used_model": "slash-command",
            "tool_calls": 0,
            "steps": 0,
        },
        "skill_command": _skill_command_payload(outcome),
    }
    if outcome.refusal is not None:
        return {
            **base,
            "status": "refusal",
            "message": outcome.refusal.message,
            "refusal": outcome.refusal.to_dict(),
        }
    return {
        **base,
        "status": "mixed",
        "message": outcome.message,
        "refusal": None,
    }


def _load_base_today() -> dict[str, Any]:
    """Load the preview's static Today cards; approval cards are replaced live."""
    fixture_path = ROOT / "web" / "src" / "enterprise" / "review" / "fixtures.json"
    try:
        payload = json.loads(fixture_path.read_text(encoding="utf-8"))
        today = payload.get("today")
    except Exception:
        today = None
    if not isinstance(today, dict):
        return {
            "actor_id": ACTOR.actor_id,
            "group_id": ACTOR.group_id,
            "school_id": ACTOR.school_id,
            "generated_at": AS_OF.isoformat(),
            "cards": [],
            "counts": {},
            "empty": True,
            "empty_message": "No items need your attention right now.",
        }
    return today


BASE_TODAY = _load_base_today()


def _today_view() -> dict[str, Any]:
    return project_today(BASE_TODAY, INBOX)


class PreviewHandler(BaseHTTPRequestHandler):
    server_version = "EnterprisePreview/0.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep logs free of request bodies and tokens.
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"status": "ok", "service": "enterprise-preview"})
            return
        if path == "/api/enterprise/v1/catalog":
            try:
                catalog = build_catalog(DATASET, ACTOR)
            except Exception:
                self._send_json(
                    500,
                    {"status": "error", "message": "Could not load the data catalog."},
                )
                return
            self._send_json(200, catalog)
            return
        if path == "/api/enterprise/v1/connectors":
            self._send_json(
                200,
                {
                    "connectors": connected_systems(),
                    "action_types": work_action_types(),
                    "examples": list(WORK_EXAMPLES),
                },
            )
            return
        if path == "/api/enterprise/v1/today":
            self._send_json(200, _today_view())
            return
        if path == "/api/enterprise/v1/approvals":
            self._send_json(200, INBOX.list_inbox())
            return
        if path == "/api/enterprise/v1/skills":
            outcome = SKILL_COMMANDS.handle(
                ACTOR, "/skills", mode="ask", now=AS_OF
            )
            self._send_json(200, _skill_command_payload(outcome))
            return
        if path.startswith("/api/enterprise/v1/approvals/"):
            parts = path.strip("/").split("/")
            if len(parts) == 5 and parts[:4] == ["api", "enterprise", "v1", "approvals"]:
                try:
                    item = INBOX.get_item(parts[4])
                except GateError as exc:
                    self._send_json(
                        400,
                        {"status": "error", "message": friendly_gate_error(exc)},
                    )
                    return
                self._send_json(200, {"approval": item})
                return
        self._send_json(404, {"status": "error", "message": "Not found."})

    def _read_payload(self, *, allow_empty: bool = False) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            if allow_empty:
                return {}
            self._send_json(
                400,
                {"status": "error", "message": "Send a small JSON request body."},
            )
            return None
        if length > 262144:
            self._send_json(
                400,
                {"status": "error", "message": "Send a small JSON request body."},
            )
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"status": "error", "message": "Invalid JSON body."})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"status": "error", "message": "Invalid request body."})
            return None
        return payload

    def _handle_error(self, exc: Exception, *, default: str) -> None:
        if isinstance(exc, PrivilegeViolation):
            self._send_json(
                400,
                {
                    "status": "error",
                    "message": "School and user identity fields are set by the server.",
                },
            )
            return
        if isinstance(exc, ValueError):
            self._send_json(
                400,
                {"status": "error", "message": str(exc) or "Invalid request."},
            )
            return
        self._send_json(500, {"status": "error", "message": default})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path.startswith("/api/enterprise/v1/approvals/"):
            parts = path.strip("/").split("/")
            if not (
                len(parts) == 6
                and parts[:4] == ["api", "enterprise", "v1", "approvals"]
                and parts[5] in ("approve", "reject", "defer")
            ):
                self._send_json(404, {"status": "error", "message": "Not found."})
                return
            approval_id = parts[4]
            action = parts[5]
            payload = self._read_payload(allow_empty=True)
            if payload is None:
                return
            try:
                if action == "approve":
                    reason = payload.get("reason") if isinstance(payload.get("reason"), str) else ""
                    item = INBOX.approve(approval_id, reason=reason)
                elif action == "reject":
                    reason = payload.get("reason") if isinstance(payload.get("reason"), str) else ""
                    item = INBOX.reject(approval_id, reason=reason)
                else:
                    deferred_value = payload.get("deferred", True)
                    item = INBOX.set_deferred(
                        approval_id, deferred=bool(deferred_value)
                    )
            except GateError as exc:
                self._send_json(
                    400, {"status": "error", "message": friendly_gate_error(exc)}
                )
                return
            except ValueError as exc:
                self._send_json(
                    400, {"status": "error", "message": str(exc) or "Invalid decision."}
                )
                return
            except Exception:
                self._send_json(
                    500,
                    {"status": "error", "message": "The approval could not be updated. Please try again."},
                )
                return
            self._send_json(
                200,
                {"approval": item, **INBOX.list_inbox(), "today": _today_view()},
            )
            return

        if path not in (
            "/api/enterprise/v1/investigate",
            "/api/enterprise/v1/ask",
            "/api/enterprise/v1/work",
        ):
            self._send_json(404, {"status": "error", "message": "Not found."})
            return
        payload = self._read_payload()
        if payload is None:
            return

        if path == "/api/enterprise/v1/investigate":
            question = payload.get("question")
            overrides = payload.get("overrides") or {}
            if not isinstance(question, str) or not question.strip():
                self._send_json(
                    400, {"status": "error", "message": "Ask a question to investigate."}
                )
                return
            if not isinstance(overrides, dict):
                self._send_json(
                    400, {"status": "error", "message": "Scope choices must be an object."}
                )
                return
            try:
                command = SKILL_COMMANDS.handle(
                    ACTOR,
                    question,
                    mode="ask",
                    verified_thread=_preview_verified_thread(),
                    now=AS_OF,
                )
                if command.handled:
                    if command.kind == "skill_invoked" and command.package is not None:
                        answer = investigate_with_ai(
                            DATASET,
                            ACTOR,
                            command.request,
                            now=AS_OF,
                            overrides=overrides,
                            skill=command.package,
                        )
                        answer_payload = answer.to_dict()
                        answer_payload["skill_command"] = _skill_command_payload(command)
                        self._send_json(200, answer_payload)
                        return
                    self._send_json(
                        200, _investigate_skill_command_response(command, question)
                    )
                    return
                answer = investigate_with_ai(
                    DATASET,
                    ACTOR,
                    question,
                    now=AS_OF,
                    overrides=overrides,
                )
            except Exception as exc:
                self._handle_error(
                    exc,
                    default="The investigation service had a problem. Please try again.",
                )
                return
            self._send_json(200, answer.to_dict())
            return

        if path == "/api/enterprise/v1/ask":
            question = payload.get("question")
            history = payload.get("history") or []
            clarifications = payload.get("clarifications") or {}
            if not isinstance(question, str) or not question.strip():
                self._send_json(
                    400, {"status": "error", "message": "Ask a question for Alan."}
                )
                return
            if not isinstance(history, list):
                self._send_json(
                    400, {"status": "error", "message": "Conversation history must be a list."}
                )
                return
            if not isinstance(clarifications, dict):
                self._send_json(
                    400,
                    {"status": "error", "message": "Clarifications must be an object."},
                )
                return
            try:
                command = SKILL_COMMANDS.handle(
                    ACTOR,
                    question,
                    mode="ask",
                    verified_thread=_preview_verified_thread(),
                    now=AS_OF,
                )
                if command.handled:
                    if command.kind == "skill_invoked" and command.package is not None:
                        answer = ask_with_ai(
                            DATASET,
                            ACTOR,
                            command.request,
                            now=AS_OF,
                            history=history,
                            clarifications=clarifications,
                            skill=command.package,
                        )
                        payload = answer.to_dict()
                        payload["skill_command"] = _skill_command_payload(command)
                    else:
                        payload = _ask_skill_command_response(command, question)
                    self._send_json(200, payload)
                    return
                answer = ask_with_ai(
                    DATASET,
                    ACTOR,
                    question,
                    now=AS_OF,
                    history=history,
                    clarifications=clarifications,
                )
            except Exception as exc:
                self._handle_error(
                    exc,
                    default="The research assistant had a problem. Please try again.",
                )
                return
            self._send_json(200, answer.to_dict())
            return

        # Work mode
        goal = payload.get("goal")
        history = payload.get("history") or []
        if not isinstance(goal, str) or not goal.strip():
            self._send_json(
                400, {"status": "error", "message": "Describe the work you want to delegate."}
            )
            return
        if not isinstance(history, list):
            self._send_json(
                400, {"status": "error", "message": "Conversation history must be a list."}
            )
            return
        try:
            command = SKILL_COMMANDS.handle(
                ACTOR,
                goal,
                mode="work",
                verified_thread=_preview_verified_thread(),
                now=AS_OF,
            )
            if command.handled:
                if command.kind == "skill_invoked" and command.package is not None:
                    answer = work_with_ai(
                        DATASET,
                        ACTOR,
                        command.request,
                        now=AS_OF,
                        approvals=APPROVALS,
                        history=history,
                        skill=command.package,
                    )
                    payload = answer.to_dict()
                    payload["skill_command"] = _skill_command_payload(command)
                else:
                    payload = _work_skill_command_response(command, goal)
                self._send_json(200, payload)
                return
            answer = work_with_ai(
                DATASET,
                ACTOR,
                goal,
                now=AS_OF,
                approvals=APPROVALS,
                history=history,
            )
        except Exception as exc:
            self._handle_error(
                exc,
                default="The work assistant had a problem. Please try again.",
            )
            return
        self._send_json(200, answer.to_dict())


def main() -> None:
    import os

    port = int(os.environ.get("ENTERPRISE_PREVIEW_PORT", "8000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), PreviewHandler)
    print(f"enterprise preview API listening on http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
