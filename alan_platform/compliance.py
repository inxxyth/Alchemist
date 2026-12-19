"""Phase 3 P3.4 security and compliance pack (synthetic evidence contracts).

No certification is claimed: readiness evidence is explicitly marked as
internal/synthetic until an independent assessor validates it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, TenantViolation
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import Approval, ApprovalService, ApprovalStatus, GateError
from gate.audit import AuditEvent, AuditLog


class ComplianceError(ValueError):
    """Compliance, retention or DR contract violation."""

    def __init__(self, message: str, *, code: str = "COMPLIANCE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise ComplianceError("time must be timezone-aware", code="CONFIG_ERROR")
    return value


_ADMIN_ROLES = ("it_admin", "dpo", "principal", "group_director")


def _require_admin(actor: ActorContext, action: str) -> None:
    if actor.actor_type != "staff" or not actor.has_role(*_ADMIN_ROLES):
        raise ComplianceError(f"{action} requires an authorised staff admin", code="AUTHORIZATION_DENIED")


def _require_owner(actor: ActorContext, action: str) -> None:
    if actor.actor_type != "staff" or not actor.has_role("principal", "group_director"):
        raise ComplianceError(f"{action} requires the school/group owner", code="AUTHORIZATION_DENIED")


@dataclass(frozen=True)
class Subprocessor:
    name: str
    purpose: str
    location: str
    data_classes: tuple[str, ...]
    dpa_status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "purpose": self.purpose,
            "location": self.location,
            "data_classes": list(self.data_classes),
            "dpa_status": self.dpa_status,
        }


SUBPROCESSORS: tuple[Subprocessor, ...] = (
    Subprocessor("OpenRouter", "model inference via OpenRouter gateway", "configured-region", ("D0", "D1"), "template-pending"),
    Subprocessor("School SIS/LMS", "canonical roster and timetable source", "customer-system", ("D1", "D2", "D3"), "school-contract"),
    Subprocessor("Approved email transport", "approval-gated parent email", "configured-region", ("D3",), "template-pending"),
    Subprocessor("Approved WhatsApp channel", "approval-gated parent messaging", "configured-region", ("D3",), "template-pending"),
)


def build_dpia_pack() -> dict[str, Any]:
    return {
        "status": "synthetic-template",
        "requires_dpo_review": True,
        "processing_activities": [
            {
                "activity": "attendance_service_alerts",
                "data_classes": ["D1", "D2", "D3"],
                "purpose": "Prepare attendance briefs and approval-gated family notices",
                "lawful_basis": "school-operations-contract",
                "retention_days": 365,
                "safeguards": ["gate_approval", "pii_scrub", "curfew", "tenant_isolation"],
            },
            {
                "activity": "clinic_operations",
                "data_classes": ["D4"],
                "purpose": "Closed clinic episode support and medication safety checks",
                "lawful_basis": "safeguarding-and-clinic-duty",
                "retention_days": 365,
                "safeguards": ["stricter_acl", "field_encryption", "gate_approval", "no_diagnosis"],
            },
            {
                "activity": "group_benchmarks",
                "data_classes": ["D1", "D2"],
                "purpose": "Aggregate-only cross-school benchmarking",
                "lawful_basis": "group-administration",
                "retention_days": 180,
                "safeguards": ["small_cell_suppression", "complementary_suppression", "no_reidentification"],
            },
        ],
        "risk_register": [
            {
                "risk": "model_output_contains_unapproved_action",
                "likelihood": "low",
                "impact": "high",
                "mitigation": "only read/propose tools; every action staged through Gate",
                "owner": "founder",
            },
            {
                "risk": "cross_school_data_leak",
                "likelihood": "low",
                "impact": "high",
                "mitigation": "authenticated tenant context; cross-tenant audit and tests",
                "owner": "founder",
            },
            {
                "risk": "small_cell_reidentification",
                "likelihood": "medium",
                "impact": "high",
                "mitigation": "small-cell suppression with complementary suppression",
                "owner": "founder",
            },
        ],
        "transfer_safeguards": ["data residency configuration", "BYOK/KMS option", "PII scrub before inference"],
        "certification_status": "not_certified",
    }


def subprocessor_list() -> dict[str, Any]:
    return {
        "status": "synthetic-template",
        "subprocessors": [item.to_dict() for item in SUBPROCESSORS],
        "dpa_template_sections": [
            "roles_and_scope",
            "data_classes_and_purpose",
            "subprocessors_and_notice",
            "security_controls",
            "breach_notification",
            "retention_and_deletion",
            "audit_and_assistance",
            "residency_and_transfer",
        ],
    }


def incident_response_runbook() -> dict[str, Any]:
    return {
        "status": "synthetic-template",
        "severity_levels": ["SEV1", "SEV2", "SEV3"],
        "steps": [
            {"step": 1, "action": "detect and classify", "owner": "on-call", "target": "15 minutes"},
            {"step": 2, "action": "contain (revoke sessions/keys, kill switch)", "owner": "it_admin", "target": "1 hour"},
            {"step": 3, "action": "preserve audit log and evidence", "owner": "dpo", "target": "1 hour"},
            {"step": 4, "action": "notify DPO and owner", "owner": "on-call", "target": "immediate"},
            {"step": 5, "action": "eradicate and restore from verified backup", "owner": "it_admin", "target": "4 hours"},
            {"step": 6, "action": "post-incident review and regression fixture", "owner": "owner", "target": "5 working days"},
        ],
        "kill_switch_required": True,
        "audit_required": True,
    }


def breach_notification_runbook() -> dict[str, Any]:
    return {
        "status": "synthetic-template",
        "steps": [
            {"step": 1, "action": "confirm personal-data breach and affected tenants", "owner": "dpo"},
            {"step": 2, "action": "assess risk to data subjects", "owner": "dpo"},
            {"step": 3, "action": "notify regulator within statutory window (72h target)", "owner": "dpo"},
            {"step": 4, "action": "notify affected schools/guardians as required", "owner": "owner"},
            {"step": 5, "action": "record breach register entry and remediation", "owner": "dpo"},
        ],
        "regulator_notification_target_hours": 72,
        "record_keeping_years": 5,
    }


def readiness_checklist() -> dict[str, Any]:
    items = [
        ("access_control", "implemented_contract", "role x resource matrix and tenant isolation tests"),
        ("change_management", "implemented_contract", "one logical change per commit; review gate"),
        ("audit_logging", "implemented_contract", "hash-chained audit log and SIEM export"),
        ("encryption", "implemented_contract", "local encryption, BYOK envelope contract, TLS"),
        ("incident_response", "template_ready", "incident and breach runbooks"),
        ("backup_and_dr", "contract_tested", "encrypted backup digest and restore drills"),
        ("vulnerability_management", "contract_tested", "red-team findings and regression fixtures"),
        ("secure_sdlc", "implemented_contract", "synthetic tests, no secrets, least privilege"),
        ("independent_pen_test", "external_pending", "independent pen test not yet performed"),
        ("iso27001_or_soc2_audit", "external_pending", "independent certification not yet performed"),
    ]
    return {
        "status": "internal-readiness-only",
        "certification_status": "not_certified",
        "certification_claim": "No ISO 27001 or SOC 2 certification is claimed until independently validated.",
        "items": [
            {"control": control, "status": status, "evidence": evidence}
            for control, status, evidence in items
        ],
    }


def compliance_pack() -> dict[str, Any]:
    return {
        "dpia": build_dpia_pack(),
        "subprocessors": subprocessor_list(),
        "incident_response": incident_response_runbook(),
        "breach_notification": breach_notification_runbook(),
        "readiness": readiness_checklist(),
        "certification_status": "not_certified",
    }


@dataclass(frozen=True)
class SecurityFinding:
    finding_id: str
    group_id: str
    school_id: str
    severity: str
    area: str
    title: str
    status: str
    recorded_by: str
    recorded_at: str
    remediation: str = ""
    evidence_ref: str = ""
    risk_acceptance_reason: str = ""
    risk_accepted_by: str = ""
    risk_acceptance_expires_at: str = ""
    closed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "severity": self.severity,
            "area": self.area,
            "title": self.title,
            "status": self.status,
            "remediation": self.remediation,
            "evidence_ref": self.evidence_ref,
            "risk_acceptance_reason": self.risk_acceptance_reason,
            "risk_accepted_by": self.risk_accepted_by,
            "risk_acceptance_expires_at": self.risk_acceptance_expires_at,
            "closed_at": self.closed_at,
        }


class SecurityProgramme:
    """Pen-test/red-team/vulnerability finding register with owner acceptance."""

    SEVERITIES = ("P0", "P1", "P2", "P3")

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._findings: dict[str, SecurityFinding] = {}
        self._counter = 0

    def record_finding(
        self,
        actor: ActorContext,
        *,
        severity: str,
        area: str,
        title: str,
        now: Optional[datetime] = None,
    ) -> SecurityFinding:
        ts = _aware(now, self._clock)
        _require_admin(actor, "recording a security finding")
        if severity not in self.SEVERITIES:
            raise ComplianceError("invalid severity", code="INVALID_INPUT")
        if not area.strip() or not title.strip():
            raise ComplianceError("area and title are required", code="INVALID_INPUT")
        self._counter += 1
        finding = SecurityFinding(
            finding_id=f"find_{self._counter:05d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            severity=severity,
            area=area.strip(),
            title=title.strip(),
            status="open",
            recorded_by=actor.actor_id,
            recorded_at=ts.isoformat(),
        )
        self._findings[finding.finding_id] = finding
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.finding_recorded",
            subject_id=finding.finding_id,
            payload={"severity": severity, "area": area.strip()},
            occurred_at=ts,
        )
        return finding

    def _find(self, actor: ActorContext, finding_id: str) -> SecurityFinding:
        finding = self._findings.get(finding_id)
        if finding is None or finding.group_id != actor.group_id or finding.school_id != actor.school_id:
            raise ComplianceError("finding not found", code="NOT_FOUND")
        return finding

    def close_finding(
        self,
        actor: ActorContext,
        *,
        finding_id: str,
        remediation: str,
        evidence_ref: str,
        now: Optional[datetime] = None,
    ) -> SecurityFinding:
        ts = _aware(now, self._clock)
        _require_admin(actor, "closing a security finding")
        if not remediation.strip() or not evidence_ref.strip():
            raise ComplianceError("remediation and evidence_ref are required", code="INVALID_INPUT")
        finding = self._find(actor, finding_id)
        updated = replace(
            finding,
            status="closed",
            remediation=remediation.strip(),
            evidence_ref=evidence_ref.strip(),
            closed_at=ts.isoformat(),
        )
        self._findings[finding_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.finding_closed",
            subject_id=finding_id,
            payload={"evidence_ref": evidence_ref.strip()},
            occurred_at=ts,
        )
        return updated

    def accept_risk(
        self,
        actor: ActorContext,
        *,
        finding_id: str,
        reason: str,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> SecurityFinding:
        ts = _aware(now, self._clock)
        _require_owner(actor, "accepting security risk")
        if not reason.strip():
            raise ComplianceError("risk acceptance requires a reason", code="INVALID_INPUT")
        if expires_at.tzinfo is None or expires_at <= ts or expires_at > ts + timedelta(days=180):
            raise ComplianceError(
                "risk acceptance must expire within 180 days", code="INVALID_INPUT"
            )
        finding = self._find(actor, finding_id)
        updated = replace(
            finding,
            status="risk_accepted",
            risk_acceptance_reason=reason.strip(),
            risk_accepted_by=actor.actor_id,
            risk_acceptance_expires_at=expires_at.isoformat(),
        )
        self._findings[finding_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="security.risk_accepted",
            subject_id=finding_id,
            payload={
                "reason": reason.strip(),
                "expires_at": expires_at.isoformat(),
                "severity": finding.severity,
            },
            occurred_at=ts,
        )
        return updated

    def findings(self, actor: ActorContext) -> tuple[SecurityFinding, ...]:
        _require_admin(actor, "viewing security findings")
        return tuple(
            sorted(
                (
                    f
                    for f in self._findings.values()
                    if f.group_id == actor.group_id and f.school_id == actor.school_id
                ),
                key=lambda f: f.finding_id,
            )
        )

    def _effective_status(self, finding: SecurityFinding, now: datetime) -> str:
        if finding.status == "risk_accepted":
            if datetime.fromisoformat(finding.risk_acceptance_expires_at) <= now:
                return "open"
        return finding.status

    def summary(self, actor: ActorContext, *, now: Optional[datetime] = None) -> dict[str, Any]:
        ts = _aware(now, self._clock)
        counts: dict[str, int] = {}
        blockers: list[str] = []
        for finding in self.findings(actor):
            status = self._effective_status(finding, ts)
            counts[status] = counts.get(status, 0) + 1
            if status == "open" and finding.severity in ("P0", "P1"):
                blockers.append(finding.finding_id)
        return {
            "total": len(self.findings(actor)),
            "statuses": counts,
            "release_blockers": blockers,
            "release_ready": not blockers,
        }


@dataclass(frozen=True)
class BackupRecord:
    backup_id: str
    group_id: str
    school_id: str
    backup_ref: str
    digest: str
    encrypted: bool
    key_ref: str
    created_at: str
    created_by: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "backup_ref": self.backup_ref,
            "digest": self.digest,
            "encrypted": self.encrypted,
            "key_ref": self.key_ref,
            "created_at": self.created_at,
            "created_by": self.created_by,
        }


@dataclass(frozen=True)
class DrDrillReport:
    drill_id: str
    backup_id: str
    restored_digest: str
    data_loss_minutes: float
    restore_minutes: float
    passed: bool
    blockers: tuple[str, ...]
    completed_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "drill_id": self.drill_id,
            "backup_id": self.backup_id,
            "restored_digest": self.restored_digest,
            "data_loss_minutes": self.data_loss_minutes,
            "restore_minutes": self.restore_minutes,
            "passed": self.passed,
            "blockers": list(self.blockers),
            "completed_at": self.completed_at,
        }


class DrDrillService:
    """Encrypted backup records and restore drills against RPO/RTO targets."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        rpo_minutes: float = 15.0,
        rto_hours: float = 4.0,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if rpo_minutes <= 0 or rto_hours <= 0:
            raise ComplianceError("RPO/RTO targets must be positive", code="CONFIG_ERROR")
        self._audit = audit
        self._rpo = float(rpo_minutes)
        self._rto = float(rto_hours)
        self._clock = clock
        self._backups: dict[str, BackupRecord] = {}
        self._drills: list[DrDrillReport] = []
        self._counter = 0

    def record_backup(
        self,
        actor: ActorContext,
        *,
        backup_ref: str,
        digest: str,
        encrypted: bool,
        key_ref: str,
        now: Optional[datetime] = None,
    ) -> BackupRecord:
        ts = _aware(now, self._clock)
        _require_admin(actor, "recording a backup")
        if not backup_ref.strip() or not digest.strip() or not key_ref.strip():
            raise ComplianceError("backup_ref, digest and key_ref are required", code="INVALID_INPUT")
        if not encrypted:
            raise ComplianceError("backups must be encrypted", code="ENCRYPTION_REQUIRED")
        self._counter += 1
        record = BackupRecord(
            backup_id=f"bak_{self._counter:05d}",
            group_id=actor.group_id,
            school_id=actor.school_id,
            backup_ref=backup_ref.strip(),
            digest=digest.strip(),
            encrypted=True,
            key_ref=key_ref.strip(),
            created_at=ts.isoformat(),
            created_by=actor.actor_id,
        )
        self._backups[record.backup_id] = record
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="dr.backup_recorded",
            subject_id=record.backup_id,
            payload={"backup_ref": record.backup_ref, "encrypted": True},
            occurred_at=ts,
        )
        return record

    def restore_drill(
        self,
        actor: ActorContext,
        *,
        backup_id: str,
        restored_digest: str,
        data_loss_minutes: float,
        restore_minutes: float,
        now: Optional[datetime] = None,
    ) -> DrDrillReport:
        ts = _aware(now, self._clock)
        _require_admin(actor, "running a restore drill")
        backup = self._backups.get(backup_id)
        if backup is None or backup.group_id != actor.group_id or backup.school_id != actor.school_id:
            raise ComplianceError("backup not found", code="NOT_FOUND")
        if data_loss_minutes < 0 or restore_minutes < 0:
            raise ComplianceError("drill measurements must be non-negative", code="INVALID_INPUT")
        blockers: list[str] = []
        if restored_digest != backup.digest:
            blockers.append("restored digest does not match backup digest")
        if data_loss_minutes > self._rpo:
            blockers.append(f"RPO exceeded ({data_loss_minutes} > {self._rpo} minutes)")
        if restore_minutes > self._rto * 60:
            blockers.append(f"RTO exceeded ({restore_minutes} > {self._rto * 60} minutes)")
        self._counter += 1
        report = DrDrillReport(
            drill_id=f"drill_{self._counter:05d}",
            backup_id=backup_id,
            restored_digest=restored_digest,
            data_loss_minutes=float(data_loss_minutes),
            restore_minutes=float(restore_minutes),
            passed=not blockers,
            blockers=tuple(blockers),
            completed_at=ts.isoformat(),
        )
        self._drills.append(report)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="dr.drill_completed" if report.passed else "dr.drill_failed",
            subject_id=report.drill_id,
            payload={
                "backup_id": backup_id,
                "passed": report.passed,
                "data_loss_minutes": report.data_loss_minutes,
                "restore_minutes": report.restore_minutes,
                "blockers": list(report.blockers),
            },
            occurred_at=ts,
        )
        return report

    def drills(self, actor: ActorContext) -> tuple[DrDrillReport, ...]:
        _require_admin(actor, "viewing DR drills")
        return tuple(self._drills)


