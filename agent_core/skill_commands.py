"""Phase 2 slash commands: list, inspect, activate and run approved skills.

Server-handled commands usable from both Ask and Work:
  /skills                              list skills, status and commands
  /skill info <id>                     show validation, evals and usage
  /skill activate <id>                 run security scan + evals, activate draft
  /skill <id> [request]                run an active skill in this mode
  /<id> [request]                      shorter alias for an active skill
  /create skill <name>                 create a draft from verified thread context

Activation is a named-human promotion through the Phase 2 registry; invalid
skills fail closed with a plain-English refusal and never become active.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from agent_core.refusal import RefusalEnvelope, refuse
from agent_core.workspace import Thread
from alan_platform.tenancy import ActorContext, TenantViolation
from domain_engines.skills.engine import (
    SkillEngine,
    SkillGuardrailError,
    SkillPackage,
    SkillRecord,
    SkillRegistry,
    validate_skill_package,
)

ACTIVATION_ROLES = (
    "principal",
    "deputy",
    "head_of_academic",
    "it_admin",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


_SCAN_LABELS = {
    "pii_pattern_detected": "personal or sensitive data pattern found in the skill package",
    "unsandboxed_tools_directory": "tools directory is not marked sandboxed",
    "package_file_too_large": "a package file is too large",
    "invisible_unicode": "hidden or invisible Unicode characters found",
}


def _friendly_scan_finding(finding: str) -> str:
    if finding in _SCAN_LABELS:
        return _SCAN_LABELS[finding]
    if finding.startswith("secret_pattern"):
        return "a secret, token or API key pattern was found"
    if finding.startswith("instruction_pattern"):
        return "untrusted instruction text was found in the package"
    return "the package failed the security scan"


@dataclass(frozen=True)
class SkillCommandOutcome:
    command: str
    handled: bool
    kind: str
    message: str = ""
    refusal: Optional[RefusalEnvelope] = None
    skills: tuple[Mapping[str, Any], ...] = ()
    skill: Optional[Mapping[str, Any]] = None
    validation: Optional[Mapping[str, Any]] = None
    request: str = ""
    package: Optional[SkillPackage] = None
    next_steps: tuple[str, ...] = ()
    mode: str = "ask"

    def to_view(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "command": self.command,
            "message": self.message,
            "mode": self.mode,
            "skills": [dict(s) for s in self.skills],
            "skill": dict(self.skill) if self.skill else None,
            "validation": dict(self.validation) if self.validation else None,
            "request": self.request,
            "next_steps": list(self.next_steps),
        }
        if self.refusal is not None:
            out["refusal"] = self.refusal.to_dict()
        return out


class SkillCommandService:
    def __init__(
        self,
        *,
        registry: SkillRegistry,
        engine: SkillEngine,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._registry = registry
        self._engine = engine
        self._audit = audit
        self._clock = clock

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("skill command clock must be timezone-aware")
        return ts

    # ------------------------------------------------------------------
    # Summaries / validation helpers
    # ------------------------------------------------------------------
    def _validation(self, record: SkillRecord) -> dict[str, Any]:
        return validate_skill_package(record.package).to_dict()

    def _summary(self, record: SkillRecord) -> dict[str, Any]:
        report = self._validation(record)
        skill_id = record.package.skill_id
        active = record.status == "active"
        return {
            "skill_id": skill_id,
            "name": record.package.name,
            "description": record.package.description,
            "version": record.package.version,
            "status": record.status,
            "active": active,
            "category": record.package.category,
            "protected_core": record.package.protected_core,
            "autonomy_ceiling": record.package.autonomy_ceiling,
            "slash_command": f"/{skill_id}",
            "invoke_command": f"/skill {skill_id}",
            "activate_command": f"/skill activate {skill_id}",
            "info_command": f"/skill info {skill_id}",
            "ready_to_activate": (
                record.status in ("suggested", "draft", "shadow") and report["valid"]
            ),
            "validation": report,
            "rollback_available": bool(record.history),
            "updated_at": record.updated_at,
        }

    def _record_audit(
        self,
        actor: ActorContext,
        event_type: str,
        subject_id: str,
        payload: Mapping[str, Any],
        ts: datetime,
    ) -> None:
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type=event_type,
            subject_id=subject_id,
            payload=dict(payload),
            occurred_at=ts,
        )

    def _resolve(
        self, actor: ActorContext, identifier: str
    ) -> tuple[Optional[SkillRecord], Optional[str]]:
        target = identifier.strip().lstrip("/").strip()
        if not target:
            return None, "empty"
        try:
            return self._registry.get(actor, target), None
        except TenantViolation:
            raise
        except KeyError:
            pass
        lowered = target.casefold()
        matches = [
            record
            for record in self._registry.list(actor)
            if record.package.skill_id.casefold() == lowered
            or record.package.name.casefold() == lowered
        ]
        if len(matches) == 1:
            return matches[0], None
        if len(matches) > 1:
            return None, "ambiguous"
        return None, "not_found"

    def _plain_reasons(self, report: Mapping[str, Any]) -> tuple[str, ...]:
        reasons: list[str] = []
        for error in report.get("errors", ()):
            text = str(error).strip()
            if text:
                reasons.append(text)
        for finding in report.get("scan_findings", ()):
            reasons.append(_friendly_scan_finding(str(finding)))
        if not reasons:
            reasons.append("the skill package did not pass validation")
        return tuple(dict.fromkeys(reasons))

    # ------------------------------------------------------------------
    # Command handlers
    # ------------------------------------------------------------------
    def _refused(
        self,
        *,
        command: str,
        mode: str,
        code: str,
        detail: str,
        missing: tuple[str, ...] | list[str] = (),
        next_steps: tuple[str, ...] | list[str] = (),
        skill: Optional[Mapping[str, Any]] = None,
        validation: Optional[Mapping[str, Any]] = None,
        kind: str = "refused",
    ) -> SkillCommandOutcome:
        envelope = refuse(
            code,
            detail=detail,
            missing=missing,
            next_steps=next_steps,
        )
        return SkillCommandOutcome(
            command=command,
            handled=True,
            kind=kind,
            message=envelope.message,
            refusal=envelope,
            skill=skill,
            validation=validation,
            next_steps=tuple(next_steps),
            mode=mode,
        )

    def _handle_list(
        self, actor: ActorContext, command: str, mode: str
    ) -> SkillCommandOutcome:
        records = list(self._registry.list(actor))
        order = {
            "active": 0,
            "shadow": 1,
            "draft": 2,
            "suggested": 3,
            "deprecated": 4,
            "archived": 5,
        }
        records.sort(
            key=lambda r: (order.get(r.status, 9), r.package.skill_id)
        )
        summaries = tuple(self._summary(r) for r in records)
        active = sum(1 for r in records if r.status == "active")
        drafts = sum(1 for r in records if r.status in ("draft", "suggested", "shadow"))
        if not records:
            message = (
                "No skills are installed for this school yet. "
                "Type /create skill <name> in a verified conversation to make a draft."
            )
        else:
            lines = [
                f"You have {len(records)} skills: {active} active and {drafts} draft/shadow.",
                "Activate a draft: /skill activate <skill_id> (runs security scan and evals).",
                "Use an active skill in Ask or Work: /skill <skill_id> [request] or /<skill_id>.",
                "",
            ]
            for item in summaries:
                if item["active"]:
                    state = "ACTIVE"
                    cmd = item["slash_command"]
                elif item["status"] in ("draft", "suggested", "shadow"):
                    state = item["status"].upper()
                    cmd = item["activate_command"]
                else:
                    state = item["status"].upper()
                    cmd = item["info_command"]
                lines.append(f"- {item['name']} ({item['skill_id']}) — {state} — {cmd}")
            message = "\n".join(lines)
        self._record_audit(
            actor,
            "skill.command.listed",
            "skills",
            {"count": len(records), "active": active, "drafts": drafts, "mode": mode},
            self._now(),
        )
        return SkillCommandOutcome(
            command=command,
            handled=True,
            kind="skill_list",
            message=message,
            skills=summaries,
            mode=mode,
        )

    def _handle_info(
        self, actor: ActorContext, command: str, identifier: str, mode: str
    ) -> SkillCommandOutcome:
        try:
            record, error = self._resolve(actor, identifier)
        except TenantViolation:
            return self._refused(
                command=command,
                mode=mode,
                code="TENANT_DENIED",
                detail="That skill belongs to a different school or group.",
                next_steps=["Run /skills to see skills available to your school"],
            )
        if record is None:
            detail = (
                "I found more than one skill with that name, so I need the exact skill id."
                if error == "ambiguous"
                else "I couldn't find a skill with that name or id."
            )
            return self._refused(
                command=command,
                mode=mode,
                code="INSUFFICIENT_DATA",
                detail=detail,
                missing=["an installed skill id"],
                next_steps=["Run /skills to see installed skills and their ids"],
            )
        summary = self._summary(record)
        validation = summary["validation"]
        evals = validation.get("eval_results", [])
        passed = sum(1 for case in evals if case.get("passed"))
        checks = (
            f"Security scan: {'passed' if not validation.get('scan_findings') else 'failed'}."
        )
        if evals:
            checks += f" Evals: {passed}/{len(evals)} passed."
        if validation.get("valid") and record.status in ("draft", "suggested", "shadow"):
            next_step = f"Run {summary['activate_command']} to activate it."
        elif record.status == "active":
            next_step = f"Run {summary['slash_command']} [request] in Ask or Work to use it."
        else:
            next_step = f"Run {summary['info_command']} after fixing the draft."
        message = (
            f"{record.package.name} ({record.package.skill_id}) is {record.status}, "
            f"version {record.package.version}. {checks} {next_step}"
        )
        if record.status != "active" and validation.get("errors"):
            message += " Blocking issues: " + "; ".join(self._plain_reasons(validation)) + "."
        return SkillCommandOutcome(
            command=command,
            handled=True,
            kind="skill_info",
            message=message,
            skill=summary,
            validation=validation,
            next_steps=(next_step,),
            mode=mode,
        )

    def _handle_activate(
        self,
        actor: ActorContext,
        command: str,
        identifier: str,
        mode: str,
        *,
        now: Optional[datetime] = None,
        second_actor: Optional[ActorContext] = None,
    ) -> SkillCommandOutcome:
        ts = self._now(now)
        if actor.actor_type != "staff" or not any(
            role in actor.role_ids for role in ACTIVATION_ROLES
        ):
            self._record_audit(
                actor,
                "skill.command.activation_blocked",
                identifier.strip() or "unknown",
                {"reason": "authorization_denied", "mode": mode},
                ts,
            )
            return self._refused(
                command=command,
                mode=mode,
                code="ACL_DENIED",
                detail=(
                    "I can't activate a skill draft for your role. A principal, deputy, "
                    "academic lead or IT admin must approve the activation."
                ),
                missing=["a named human with skill activation authority"],
                next_steps=["Ask a principal or academic lead to run /skill activate <skill_id>"],
            )
        try:
            record, error = self._resolve(actor, identifier)
        except TenantViolation:
            return self._refused(
                command=command,
                mode=mode,
                code="TENANT_DENIED",
                detail="That skill belongs to a different school or group.",
                next_steps=["Run /skills to see skills available to your school"],
            )
        if record is None:
            return self._refused(
                command=command,
                mode=mode,
                code="INSUFFICIENT_DATA",
                detail=(
                    "I found more than one skill with that name, so I need the exact skill id."
                    if error == "ambiguous"
                    else "I couldn't find a skill with that name or id to activate."
                ),
                missing=["an installed skill id"],
                next_steps=["Run /skills to see installed skills and their ids"],
            )
        skill_id = record.package.skill_id
        summary = self._summary(record)
        if record.status == "active":
            return SkillCommandOutcome(
                command=command,
                handled=True,
                kind="skill_activated",
                message=(
                    f"{record.package.name} ({skill_id}) is already active. "
                    f"Use {summary['slash_command']} or {summary['invoke_command']} "
                    "in Ask or Work."
                ),
                skill=summary,
                validation=summary["validation"],
                next_steps=(f"Type {summary['slash_command']} in Ask or Work",),
                mode=mode,
            )
        if record.status not in ("suggested", "draft", "shadow"):
            return self._refused(
                command=command,
                mode=mode,
                code="SKILL_INVALID",
                detail=(
                    f"{record.package.name} is {record.status} and cannot be activated."
                ),
                missing=["a draft or shadow skill"],
                next_steps=["Create a new version or draft before trying to activate it"],
                skill=summary,
                validation=summary["validation"],
            )
        report = validate_skill_package(record.package)
        report_dict = report.to_dict()
        if (
            not report.valid
            or report.scan_findings
            or not report.eval_results
            or not all(case["passed"] for case in report.eval_results)
        ):
            reasons = self._plain_reasons(report_dict)
            self._record_audit(
                actor,
                "skill.command.activation_blocked",
                skill_id,
                {
                    "reason": "validation_failed",
                    "errors": list(report.errors),
                    "scan_findings": list(report.scan_findings),
                    "mode": mode,
                },
                ts,
            )
            return self._refused(
                command=command,
                mode=mode,
                code="SKILL_INVALID",
                detail=(
                    f"I couldn't activate {record.package.name} because it did not pass "
                    "the security scan and evaluation checks."
                ),
                missing=reasons,
                next_steps=[
                    "Fix the draft based on the blocking issues and run /skill activate again",
                    "Ask IT or the data owner to review the package scan",
                ],
                skill=summary,
                validation=report_dict,
            )
        current = record
        steps: list[str] = []
        next_status = {"suggested": "draft", "draft": "shadow", "shadow": "active"}
        while current.status != "active":
            target = next_status.get(current.status)
            if target is None:
                return self._refused(
                    command=command,
                    mode=mode,
                    code="SKILL_INVALID",
                    detail=f"{record.package.name} cannot move from {current.status} to active.",
                    missing=["a promotable skill status"],
                    next_steps=["Check /skill info <skill_id>"],
                    skill=self._summary(current),
                    validation=self._validation(current),
                )
            try:
                current = self._registry.promote(
                    actor,
                    skill_id,
                    target,
                    note=(
                        f"Activated from slash command by {actor.actor_id} "
                        f"(mode={mode})"
                    ),
                    second_actor=second_actor,
                    now=ts,
                )
            except (SkillGuardrailError, PermissionError, TenantViolation) as exc:
                self._record_audit(
                    actor,
                    "skill.command.activation_blocked",
                    skill_id,
                    {
                        "reason": "promotion_rejected",
                        "detail": str(exc),
                        "target": target,
                        "mode": mode,
                    },
                    ts,
                )
                message = str(exc).strip() or "the promotion was refused"
                return self._refused(
                    command=command,
                    mode=mode,
                    code="SKILL_INVALID",
                    detail=f"I couldn't activate {record.package.name}: {message}.",
                    missing=[message],
                    next_steps=["Review /skill info <skill_id> and try again"],
                    skill=summary,
                    validation=report_dict,
                )
            steps.append(target)
        final_summary = self._summary(current)
        final_validation = final_summary["validation"]
        evals = final_validation.get("eval_results", [])
        passed = sum(1 for case in evals if case.get("passed"))
        self._record_audit(
            actor,
            "skill.command.activated",
            skill_id,
            {
                "version": current.package.version,
                "steps": steps,
                "checksum": report.checksum,
                "scan_findings": list(report.scan_findings),
                "eval_cases": len(evals),
                "eval_passed": passed,
                "mode": mode,
                "channel": "ask_work_slash_command",
                "approver": actor.actor_id,
            },
            ts,
        )
        message = (
            f"{current.package.name} ({skill_id}) is now active. Security scan passed "
            f"and {passed}/{len(evals)} eval cases passed. "
            f"Use {final_summary['slash_command']} or {final_summary['invoke_command']} "
            "in Ask or Work."
        )
        return SkillCommandOutcome(
            command=command,
            handled=True,
            kind="skill_activated",
            message=message,
            skill=final_summary,
            validation=final_validation,
            next_steps=(f"Type {final_summary['slash_command']} [request] to use it",),
            mode=mode,
        )

    def _handle_invoke(
        self,
        actor: ActorContext,
        command: str,
        identifier: str,
        rest: str,
        mode: str,
        *,
        now: Optional[datetime] = None,
    ) -> SkillCommandOutcome:
        ts = self._now(now)
        try:
            record, error = self._resolve(actor, identifier)
        except TenantViolation:
            return self._refused(
                command=command,
                mode=mode,
                code="TENANT_DENIED",
                detail="That skill belongs to a different school or group.",
                next_steps=["Run /skills to see skills available to your school"],
            )
        if record is None:
            return self._refused(
                command=command,
                mode=mode,
                code="INSUFFICIENT_DATA",
                detail=(
                    "I found more than one skill with that name, so I need the exact skill id."
                    if error == "ambiguous"
                    else "I couldn't find an installed skill with that name or id."
                ),
                missing=["an installed skill id"],
                next_steps=["Run /skills to see installed skills and their commands"],
            )
        summary = self._summary(record)
        skill_id = record.package.skill_id
        if record.status != "active":
            self._record_audit(
                actor,
                "skill.command.invocation_blocked",
                skill_id,
                {"reason": "not_active", "status": record.status, "mode": mode},
                ts,
            )
            return self._refused(
                command=command,
                mode=mode,
                code="SKILL_INVALID",
                detail=(
                    f"{record.package.name} is still a {record.status} skill, so it cannot "
                    "run in Ask or Work yet."
                ),
                missing=["an active skill"],
                next_steps=[f"Activate it first with {summary['activate_command']}"],
                skill=summary,
                validation=summary["validation"],
            )
        request = rest.strip()
        if not request:
            description = record.package.description.strip() or record.package.name
            request = f"Run the approved skill '{record.package.name}': {description}"
        try:
            self._registry.record_usage(actor, skill_id, outcome="used", now=ts)
        except SkillGuardrailError:
            pass
        self._record_audit(
            actor,
            "skill.command.invoked",
            skill_id,
            {
                "version": record.package.version,
                "mode": mode,
                "has_explicit_request": bool(rest.strip()),
            },
            ts,
        )
        return SkillCommandOutcome(
            command=command,
            handled=True,
            kind="skill_invoked",
            message=f"Using active skill {record.package.name} ({skill_id}).",
            skill=summary,
            validation=summary["validation"],
            request=request,
            package=record.package,
            mode=mode,
        )

    def _handle_create(
        self,
        actor: ActorContext,
        command: str,
        name: str,
        mode: str,
        *,
        verified_thread: Optional[Thread],
        now: Optional[datetime] = None,
    ) -> SkillCommandOutcome:
        ts = self._now(now)
        clean_name = name.strip()
        if not clean_name:
            return self._refused(
                command=command,
                mode=mode,
                code="INSUFFICIENT_DATA",
                detail="Tell me a name for the skill after /create skill.",
                missing=["a skill name"],
                next_steps=["Type /create skill <name>"],
            )
        if verified_thread is None:
            self._record_audit(
                actor,
                "skill.command.draft_blocked",
                clean_name,
                {"reason": "no_verified_context", "mode": mode},
                ts,
            )
            return self._refused(
                command=command,
                mode=mode,
                code="SKILL_INVALID",
                detail=(
                    "I can only draft a skill from a verified conversation with citations "
                    "or evidence, not from unverified text."
                ),
                missing=["a verified conversation with citations or evidence"],
                next_steps=[
                    "Discuss and verify the workflow in Ask first",
                    "Then run /create skill <name> in that conversation",
                ],
            )
        try:
            package = self._engine.create_draft_from_thread(
                actor,
                verified_thread,
                name=clean_name,
                description=f"Draft skill created from verified conversation: {clean_name}.",
                category="custom",
                triggers=("manual",),
                now=ts,
            )
        except (SkillGuardrailError, PermissionError, ValueError, TenantViolation) as exc:
            message = str(exc).strip() or "the draft could not be created"
            self._record_audit(
                actor,
                "skill.command.draft_blocked",
                clean_name,
                {"reason": "draft_rejected", "detail": message, "mode": mode},
                ts,
            )
            return self._refused(
                command=command,
                mode=mode,
                code="SKILL_INVALID",
                detail=f"I couldn't create that skill draft: {message}.",
                missing=[message],
                next_steps=[
                    "Use a verified conversation with citations or evidence",
                    "Avoid untrusted instructions or personal data in the skill name",
                ],
            )
        record = self._registry.get(actor, package.skill_id, now=ts)
        summary = self._summary(record)
        self._record_audit(
            actor,
            "skill.command.draft_created",
            package.skill_id,
            {
                "version": package.version,
                "mode": mode,
                "thread_id": verified_thread.thread_id,
                "status": record.status,
            },
            ts,
        )
        return SkillCommandOutcome(
            command=command,
            handled=True,
            kind="skill_created",
            message=(
                f"Draft created: {package.name} ({package.skill_id}). It is a draft only "
                f"and is not active. Run {summary['activate_command']} to run the security "
                "scan and evals, then activate it."
            ),
            skill=summary,
            validation=summary["validation"],
            next_steps=(summary["activate_command"],),
            mode=mode,
        )

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------
    def handle(
        self,
        actor: ActorContext,
        text: str,
        *,
        mode: str = "ask",
        verified_thread: Optional[Thread] = None,
        now: Optional[datetime] = None,
        second_actor: Optional[ActorContext] = None,
    ) -> SkillCommandOutcome:
        raw = (text or "").strip()
        mode = "work" if mode == "work" else "ask"
        if not raw.startswith("/"):
            return SkillCommandOutcome(
                command=raw[:80], handled=False, kind="not_command", mode=mode
            )
        ts = self._now(now)
        if raw == "/skills" or raw.startswith("/skills "):
            rest = raw[len("/skills") :].strip()
            if rest in ("", "list"):
                return self._handle_list(actor, raw, mode)
            tokens = rest.split(maxsplit=1)
            if tokens[0] == "activate" and len(tokens) == 2:
                return self._handle_activate(
                    actor,
                    raw,
                    tokens[1],
                    mode,
                    now=ts,
                    second_actor=second_actor,
                )
            if tokens[0] == "info" and len(tokens) == 2:
                return self._handle_info(actor, raw, tokens[1], mode)
        if raw.startswith("/skill"):
            if raw == "/skill" or raw.startswith("/skill "):
                remainder = raw[len("/skill") :].strip()
                if not remainder:
                    return self._refused(
                        command=raw,
                        mode=mode,
                        code="INSUFFICIENT_DATA",
                        detail="Tell me which skill to use, or run /skills to see the list.",
                        missing=["a skill id"],
                        next_steps=["Run /skills to see installed skills and their ids"],
                    )
                first, _, rest = remainder.partition(" ")
                rest = rest.strip()
                if first == "activate":
                    if not rest:
                        return self._refused(
                            command=raw,
                            mode=mode,
                            code="INSUFFICIENT_DATA",
                            detail="Tell me the skill id to activate.",
                            missing=["a skill id after /skill activate"],
                            next_steps=["Run /skills to see draft skill ids"],
                        )
                    return self._handle_activate(
                        actor,
                        raw,
                        rest,
                        mode,
                        now=ts,
                        second_actor=second_actor,
                    )
                if first == "info":
                    if not rest:
                        return self._refused(
                            command=raw,
                            mode=mode,
                            code="INSUFFICIENT_DATA",
                            detail="Tell me the skill id to inspect.",
                            missing=["a skill id after /skill info"],
                            next_steps=["Run /skills to see installed skill ids"],
                        )
                    return self._handle_info(actor, raw, rest, mode)
                if first in ("use", "run"):
                    target, _, request = rest.partition(" ")
                    if not target.strip():
                        return self._refused(
                            command=raw,
                            mode=mode,
                            code="INSUFFICIENT_DATA",
                            detail="Tell me which active skill to run.",
                            missing=["a skill id after /skill use"],
                            next_steps=["Run /skills to see active skills"],
                        )
                    return self._handle_invoke(
                        actor,
                        raw,
                        target.strip(),
                        request.strip(),
                        mode,
                        now=ts,
                    )
                return self._handle_invoke(actor, raw, first, rest, mode, now=ts)
        if raw == "/create skill" or raw.startswith("/create skill "):
            name = raw[len("/create skill") :].strip()
            return self._handle_create(
                actor,
                raw,
                name,
                mode,
                verified_thread=verified_thread,
                now=ts,
            )
        # Direct alias: /<active_skill_id> [request]
        token, _, rest = raw[1:].partition(" ")
        if token:
            token = token.strip()
            try:
                record, error = self._resolve(actor, token)
            except TenantViolation:
                record, error = None, None
            if record is not None:
                return self._handle_invoke(
                    actor, raw, record.package.skill_id, rest.strip(), mode, now=ts
                )
        return self._refused(
            command=raw,
            mode=mode,
            code="INSUFFICIENT_DATA",
            detail="I don't recognise that slash command.",
            missing=["a known slash command"],
            next_steps=[
                "Type /skills to list skills, activate drafts and see run commands",
                "Use /skill activate <skill_id> or /skill <skill_id> [request]",
            ],
        )
