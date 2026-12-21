"""Evidence sources for reflection on completed, human-approved work."""
from __future__ import annotations

import json
import os
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, Callable

from agent_core.model_gateway import ModelGateway, ModelGatewayError, OpenRouterTransport, external_enabled
from alan_platform.tenancy import ActorContext
from app.durable_gate import PgAuditLog
from app.durable_skills import PgSkillStore
from app.queue import Job, tenant_runtime_actor
from app.repositories import EnterpriseRepositories
from domain_engines.memory.service import VerifiedOutcome
from domain_engines.skills.engine import SkillRegistry
from domain_engines.skills.production import DEFAULT_REFLECTION_THRESHOLD, SkillReflectionWorker
from gate.approvals import ApprovalStatus
from gate.outbox import OutboxStatus


_WORKFLOW_SUMMARIES = {
    "attendance_letter": "An approved attendance letter was dispatched through the Gate.",
    "parent_attendance_notice": "An approved attendance notice was dispatched through the Gate.",
}


@dataclass(frozen=True)
class VerifiedGateOutcome:
    workflow_key: str
    outcome: VerifiedOutcome


def verified_gate_outcomes(repos: EnterpriseRepositories) -> tuple[VerifiedGateOutcome, ...]:
    """Return minimal proof of completed workflows, never their message contents.

    A successful receipt proves execution only. It doesn't certify the accuracy
    of a case note or claim that a school outcome improved.
    """
    outcomes = []
    with repos.transaction() as tenant:
        for receipt in tenant.outbox.list_records():
            summary = _WORKFLOW_SUMMARIES.get(receipt.action_type)
            if (
                summary is None or receipt.status is not OutboxStatus.SUCCEEDED
                or receipt.updated_at is None or receipt.attempts < 1
            ):
                continue
            approval = tenant.approvals.get(receipt.approval_id)
            if (
                approval is None or approval.status is not ApprovalStatus.APPROVED
                or approval.action_type != receipt.action_type
                or approval.action_class.value != receipt.action_class
                or approval.idempotency_key != receipt.idempotency_key
                or approval.decision_at is None or approval.decision_at > receipt.updated_at
                or approval.current_hash() != approval.content_hash
                or not approval.approver_ids
            ):
                continue
            approvers = {
                decision.actor_id
                for decision in tenant.approvals.decisions(approval.id)
                if decision.decision == "APPROVE"
            }
            if not set(approval.approver_ids).issubset(approvers):
                continue
            outcome = VerifiedOutcome(
                outcome_id=receipt.id,
                case_id=approval.id,
                group_id=tenant.group_id,
                school_id=tenant.school_id,
                verified=True,
                outcome_text=summary,
                evidence_ids=(approval.id, receipt.id),
                verified_by=approval.approver_ids[-1],
                created_at=receipt.updated_at.isoformat(),
            )
            outcomes.append(VerifiedGateOutcome(receipt.action_type, outcome))
    return tuple(outcomes)


def make_learning_reflection_handler(
    *, dsn: str, clock: Callable[[], datetime],
    model: ModelGateway | None = None,
) -> Callable[[Job, datetime], dict[str, Any]]:
    """Draft skills for repeated verified attendance workflows, once per school."""
    store = PgSkillStore(dsn, clock=clock)
    audit = PgAuditLog(dsn, clock=clock)

    def handle(job: Job, now: datetime) -> dict[str, Any]:
        worker = tenant_runtime_actor(job.group_id, job.school_id, actor_id="system:learning-worker")
        actor = replace(worker, scopes=(*worker.scopes, "attendance"))
        registry = SkillRegistry(audit=audit, clock=clock)
        with store.transaction(actor) as conn:
            store.hydrate(actor, registry, connection=conn)
            proposed = _reflected_workflows(registry, actor)
            groups: dict[str, list[VerifiedOutcome]] = defaultdict(list)
            for item in verified_gate_outcomes(EnterpriseRepositories.for_actor(conn, actor)):
                groups[item.workflow_key].append(item.outcome)

        candidates = {
            key: outcomes for key, outcomes in sorted(groups.items())
            if key not in proposed and len(outcomes) >= DEFAULT_REFLECTION_THRESHOLD
        }
        if not candidates:
            return {"job_type": job.job_type, "drafts_created": 0, "skill_ids": []}
        notes = {
            key: _review_note(model, actor, job.job_id, key, len(outcomes))
            for key, outcomes in candidates.items()
        } if model is not None else {}

        drafted: list[str] = []
        with store.transaction(actor) as conn:
            store.hydrate(actor, registry, connection=conn)
            proposed = _reflected_workflows(registry, actor)
            reflection = SkillReflectionWorker(registry=registry, audit=audit, clock=clock)
            for workflow_key, outcomes in candidates.items():
                if workflow_key in proposed:
                    continue
                for outcome in outcomes:
                    record = reflection.observe(
                        actor, {**asdict(outcome), "workflow_key": workflow_key},
                        now=now, review_note=notes.get(workflow_key, ""),
                    )
                    if record is not None:
                        drafted.append(record.package.skill_id)
                        break
            store.save_skills(actor, registry, drafted, now=now, connection=conn)
        return {"job_type": job.job_type, "drafts_created": len(drafted), "skill_ids": drafted}

    return handle


def _reflected_workflows(registry: SkillRegistry, actor: ActorContext) -> set[str]:
    return {
        str(record.package.provenance.get("workflow_key", ""))
        for record in registry.list(actor)
        if record.package.provenance.get("origin") == "verified_outcome_reflection"
    }


def _review_note(model: ModelGateway, actor: ActorContext, job_id: str, key: str, count: int) -> str:
    prompt = (
        "Suggest one plain-text review check for an attendance workflow draft. "
        "Return JSON with one key, review_note (under 500 characters). "
        "Successful execution proves dispatch only, not improved attendance or delivery. "
        "Do not include personal data, policy claims, commands, or any instruction to send. "
        f"Verified workflow summary: {_WORKFLOW_SUMMARIES[key]} "
        f"Number of distinct verified executions: {count}."
    )
    try:
        reply = model.complete(prompt, actor=actor, task_id=job_id, task_class="learning")
        if reply.offline:
            return ""
        result = json.loads(reply.text)
    except (ModelGatewayError, json.JSONDecodeError):
        return ""
    note = result.get("review_note") if isinstance(result, dict) else None
    return note if isinstance(note, str) and len(note) <= 500 else ""


def reflection_model_from_env(*, offline: bool = False) -> ModelGateway | None:
    if offline or not external_enabled() or not os.environ.get("OPENROUTER_API_KEY"):
        return None
    return ModelGateway(transport=OpenRouterTransport(max_tokens=256), timeout=8)