@dataclass(frozen=True)
class RetentionPolicy:
    group_id: str
    school_id: str
    data_class: str
    retention_days: int
    updated_by: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_class": self.data_class,
            "retention_days": self.retention_days,
            "updated_by": self.updated_by,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class DeletionReceipt:
    receipt_id: str
    subject_hash: str
    scope: str
    stores: tuple[str, ...]
    approval_id: str
    deleted_at: str
    receipt_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "subject_hash": self.subject_hash,
            "scope": self.scope,
            "stores": list(self.stores),
            "approval_id": self.approval_id,
            "deleted_at": self.deleted_at,
            "receipt_digest": self.receipt_digest,
        }


class RetentionService:
    """Per-school retention policies, TTL purge and approval-gated deletion."""

    DATA_CLASSES = ("D0", "D1", "D2", "D3", "D4")

    def __init__(
        self,
        *,
        audit: AuditLog,
        approvals: ApprovalService,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._approvals = approvals
        self._clock = clock
        self._policies: dict[tuple[str, str, str], RetentionPolicy] = {}
        self._receipts: list[DeletionReceipt] = []
        self._counter = 0

    def set_policy(
        self,
        actor: ActorContext,
        *,
        data_class: str,
        retention_days: int,
        now: Optional[datetime] = None,
    ) -> RetentionPolicy:
        ts = _aware(now, self._clock)
        _require_admin(actor, "setting retention policy")
        if data_class not in self.DATA_CLASSES:
            raise ComplianceError("unknown data class", code="INVALID_INPUT")
        if not isinstance(retention_days, int) or not 30 <= retention_days <= 3650:
            raise ComplianceError("retention_days must be between 30 and 3650", code="INVALID_INPUT")
        policy = RetentionPolicy(
            group_id=actor.group_id,
            school_id=actor.school_id,
            data_class=data_class,
            retention_days=retention_days,
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        self._policies[(actor.group_id, actor.school_id, data_class)] = policy
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="retention.policy_updated",
            subject_id=data_class,
            payload={"retention_days": retention_days},
            occurred_at=ts,
        )
        return policy

    def policies(self, actor: ActorContext) -> tuple[RetentionPolicy, ...]:
        return tuple(
            sorted(
                (
                    p
                    for (g, s, _dc), p in self._policies.items()
                    if g == actor.group_id and s == actor.school_id
                ),
                key=lambda p: p.data_class,
            )
        )

    def ttl_eligible(
        self,
        actor: ActorContext,
        *,
        data_class: str,
        created_at: datetime,
        now: Optional[datetime] = None,
    ) -> bool:
        ts = _aware(now, self._clock)
        policy = self._policies.get((actor.group_id, actor.school_id, data_class))
        if policy is None:
            return False
        return ts >= created_at + timedelta(days=policy.retention_days)

    def purge_expired(
        self,
        actor: ActorContext,
        *,
        records: Sequence[Mapping[str, Any]],
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = _aware(now, self._clock)
        _require_admin(actor, "purging expired records")
        purged: list[str] = []
        retained: list[str] = []
        for record in records:
            record_id = str(record.get("id", ""))
            data_class = str(record.get("data_class", ""))
            created_raw = record.get("created_at")
            if not record_id or not isinstance(created_raw, datetime):
                raise ComplianceError("records need id, data_class and aware created_at", code="INVALID_INPUT")
            if self.ttl_eligible(actor, data_class=data_class, created_at=created_raw, now=ts):
                purged.append(record_id)
            else:
                retained.append(record_id)
        if purged:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="retention.ttl_purged",
                subject_id="ttl",
                payload={"purged_count": len(purged), "ids": purged},
                occurred_at=ts,
            )
        return {"purged": purged, "retained": retained, "purged_count": len(purged)}

    def request_deletion(
        self,
        actor: ActorContext,
        *,
        subject_ref: str,
        scope: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role("it_admin", "dpo"):
            raise ComplianceError(
                "deletion requests require IT admin or DPO", code="AUTHORIZATION_DENIED"
            )
        if not subject_ref.strip() or not scope.strip() or not reason.strip():
            raise ComplianceError("subject_ref, scope and reason are required", code="INVALID_INPUT")
        subject_hash = hashlib.sha256(subject_ref.strip().encode("utf-8")).hexdigest()
        try:
            return self._approvals.stage(
                actor,
                action_type="data_deletion",
                action_class=ActionClass.HIGH_STAKES,
                autonomy_level=AutonomyLevel.L5,
                payload={
                    "subject_hash": subject_hash,
                    "scope": scope.strip(),
                    "reason": reason.strip(),
                    "stores": ["memory", "knowledge_graph", "vector_index", "session"],
                },
                destination="internal:retention",
                recipients=(),
                idempotency_key=f"delete:{subject_hash[:16]}:{scope.strip()}",
                expires_at=ts.replace(microsecond=0) + timedelta(hours=24),
                recommendation="Erase subject data across stores and issue deletion receipt",
                now=ts,
            )
        except GateError as exc:
            raise ComplianceError(str(exc), code=exc.code) from exc

    def execute_deletion(
        self,
        actor: ActorContext,
        *,
        approval_id: str,
        stores: Sequence[str],
        now: Optional[datetime] = None,
    ) -> DeletionReceipt:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role("it_admin", "dpo"):
            raise ComplianceError("deletion execution requires IT admin or DPO", code="AUTHORIZATION_DENIED")
        try:
            approval = self._approvals.get(actor, approval_id)
        except GateError as exc:
            raise ComplianceError(str(exc), code=exc.code) from exc
        if approval.action_type != "data_deletion":
            raise ComplianceError("approval is not for data deletion", code="APPROVAL_MISMATCH")
        if approval.status is not ApprovalStatus.APPROVED:
            raise ComplianceError("deletion requires approved dual control", code="APPROVAL_REQUIRED")
        if len(set(approval.approver_ids)) < 2:
            raise ComplianceError("deletion requires two distinct approvers", code="DUAL_CONTROL_REQUIRED")
        normalized = tuple(sorted(set(str(s) for s in stores)))
        if not normalized:
            raise ComplianceError("at least one store is required", code="INVALID_INPUT")
        declared = set(approval.payload.get("stores", ()))
        unexpected = sorted(set(normalized) - declared)
        if unexpected:
            raise ComplianceError(
                f"stores were not approved: {unexpected}", code="STORES_NOT_APPROVED"
            )
        self._counter += 1
        digest = hashlib.sha256(
            f"{approval.payload['subject_hash']}|{approval.payload['scope']}|{','.join(normalized)}|{ts.isoformat()}".encode("utf-8")
        ).hexdigest()
        receipt = DeletionReceipt(
            receipt_id=f"del_{self._counter:05d}",
            subject_hash=approval.payload["subject_hash"],
            scope=approval.payload["scope"],
            stores=normalized,
            approval_id=approval_id,
            deleted_at=ts.isoformat(),
            receipt_digest=digest,
        )
        self._receipts.append(receipt)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="retention.deletion_completed",
            subject_id=receipt.receipt_id,
            payload={
                "subject_hash": receipt.subject_hash,
                "scope": receipt.scope,
                "stores": list(normalized),
                "approval_id": approval_id,
                "receipt_digest": digest,
            },
            occurred_at=ts,
        )
        return receipt

    def receipts(self, actor: ActorContext) -> tuple[DeletionReceipt, ...]:
        return tuple(self._receipts)


@dataclass(frozen=True)
class AuditExport:
    group_id: str
    school_id: str
    event_count: int
    first_seq: int
    last_seq: int
    digest: str
    generated_at: str
    lines: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "event_count": self.event_count,
            "first_seq": self.first_seq,
            "last_seq": self.last_seq,
            "digest": self.digest,
            "generated_at": self.generated_at,
        }


class AuditExportService:
    """Hash-verified tenant audit export for SIEM ingestion (NDJSON)."""

    def __init__(self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock

    def export_ndjson(
        self,
        actor: ActorContext,
        *,
        school_id: str,
        after_seq: int = 0,
        now: Optional[datetime] = None,
    ) -> AuditExport:
        ts = _aware(now, self._clock)
        if actor.actor_type != "staff" or not actor.has_role("it_admin", "dpo", "auditor"):
            raise ComplianceError("audit export requires IT admin, DPO or auditor", code="AUTHORIZATION_DENIED")
        if school_id != actor.school_id:
            raise TenantViolation("cross-tenant audit export denied")
        if after_seq < 0:
            raise ComplianceError("after_seq must be non-negative", code="INVALID_INPUT")
        if not self._audit.verify_chain(
            group_id=actor.group_id, school_id=school_id
        ):
            raise ComplianceError("audit chain verification failed", code="AUDIT_CHAIN_BROKEN")
        events = [
            event
            for event in self._audit.for_tenant(actor.group_id, school_id)
            if event.seq > after_seq
        ]
        lines = tuple(
            json.dumps(event.to_dict(), sort_keys=True, separators=(",", ":"))
            for event in events
        )
        digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
        export = AuditExport(
            group_id=actor.group_id,
            school_id=school_id,
            event_count=len(events),
            first_seq=events[0].seq if events else after_seq,
            last_seq=events[-1].seq if events else after_seq,
            digest=digest,
            generated_at=ts.isoformat(),
            lines=lines,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=school_id,
            actor_id=actor.actor_id,
            event_type="audit.exported",
            subject_id="siem_export",
            payload={
                "event_count": export.event_count,
                "first_seq": export.first_seq,
                "last_seq": export.last_seq,
                "digest": digest,
                "after_seq": after_seq,
            },
            occurred_at=ts,
        )
        return export
