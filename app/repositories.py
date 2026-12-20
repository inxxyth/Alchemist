"""PostgreSQL repositories for the Phase 5 first vertical slice (P5.4).

Thin persistence adapters over the existing Phase 0-4 domain contracts.  They
do not re-implement Gate, evidence, CSDM, skill or proactive business rules:
objects are validated/serialised using the domain types and rules in gate/,
data/ and domain_engines/, then persisted through psycopg 3 with parameterised
SQL.  Every query runs through app.db.tenant_cursor so transaction-local RLS
context is always set; every query also carries explicit tenant predicates.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

import psycopg
from psycopg.types.json import Jsonb

from alan_platform.tenancy import ActorContext, TenantViolation
from app.db import tenant_cursor
from data.csdm.metrics import MetricDefinition, MetricResult
from data.csdm.schema import CANONICAL_ENTITY_NAMES
from data.pipeline.pipeline import DataHealth
from domain_engines.proactive.engine import CaseDecision, CaseRecord, CaseState
from domain_engines.proactive.today import Signal, Task, TodayCard, TodayView
from domain_engines.skills.engine import SkillPackage, SkillRecord
from domain_engines.skills.marketplace import MarketplacePack
from gate import audit as audit_contract
from gate.approvals import (
    Approval,
    ApprovalStatus,
    ContentHashMismatch,
    GateError,
    canonical_json,
    compute_content_hash,
)
from gate.audit import AuditError, AuditEvent, GENESIS_HASH
from gate.evidence import EvidenceItem, EvidenceLedger
from gate.outbox import OutboxError, OutboxRecord, OutboxStatus

__all__ = [
    "ApprovalDecision",
    "ApprovalRepository",
    "AuditRepository",
    "CsdmRepository",
    "EnterpriseRepositories",
    "EvidenceRepository",
    "MarketplacePackRecord",
    "OutboxRepository",
    "ProactiveRepository",
    "RepositoryConflict",
    "RepositoryDataError",
    "RepositoryError",
    "RepositoryNotFound",
    "RepositoryTenantError",
    "ServiceIdentityRecord",
    "ServiceIdentityRepository",
    "SkillsRepository",
    "StoredBronzeBatch",
    "StoredCsdmEntity",
    "StoredDataHealth",
    "StoredMetricDefinition",
    "StoredMetricResult",
    "StoredOutboxEntry",
    "StoredProactiveSignal",
    "StoredSkillEval",
    "StoredSkillTelemetry",
    "StoredTodayBrief",
    "StoredWatermark",
    "verify_audit_chain",
]


# --------------------------------------------------------------------------
# Safe typed errors and helpers
# --------------------------------------------------------------------------


class RepositoryError(RuntimeError):
    """Persistence failure carrying a stable code and plain-English message."""

    def __init__(self, message: str, *, code: str = "REPOSITORY_ERROR") -> None:
        if not isinstance(message, str) or not message.strip():
            raise ValueError("Repository errors need a plain-language message.")
        super().__init__(message)
        self.code = code


class RepositoryConflict(RepositoryError):
    def __init__(self, message: str = "A record with the same identifier already exists.") -> None:
        super().__init__(message, code="CONFLICT")


class RepositoryNotFound(RepositoryError):
    def __init__(self, message: str = "The requested record was not found in this school tenant.") -> None:
        super().__init__(message, code="NOT_FOUND")


class RepositoryDataError(RepositoryError):
    def __init__(self, message: str = "The stored record is incomplete or malformed.") -> None:
        super().__init__(message, code="INVALID_STORED_DATA")


class RepositoryTenantError(TenantViolation):
    """Cross-tenant access denied with a plain-language message."""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normal_json(value: Any) -> Any:
    return json.loads(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str))


def _utc(ts: datetime | str, *, field_name: str = "timestamp") -> datetime:
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts)
        except ValueError as exc:
            raise RepositoryDataError(f"The {field_name} is not a valid ISO timestamp.") from exc
    if not isinstance(ts, datetime):
        raise RepositoryDataError(f"The {field_name} must be a timestamp.")
    if ts.tzinfo is None:
        raise RepositoryDataError(f"The {field_name} must include a timezone.")
    return ts.astimezone(timezone.utc)


def _utc_optional(value: datetime | str | None, *, field_name: str = "timestamp") -> datetime | None:
    if value is None or value == "":
        return None
    return _utc(value, field_name=field_name)


def _parse_dt(value: Any, *, field_name: str = "timestamp") -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise RepositoryDataError(f"The {field_name} is not a valid ISO timestamp.") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    raise RepositoryDataError(f"The {field_name} is missing or malformed.")


def _parse_date(value: Any, *, field_name: str = "date") -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError as exc:
            raise RepositoryDataError(f"The {field_name} is not a valid date.") from exc
    raise RepositoryDataError(f"The {field_name} is not a valid date.")


def _fetchall(cur: psycopg.Cursor[Any], sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    cur.execute(sql, tuple(params))
    if cur.description is None:
        return []
    columns = [desc.name for desc in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def _fetchone(cur: psycopg.Cursor[Any], sql: str, params: Sequence[Any] = ()) -> Optional[dict[str, Any]]:
    rows = _fetchall(cur, sql, params)
    return rows[0] if rows else None


@contextmanager
def _db_errors() -> Iterator[None]:
    try:
        yield
    except (RepositoryError, RepositoryTenantError, TenantViolation):
        raise
    except psycopg.errors.InsufficientPrivilege as exc:
        raise RepositoryTenantError(
            "This action is not allowed for the current school tenant."
        ) from exc
    except psycopg.errors.UniqueViolation as exc:
        raise RepositoryConflict() from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise RepositoryError(
            "A referenced record was not found in this school tenant.",
            code="REFERENCE_MISSING",
        ) from exc
    except psycopg.errors.RaiseException as exc:
        raise RepositoryError(
            "The database rejected this change.", code="DATABASE_REJECTED"
        ) from exc
    except psycopg.Error as exc:
        raise RepositoryError("The database operation could not be completed.") from exc


class _TenantRepository:
    def __init__(
        self,
        conn: psycopg.Connection[Any],
        *,
        group_id: str,
        school_id: str,
        cursor: Optional[psycopg.Cursor[Any]] = None,
    ) -> None:
        if not isinstance(group_id, str) or not group_id.strip():
            raise RepositoryError("A group tenant is required.", code="TENANT_REQUIRED")
        if not isinstance(school_id, str) or not school_id.strip():
            raise RepositoryError("A school tenant is required.", code="TENANT_REQUIRED")
        self._conn = conn
        self.group_id = group_id
        self.school_id = school_id
        self._cursor = cursor

    @contextmanager
    def _cur(self) -> Iterator[psycopg.Cursor[Any]]:
        if self._cursor is not None:
            yield self._cursor
            return
        with tenant_cursor(self._conn, self.group_id, self.school_id) as cur:
            yield cur

    def _require_tenant(self, group_id: str, school_id: str) -> None:
        if group_id != self.group_id or school_id != self.school_id:
            raise RepositoryTenantError("This record belongs to a different school tenant.")


# --------------------------------------------------------------------------
# Gate approvals, decisions and tokens
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ApprovalDecision:
    decision_id: str
    approval_id: str
    actor_id: str
    decision: str
    reason: str
    content_hash: str
    decided_at: datetime


@dataclass(frozen=True)
class StoredApprovalToken:
    token_hash: str
    approval_id: str
    content_hash: str
    idempotency_key: str
    action_type: str
    issued_at: datetime
    expires_at: datetime
    consumed_at: Optional[datetime]


class ApprovalRepository(_TenantRepository):
    """Persists Gate Approval objects, decisions and hashed approval tokens."""

    _COLUMNS = (
        "approval_id, group_id, school_id, action_type, action_class, autonomy_level, "
        "proposer_actor_id, payload, content_hash, destination, recipients, evidence_ids, "
        "metric_definitions, policy_checks, recommendation, risk_notes, expires_at, status, "
        "approver_ids, decision_reason, decision_at, approval_token_hash, idempotency_key, "
        "requires_dual_approval, required_approver_roles, version, created_at, updated_at"
    )

    def _row_to_approval(self, row: Mapping[str, Any]) -> Approval:
        payload = _normal_json(dict(row["payload"] or {}))
        content_hash = str(row["content_hash"])
        recomputed = compute_content_hash(
            action_type=str(row["action_type"]),
            payload=payload,
            destination=str(row["destination"] or ""),
            recipients=tuple(str(r) for r in (row["recipients"] or [])),
        )
        if recomputed != content_hash:
            raise ContentHashMismatch("approval content changed after staging")
        try:
            action_class = row["action_class"]
            from gate.action_classifier import ActionClass, AutonomyLevel

            parsed_class = ActionClass(action_class)
            parsed_autonomy = AutonomyLevel[str(row["autonomy_level"])]
            parsed_status = ApprovalStatus(str(row["status"]))
        except Exception as exc:
            raise RepositoryDataError("The stored approval has unrecognised enum values.") from exc
        risk_raw = row["risk_notes"]
        risk_notes = tuple(str(risk_raw).splitlines()) if risk_raw else ()
        expires_at = row["expires_at"]
        if expires_at is None:
            raise RepositoryDataError("The stored approval is missing an expiry time.")
        return Approval(
            id=str(row["approval_id"]),
            group_id=str(row["group_id"]),
            school_id=str(row["school_id"]),
            action_type=str(row["action_type"]),
            action_class=parsed_class,
            autonomy_level=parsed_autonomy,
            proposer_actor_id=str(row["proposer_actor_id"]),
            payload=payload,
            content_hash=content_hash,
            destination=str(row["destination"] or ""),
            recipients=tuple(str(r) for r in (row["recipients"] or [])),
            evidence_ids=tuple(str(e) for e in (row["evidence_ids"] or [])),
            metric_definitions=tuple(dict(m) for m in (row["metric_definitions"] or [])),
            policy_checks=tuple(dict(p) for p in (row["policy_checks"] or [])),
            recommendation=str(row["recommendation"] or ""),
            risk_notes=risk_notes,
            expires_at=_parse_dt(expires_at, field_name="approval expiry"),
            status=parsed_status,
            approver_ids=[str(a) for a in (row["approver_ids"] or [])],
            decision_reason=str(row["decision_reason"] or ""),
            decision_at=_parse_dt(row["decision_at"], field_name="decision time")
            if row["decision_at"] is not None
            else None,
            approval_token=None,
            idempotency_key=str(row["idempotency_key"]),
            created_at=_parse_dt(row["created_at"], field_name="approval created time")
            if row["created_at"] is not None
            else None,
            updated_at=_parse_dt(row["updated_at"], field_name="approval updated time")
            if row["updated_at"] is not None
            else None,
            version=int(row["version"] or 1),
            requires_dual_approval=bool(row["requires_dual_approval"]),
            required_approver_roles=tuple(
                str(r) for r in (row["required_approver_roles"] or [])
            ),
        )

    def _get_row(self, cur: psycopg.Cursor[Any], approval_id: str) -> Optional[dict[str, Any]]:
        return _fetchone(
            cur,
            f"SELECT {self._COLUMNS} FROM ent_approval_action "
            "WHERE group_id = %s AND school_id = %s AND approval_id = %s",
            (self.group_id, self.school_id, approval_id),
        )

    def stage(self, approval: Approval, *, now: Optional[datetime] = None) -> Approval:
        self._require_tenant(approval.group_id, approval.school_id)
        if approval.status is not ApprovalStatus.PENDING_HUMAN_APPROVAL:
            raise RepositoryError(
                "New approvals must be staged for human approval.",
                code="APPROVAL_GATE_REQUIRED",
            )
        if approval.approval_token is not None:
            raise RepositoryError(
                "A staged approval cannot carry an approval token yet.",
                code="APPROVAL_GATE_REQUIRED",
            )
        payload = _normal_json(dict(approval.payload))
        computed = compute_content_hash(
            action_type=approval.action_type,
            payload=payload,
            destination=approval.destination,
            recipients=approval.recipients,
        )
        if computed != approval.content_hash:
            raise ContentHashMismatch()
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        created_at = _utc(approval.created_at or ts_now, field_name="approval created time")
        updated_at = _utc(approval.updated_at or created_at, field_name="approval updated time")
        expires_at = _utc(approval.expires_at, field_name="approval expiry")
        risk_text = "\n".join(approval.risk_notes) if approval.risk_notes else None

        with _db_errors():
            with self._cur() as cur:
                existing_idem = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_approval_action "
                    "WHERE group_id = %s AND school_id = %s AND idempotency_key = %s",
                    (self.group_id, self.school_id, approval.idempotency_key),
                )
                if existing_idem is not None:
                    existing = self._row_to_approval(existing_idem)
                    if existing.content_hash != computed:
                        raise GateError(
                            "idempotency key already used for different content",
                            code="IDEMPOTENCY_CONFLICT",
                        )
                    return existing
                existing_id = self._get_row(cur, approval.id)
                if existing_id is not None:
                    raise RepositoryConflict(
                        "An approval with this identifier already exists."
                    )
                cur.execute(
                    "INSERT INTO ent_approval_action ("
                    "approval_id, group_id, school_id, action_type, action_class, "
                    "autonomy_level, proposer_actor_id, payload, content_hash, destination, "
                    "recipients, evidence_ids, metric_definitions, policy_checks, "
                    "recommendation, risk_notes, expires_at, status, approver_ids, "
                    "decision_reason, decision_at, approval_token_hash, idempotency_key, "
                    "requires_dual_approval, required_approver_roles, version, created_at, "
                    "updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        approval.id,
                        self.group_id,
                        self.school_id,
                        approval.action_type,
                        approval.action_class.value,
                        approval.autonomy_level.name,
                        approval.proposer_actor_id,
                        Jsonb(payload),
                        computed,
                        approval.destination,
                        Jsonb(list(approval.recipients)),
                        Jsonb(list(approval.evidence_ids)),
                        Jsonb([dict(m) for m in approval.metric_definitions]),
                        Jsonb([dict(p) for p in approval.policy_checks]),
                        approval.recommendation,
                        risk_text,
                        expires_at,
                        approval.status.value,
                        Jsonb(list(approval.approver_ids)),
                        approval.decision_reason,
                        approval.decision_at,
                        None,
                        approval.idempotency_key,
                        approval.requires_dual_approval,
                        Jsonb(list(approval.required_approver_roles)),
                        approval.version,
                        created_at,
                        updated_at,
                    ),
                )
                row = self._get_row(cur, approval.id)
                if row is None:
                    raise RepositoryError("The approval could not be persisted.")
                return self._row_to_approval(row)

    def save(self, approval: Approval, *, now: Optional[datetime] = None) -> Approval:
        """Persist a state change (decision, edit, approval) for an existing approval."""
        self._require_tenant(approval.group_id, approval.school_id)
        payload = _normal_json(dict(approval.payload))
        computed = compute_content_hash(
            action_type=approval.action_type,
            payload=payload,
            destination=approval.destination,
            recipients=approval.recipients,
        )
        if computed != approval.content_hash:
            raise ContentHashMismatch()
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        updated_at = _utc(approval.updated_at or ts_now, field_name="approval updated time")
        expires_at = _utc(approval.expires_at, field_name="approval expiry")
        risk_text = "\n".join(approval.risk_notes) if approval.risk_notes else None

        with _db_errors():
            with self._cur() as cur:
                existing_row = self._get_row(cur, approval.id)
                if existing_row is None:
                    raise RepositoryNotFound(
                        "Approval was not found in this school tenant."
                    )
                existing = self._row_to_approval(existing_row)
                if existing.content_hash != approval.content_hash:
                    if not (
                        approval.version > existing.version
                        and approval.status is ApprovalStatus.DRAFT
                    ):
                        raise ContentHashMismatch("approval content changed after staging")
                if approval.version < existing.version:
                    raise RepositoryError(
                        "The approval version cannot move backwards.",
                        code="STALE_VERSION",
                    )

                token_hash_value = existing_row["approval_token_hash"]
                if approval.approval_token is not None:
                    if approval.status is not ApprovalStatus.APPROVED:
                        raise RepositoryError(
                            "Only approved actions may carry an approval token.",
                            code="APPROVAL_GATE_REQUIRED",
                        )
                    token_hash_value = _sha256(approval.approval_token)
                    issued_at = _utc(
                        approval.decision_at or updated_at,
                        field_name="approval token issue time",
                    )
                    existing_token = _fetchone(
                        cur,
                        "SELECT token_hash, approval_id, group_id, school_id "
                        "FROM ent_approval_token WHERE token_hash = %s",
                        (token_hash_value,),
                    )
                    if existing_token is None:
                        cur.execute(
                            "INSERT INTO ent_approval_token (token_hash, group_id, school_id, "
                            "approval_id, content_hash, idempotency_key, action_type, issued_at, "
                            "expires_at, consumed_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (
                                token_hash_value,
                                self.group_id,
                                self.school_id,
                                approval.id,
                                approval.content_hash,
                                approval.idempotency_key,
                                approval.action_type,
                                issued_at,
                                expires_at,
                                None,
                            ),
                        )
                    elif existing_token["approval_id"] != approval.id:
                        raise RepositoryConflict(
                            "That approval token is already bound to another approval."
                        )
                elif approval.status is not ApprovalStatus.APPROVED:
                    token_hash_value = None

                cur.execute(
                    "UPDATE ent_approval_action SET action_type = %s, action_class = %s, "
                    "autonomy_level = %s, proposer_actor_id = %s, payload = %s, "
                    "content_hash = %s, destination = %s, recipients = %s, evidence_ids = %s, "
                    "metric_definitions = %s, policy_checks = %s, recommendation = %s, "
                    "risk_notes = %s, expires_at = %s, status = %s, approver_ids = %s, "
                    "decision_reason = %s, decision_at = %s, approval_token_hash = %s, "
                    "idempotency_key = %s, requires_dual_approval = %s, "
                    "required_approver_roles = %s, version = %s, updated_at = %s "
                    "WHERE group_id = %s AND school_id = %s AND approval_id = %s",
                    (
                        approval.action_type,
                        approval.action_class.value,
                        approval.autonomy_level.name,
                        approval.proposer_actor_id,
                        Jsonb(payload),
                        computed,
                        approval.destination,
                        Jsonb(list(approval.recipients)),
                        Jsonb(list(approval.evidence_ids)),
                        Jsonb([dict(m) for m in approval.metric_definitions]),
                        Jsonb([dict(p) for p in approval.policy_checks]),
                        approval.recommendation,
                        risk_text,
                        expires_at,
                        approval.status.value,
                        Jsonb(list(approval.approver_ids)),
                        approval.decision_reason,
                        approval.decision_at,
                        token_hash_value,
                        approval.idempotency_key,
                        approval.requires_dual_approval,
                        Jsonb(list(approval.required_approver_roles)),
                        approval.version,
                        updated_at,
                        self.group_id,
                        self.school_id,
                        approval.id,
                    ),
                )
                row = self._get_row(cur, approval.id)
                if row is None:
                    raise RepositoryError("The approval could not be updated.")
                return self._row_to_approval(row)

    def get(self, approval_id: str) -> Optional[Approval]:
        with _db_errors():
            with self._cur() as cur:
                row = self._get_row(cur, approval_id)
                return self._row_to_approval(row) if row is not None else None

    def get_by_idempotency_key(self, idempotency_key: str) -> Optional[Approval]:
        if not isinstance(idempotency_key, str) or not idempotency_key:
            return None
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_approval_action "
                    "WHERE group_id = %s AND school_id = %s AND idempotency_key = %s",
                    (self.group_id, self.school_id, idempotency_key),
                )
                return self._row_to_approval(row) if row is not None else None

    def next_id(self) -> str:
        with _db_errors():
            with self._cur() as cur:
                row = cur.execute("SELECT nextval('ent_approval_id_seq')").fetchone()
                if row is None:
                    raise RepositoryError("The approval identifier could not be allocated.")
                return f"apr_{int(row[0]):06d}"

    def list_pending(self) -> tuple[Approval, ...]:
        return self._list(status=ApprovalStatus.PENDING_HUMAN_APPROVAL.value)

    def list_all(self) -> tuple[Approval, ...]:
        return self._list()

    def _list(self, *, status: Optional[str] = None) -> tuple[Approval, ...]:
        sql = (
            f"SELECT {self._COLUMNS} FROM ent_approval_action "
            "WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if status is not None:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY approval_id"
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(cur, sql, params)
                return tuple(self._row_to_approval(row) for row in rows)

    def record_decision(
        self,
        approval_id: str,
        *,
        actor_id: str,
        decision: str,
        reason: str = "",
        content_hash: Optional[str] = None,
        decided_at: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> ApprovalDecision:
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise RepositoryError("A decision needs a named actor.", code="INVALID_INPUT")
        if not isinstance(decision, str) or not decision.strip():
            raise RepositoryError("A decision needs a decision value.", code="INVALID_INPUT")
        ts = _utc(decided_at or now or datetime.now(timezone.utc), field_name="decision time")
        with _db_errors():
            with self._cur() as cur:
                row = self._get_row(cur, approval_id)
                if row is None:
                    raise RepositoryNotFound("Approval was not found in this school tenant.")
                stored_hash = str(row["content_hash"])
                recomputed = compute_content_hash(
                    action_type=str(row["action_type"]),
                    payload=_normal_json(dict(row["payload"] or {})),
                    destination=str(row["destination"] or ""),
                    recipients=tuple(str(r) for r in (row["recipients"] or [])),
                )
                if recomputed != stored_hash:
                    raise ContentHashMismatch("approval content changed after staging")
                if content_hash is not None and content_hash != stored_hash:
                    raise ContentHashMismatch(
                        "approval decision does not match the approval content"
                    )
                decision_id = "dec_" + _sha256(
                    canonical_json(
                        {
                            "group_id": self.group_id,
                            "school_id": self.school_id,
                            "approval_id": approval_id,
                            "actor_id": actor_id,
                            "decision": decision,
                            "content_hash": stored_hash,
                            "decided_at": ts.isoformat(),
                        }
                    )
                )[:24]
                existing = _fetchone(
                    cur,
                    "SELECT decision_id, approval_id, actor_id, decision, reason, "
                    "content_hash, decided_at FROM ent_approval_decision "
                    "WHERE group_id = %s AND school_id = %s AND decision_id = %s",
                    (self.group_id, self.school_id, decision_id),
                )
                if existing is None:
                    cur.execute(
                        "INSERT INTO ent_approval_decision (decision_id, group_id, school_id, "
                        "approval_id, actor_id, decision, reason, content_hash, decided_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            decision_id,
                            self.group_id,
                            self.school_id,
                            approval_id,
                            actor_id,
                            decision,
                            reason,
                            stored_hash,
                            ts,
                        ),
                    )
                    existing = _fetchone(
                        cur,
                        "SELECT decision_id, approval_id, actor_id, decision, reason, "
                        "content_hash, decided_at FROM ent_approval_decision "
                        "WHERE group_id = %s AND school_id = %s AND decision_id = %s",
                        (self.group_id, self.school_id, decision_id),
                    )
                assert existing is not None
                return ApprovalDecision(
                    decision_id=str(existing["decision_id"]),
                    approval_id=str(existing["approval_id"]),
                    actor_id=str(existing["actor_id"]),
                    decision=str(existing["decision"]),
                    reason=str(existing["reason"] or ""),
                    content_hash=str(existing["content_hash"]),
                    decided_at=_parse_dt(existing["decided_at"], field_name="decision time"),
                )

    def decisions(self, approval_id: str) -> tuple[ApprovalDecision, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    "SELECT decision_id, approval_id, actor_id, decision, reason, "
                    "content_hash, decided_at FROM ent_approval_decision "
                    "WHERE group_id = %s AND school_id = %s AND approval_id = %s "
                    "ORDER BY decided_at, decision_id",
                    (self.group_id, self.school_id, approval_id),
                )
                return tuple(
                    ApprovalDecision(
                        decision_id=str(row["decision_id"]),
                        approval_id=str(row["approval_id"]),
                        actor_id=str(row["actor_id"]),
                        decision=str(row["decision"]),
                        reason=str(row["reason"] or ""),
                        content_hash=str(row["content_hash"]),
                        decided_at=_parse_dt(row["decided_at"], field_name="decision time"),
                    )
                    for row in rows
                )

    def approval_token_hash(self, approval_id: str) -> Optional[str]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT approval_token_hash FROM ent_approval_action "
                    "WHERE group_id = %s AND school_id = %s AND approval_id = %s",
                    (self.group_id, self.school_id, approval_id),
                )
                if row is None or row["approval_token_hash"] is None:
                    return None
                return str(row["approval_token_hash"])

    def get_token(self, token_hash: str) -> Optional[StoredApprovalToken]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT token_hash, approval_id, content_hash, idempotency_key, action_type, "
                    "issued_at, expires_at, consumed_at FROM ent_approval_token "
                    "WHERE group_id = %s AND school_id = %s AND token_hash = %s",
                    (self.group_id, self.school_id, token_hash),
                )
                if row is None:
                    return None
                return StoredApprovalToken(
                    token_hash=str(row["token_hash"]),
                    approval_id=str(row["approval_id"]),
                    content_hash=str(row["content_hash"]),
                    idempotency_key=str(row["idempotency_key"]),
                    action_type=str(row["action_type"]),
                    issued_at=_parse_dt(row["issued_at"], field_name="token issue time"),
                    expires_at=_parse_dt(row["expires_at"], field_name="token expiry"),
                    consumed_at=_parse_dt(row["consumed_at"], field_name="token consumption time")
                    if row["consumed_at"] is not None
                    else None,
                )


# --------------------------------------------------------------------------
# Gate outbox
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredOutboxEntry:
    record: OutboxRecord
    next_attempt_at: Optional[datetime]
    dead_letter: bool
    created_at: Optional[datetime]
    updated_at: Optional[datetime]


class OutboxRepository(_TenantRepository):
    _COLUMNS = (
        "outbox_id, group_id, school_id, approval_id, action_type, action_class, "
        "idempotency_key, status, attempts, max_attempts, result, last_error, "
        "next_attempt_at, dead_letter, compensation_note, created_at, updated_at"
    )

    def _entry_from_row(self, row: Mapping[str, Any]) -> StoredOutboxEntry:
        try:
            status = OutboxStatus(str(row["status"]))
        except ValueError as exc:
            raise RepositoryDataError("The stored outbox status is not recognised.") from exc
        record = OutboxRecord(
            id=str(row["outbox_id"]),
            group_id=str(row["group_id"]),
            school_id=str(row["school_id"]),
            approval_id=str(row["approval_id"]),
            action_type=str(row["action_type"]),
            action_class=str(row["action_class"]),
            idempotency_key=str(row["idempotency_key"]),
            status=status,
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            result=row["result"],
            last_error=row["last_error"],
            created_at=_parse_dt(row["created_at"], field_name="outbox created time")
            if row["created_at"] is not None
            else None,
            updated_at=_parse_dt(row["updated_at"], field_name="outbox updated time")
            if row["updated_at"] is not None
            else None,
            compensation_note=str(row["compensation_note"] or ""),
        )
        return StoredOutboxEntry(
            record=record,
            next_attempt_at=_parse_dt(row["next_attempt_at"], field_name="next attempt time")
            if row["next_attempt_at"] is not None
            else None,
            dead_letter=bool(row["dead_letter"]),
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    def _row_by_idem(
        self,
        cur: psycopg.Cursor[Any],
        approval_id: str,
        idempotency_key: str,
    ) -> Optional[dict[str, Any]]:
        return _fetchone(
            cur,
            f"SELECT {self._COLUMNS} FROM ent_action_outbox "
            "WHERE group_id = %s AND school_id = %s AND approval_id = %s "
            "AND idempotency_key = %s",
            (self.group_id, self.school_id, approval_id, idempotency_key),
        )

    def _row_by_id(self, cur: psycopg.Cursor[Any], outbox_id: str) -> Optional[dict[str, Any]]:
        return _fetchone(
            cur,
            f"SELECT {self._COLUMNS} FROM ent_action_outbox "
            "WHERE group_id = %s AND school_id = %s AND outbox_id = %s",
            (self.group_id, self.school_id, outbox_id),
        )

    def save(
        self,
        record: OutboxRecord,
        *,
        next_attempt_at: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> OutboxRecord:
        self._require_tenant(record.group_id, record.school_id)
        if not record.id or not record.approval_id or not record.idempotency_key:
            raise RepositoryError(
                "Outbox records need an identifier, approval and idempotency key.",
                code="INVALID_INPUT",
            )
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        created_at = _utc(record.created_at or ts_now, field_name="outbox created time")
        updated_at = _utc(record.updated_at or ts_now, field_name="outbox updated time")
        next_at = _utc_optional(next_attempt_at, field_name="next attempt time")
        dead = record.status is OutboxStatus.DEAD_LETTER

        with _db_errors():
            with self._cur() as cur:
                same_key_any = _fetchone(
                    cur,
                    "SELECT outbox_id, approval_id FROM ent_action_outbox "
                    "WHERE group_id = %s AND school_id = %s AND idempotency_key = %s",
                    (self.group_id, self.school_id, record.idempotency_key),
                )
                if same_key_any is not None and same_key_any["approval_id"] != record.approval_id:
                    raise OutboxError(
                        "idempotency key belongs to a different approval",
                        code="IDEMPOTENCY_CONFLICT",
                    )
                existing_row = self._row_by_idem(cur, record.approval_id, record.idempotency_key)
                if existing_row is not None:
                    existing = self._entry_from_row(existing_row)
                    if existing.record.status is OutboxStatus.SUCCEEDED:
                        # Replay-safe: return the stored result without overwriting it.
                        return existing.record
                    if existing.record.id != record.id:
                        raise RepositoryConflict(
                            "Outbox record identifier does not match the stored action."
                        )
                    cur.execute(
                        "UPDATE ent_action_outbox SET action_type = %s, action_class = %s, "
                        "status = %s, attempts = %s, max_attempts = %s, result = %s, "
                        "last_error = %s, next_attempt_at = %s, dead_letter = %s, "
                        "compensation_note = %s, updated_at = %s "
                        "WHERE group_id = %s AND school_id = %s AND outbox_id = %s",
                        (
                            record.action_type,
                            record.action_class,
                            record.status.value,
                            record.attempts,
                            record.max_attempts,
                            Jsonb(record.result) if record.result is not None else None,
                            record.last_error,
                            next_at,
                            dead,
                            record.compensation_note,
                            updated_at,
                            self.group_id,
                            self.school_id,
                            existing.record.id,
                        ),
                    )
                    row = self._row_by_id(cur, existing.record.id)
                    if row is None:
                        raise RepositoryError("The outbox record could not be updated.")
                    return self._entry_from_row(row).record

                if self._row_by_id(cur, record.id) is not None:
                    raise RepositoryConflict(
                        "An outbox record with this identifier already exists."
                    )
                cur.execute(
                    "INSERT INTO ent_action_outbox (outbox_id, group_id, school_id, "
                    "approval_id, action_type, action_class, idempotency_key, status, "
                    "attempts, max_attempts, result, last_error, next_attempt_at, "
                    "dead_letter, compensation_note, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        record.id,
                        self.group_id,
                        self.school_id,
                        record.approval_id,
                        record.action_type,
                        record.action_class,
                        record.idempotency_key,
                        record.status.value,
                        record.attempts,
                        record.max_attempts,
                        Jsonb(record.result) if record.result is not None else None,
                        record.last_error,
                        next_at,
                        dead,
                        record.compensation_note,
                        created_at,
                        updated_at,
                    ),
                )
                row = self._row_by_id(cur, record.id)
                if row is None:
                    raise RepositoryError("The outbox record could not be persisted.")
                return self._entry_from_row(row).record

    def next_id(self) -> str:
        with _db_errors():
            with self._cur() as cur:
                row = cur.execute("SELECT nextval('ent_action_outbox_id_seq')").fetchone()
                if row is None:
                    raise RepositoryError("The outbox identifier could not be allocated.")
                return f"out_{int(row[0]):06d}"

    def get_entry(self, outbox_id: str) -> Optional[StoredOutboxEntry]:
        with _db_errors():
            with self._cur() as cur:
                row = self._row_by_id(cur, outbox_id)
                return self._entry_from_row(row) if row is not None else None

    def get(self, outbox_id: str) -> Optional[OutboxRecord]:
        entry = self.get_entry(outbox_id)
        return entry.record if entry is not None else None

    def get_entry_by_idempotency(
        self, approval_id: str, idempotency_key: str
    ) -> Optional[StoredOutboxEntry]:
        with _db_errors():
            with self._cur() as cur:
                row = self._row_by_idem(cur, approval_id, idempotency_key)
                return self._entry_from_row(row) if row is not None else None

    def get_by_idempotency(
        self, approval_id: str, idempotency_key: str
    ) -> Optional[OutboxRecord]:
        entry = self.get_entry_by_idempotency(approval_id, idempotency_key)
        return entry.record if entry is not None else None

    def list_entries(self) -> tuple[StoredOutboxEntry, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_action_outbox "
                    "WHERE group_id = %s AND school_id = %s ORDER BY outbox_id",
                    (self.group_id, self.school_id),
                )
                return tuple(self._entry_from_row(row) for row in rows)

    def list_records(self) -> tuple[OutboxRecord, ...]:
        return tuple(entry.record for entry in self.list_entries())


# --------------------------------------------------------------------------
# Append-only hash-chained audit
# --------------------------------------------------------------------------


def verify_audit_chain(events: Sequence[AuditEvent]) -> bool:
    """Verify a tenant's hash chain and detect tampering or reordering."""
    prev = GENESIS_HASH
    last_seq = 0
    seen_ids: set[str] = set()
    for event in events:
        if event.seq <= last_seq or event.event_id in seen_ids:
            return False
        if event.occurred_at.tzinfo is None:
            return False
        if event.prev_hash != prev:
            return False
        expected = audit_contract._hash_event(
            seq=event.seq,
            event_id=event.event_id,
            occurred_at=event.occurred_at,
            group_id=event.group_id,
            school_id=event.school_id,
            actor_id=event.actor_id,
            event_type=event.event_type,
            subject_id=event.subject_id,
            payload_json=event.payload_json,
            prev_hash=event.prev_hash,
        )
        if expected != event.record_hash:
            return False
        seen_ids.add(event.event_id)
        last_seq = event.seq
        prev = event.record_hash
    return True


class AuditRepository(_TenantRepository):
    """Insert-only append-only hash-chained audit log bound to one tenant."""

    _COLUMNS = (
        "seq, event_id, occurred_at, group_id, school_id, actor_id, event_type, "
        "subject_id, payload_json, prev_hash, record_hash"
    )

    def _event_from_row(self, row: Mapping[str, Any]) -> AuditEvent:
        payload = row["payload_json"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise RepositoryDataError("The stored audit payload is malformed.") from exc
        payload_text = json.dumps(
            dict(payload or {}), sort_keys=True, separators=(",", ":"), default=str
        )
        return AuditEvent(
            seq=int(row["seq"]),
            event_id=str(row["event_id"]),
            occurred_at=_parse_dt(row["occurred_at"], field_name="audit time"),
            group_id=str(row["group_id"]),
            school_id=str(row["school_id"]),
            actor_id=str(row["actor_id"]),
            event_type=str(row["event_type"]),
            subject_id=str(row["subject_id"] or ""),
            payload_json=payload_text,
            prev_hash=str(row["prev_hash"] or ""),
            record_hash=str(row["record_hash"]),
        )

    def append(
        self,
        *,
        actor_id: str,
        event_type: str,
        subject_id: str = "",
        payload: Optional[Mapping[str, Any]] = None,
        occurred_at: Optional[datetime] = None,
    ) -> AuditEvent:
        if not actor_id or not event_type:
            raise AuditError("audit events require actor_id and event_type")
        ts = occurred_at if occurred_at is not None else datetime.now(timezone.utc)
        if ts.tzinfo is None:
            raise AuditError("audit timestamp must be timezone-aware")
        ts = ts.astimezone(timezone.utc)
        normalised_payload = _normal_json(dict(payload or {}))
        payload_text = json.dumps(
            normalised_payload, sort_keys=True, separators=(",", ":"), default=str
        )
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
                    (self.group_id, self.school_id),
                )
                last = _fetchone(
                    cur,
                    "SELECT seq, record_hash FROM ent_audit_log "
                    "WHERE group_id = %s AND school_id = %s ORDER BY seq DESC LIMIT 1",
                    (self.group_id, self.school_id),
                )
                prev_hash = str(last["record_hash"]) if last is not None else GENESIS_HASH
                cur.execute("SELECT nextval(pg_get_serial_sequence('ent_audit_log', 'seq'))")
                seq_row = cur.fetchone()
                assert seq_row is not None
                seq = int(seq_row[0])
                event_id = f"aud_{seq:06d}"
                record_hash = audit_contract._hash_event(
                    seq=seq,
                    event_id=event_id,
                    occurred_at=ts,
                    group_id=self.group_id,
                    school_id=self.school_id,
                    actor_id=actor_id,
                    event_type=event_type,
                    subject_id=subject_id,
                    payload_json=payload_text,
                    prev_hash=prev_hash,
                )
                cur.execute(
                    "INSERT INTO ent_audit_log (seq, event_id, occurred_at, group_id, "
                    "school_id, actor_id, event_type, subject_id, payload_json, prev_hash, "
                    "record_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        seq,
                        event_id,
                        ts,
                        self.group_id,
                        self.school_id,
                        actor_id,
                        event_type,
                        subject_id,
                        Jsonb(normalised_payload),
                        prev_hash,
                        record_hash,
                    ),
                )
                return AuditEvent(
                    seq=seq,
                    event_id=event_id,
                    occurred_at=ts,
                    group_id=self.group_id,
                    school_id=self.school_id,
                    actor_id=actor_id,
                    event_type=event_type,
                    subject_id=subject_id,
                    payload_json=payload_text,
                    prev_hash=prev_hash,
                    record_hash=record_hash,
                )

    def events(self) -> tuple[AuditEvent, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_audit_log "
                    "WHERE group_id = %s AND school_id = %s ORDER BY seq",
                    (self.group_id, self.school_id),
                )
                return tuple(self._event_from_row(row) for row in rows)

    def find(self, *, event_type: str) -> tuple[AuditEvent, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_audit_log "
                    "WHERE group_id = %s AND school_id = %s AND event_type = %s "
                    "ORDER BY seq",
                    (self.group_id, self.school_id, event_type),
                )
                return tuple(self._event_from_row(row) for row in rows)

    def count(self, event_type: Optional[str] = None) -> int:
        sql = "SELECT count(*) AS n FROM ent_audit_log WHERE group_id = %s AND school_id = %s"
        params: list[Any] = [self.group_id, self.school_id]
        if event_type is not None:
            sql += " AND event_type = %s"
            params.append(event_type)
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(cur, sql, params)
                return int(row["n"]) if row is not None else 0

    def verify_chain(self) -> bool:
        return verify_audit_chain(self.events())


# --------------------------------------------------------------------------
# Evidence ledger
# --------------------------------------------------------------------------


class EvidenceRepository(_TenantRepository):
    _COLUMNS = (
        "evidence_id, metric_id, metric_version, query_id, query_plan_hash, "
        "source_system, source_scope, as_of, row_range_or_aggregate_hash, "
        "access_check, calculation, value, unit, caveats, citations"
    )

    def _item_from_row(self, row: Mapping[str, Any]) -> EvidenceItem:
        calc = row["calculation"]
        if not isinstance(calc, str):
            calc = canonical_json(calc)
        source_scope = row["source_scope"]
        if isinstance(source_scope, str):
            try:
                source_scope = json.loads(source_scope) if source_scope else {}
            except json.JSONDecodeError as exc:
                raise RepositoryDataError("The stored source scope is malformed.") from exc
        access_check = row["access_check"]
        citations = row["citations"] or []
        caveats = row["caveats"] or []
        return EvidenceItem(
            evidence_id=str(row["evidence_id"]),
            metric_id=str(row["metric_id"]),
            metric_version=str(row["metric_version"]),
            query_id=str(row["query_id"]),
            query_plan_hash=str(row["query_plan_hash"] or ""),
            source_system=str(row["source_system"]),
            source_scope=dict(source_scope) if isinstance(source_scope, Mapping) else {},
            as_of=_parse_dt(row["as_of"], field_name="evidence as_of").isoformat(),
            row_range_or_aggregate_hash=str(row["row_range_or_aggregate_hash"] or ""),
            access_check=dict(access_check) if isinstance(access_check, Mapping) else {},
            calculation=str(calc),
            value=row["value"],
            unit=str(row["unit"] or ""),
            caveats=tuple(str(c) for c in caveats),
            citations=tuple(dict(c) for c in citations if isinstance(c, Mapping)),
        )

    def save(self, item: EvidenceItem) -> EvidenceItem:
        if not isinstance(item, EvidenceItem):
            raise RepositoryError("An evidence item contract is required.", code="INVALID_INPUT")
        as_of = _utc(item.as_of, field_name="evidence as_of")
        with _db_errors():
            with self._cur() as cur:
                existing_row = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_evidence_item "
                    "WHERE group_id = %s AND school_id = %s AND evidence_id = %s",
                    (self.group_id, self.school_id, item.evidence_id),
                )
                if existing_row is not None:
                    existing = self._item_from_row(existing_row)
                    if existing == item:
                        return existing
                    raise RepositoryConflict(
                        "An evidence item with this identifier already exists."
                    )
                cur.execute(
                    "INSERT INTO ent_evidence_item (evidence_id, group_id, school_id, "
                    "metric_id, metric_version, query_id, query_plan_hash, source_system, "
                    "source_scope, as_of, row_range_or_aggregate_hash, access_check, "
                    "calculation, value, unit, caveats, citations) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        item.evidence_id,
                        self.group_id,
                        self.school_id,
                        item.metric_id,
                        item.metric_version,
                        item.query_id,
                        item.query_plan_hash,
                        item.source_system,
                        canonical_json(dict(item.source_scope)),
                        as_of,
                        item.row_range_or_aggregate_hash,
                        Jsonb(dict(item.access_check)),
                        Jsonb(item.calculation),
                        Jsonb(item.value),
                        item.unit,
                        Jsonb(list(item.caveats)),
                        Jsonb([dict(c) for c in item.citations]),
                    ),
                )
                row = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_evidence_item "
                    "WHERE group_id = %s AND school_id = %s AND evidence_id = %s",
                    (self.group_id, self.school_id, item.evidence_id),
                )
                if row is None:
                    raise RepositoryError("The evidence item could not be persisted.")
                return self._item_from_row(row)

    def save_ledger(self, ledger: EvidenceLedger) -> tuple[EvidenceItem, ...]:
        with self.transaction() as scoped:
            return tuple(scoped.evidence.save(item) for item in ledger.items())

    def get(self, evidence_id: str) -> Optional[EvidenceItem]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_evidence_item "
                    "WHERE group_id = %s AND school_id = %s AND evidence_id = %s",
                    (self.group_id, self.school_id, evidence_id),
                )
                return self._item_from_row(row) if row is not None else None

    def items(self) -> tuple[EvidenceItem, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_evidence_item "
                    "WHERE group_id = %s AND school_id = %s "
                    "ORDER BY created_at, evidence_id",
                    (self.group_id, self.school_id),
                )
                return tuple(self._item_from_row(row) for row in rows)

    @contextmanager
    def transaction(self) -> Iterator["EvidenceRepository"]:
        if self._cursor is not None:
            yield self
            return
        with tenant_cursor(self._conn, self.group_id, self.school_id) as cur:
            yield EvidenceRepository(
                self._conn,
                group_id=self.group_id,
                school_id=self.school_id,
                cursor=cur,
            )


# --------------------------------------------------------------------------
# CSDM and metrics
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredCsdmEntity:
    entity_id: str
    entity_type: str
    source_system: str
    source_id: str
    data_class: str
    payload: Mapping[str, Any]
    content_hash: str
    effective_from: Optional[datetime]
    effective_to: Optional[datetime]
    source_updated_at: Optional[datetime]
    ingested_at: datetime


@dataclass(frozen=True)
class StoredBronzeBatch:
    batch_id: str
    source_system: str
    entity_type: str
    received_at: datetime
    watermark: Optional[str]
    row_count: int
    skipped_count: int
    content_hash: str
    status: str
    drift_fields: tuple[str, ...]
    metadata: Mapping[str, Any]


@dataclass(frozen=True)
class StoredWatermark:
    source_system: str
    entity_type: str
    watermark: str
    last_digest: Optional[str]
    revision: Optional[str]
    last_success_at: Optional[datetime]
    updated_at: datetime


@dataclass(frozen=True)
class StoredDataHealth:
    health_id: str
    dataset: str
    health: DataHealth
    freshness_minutes: Optional[float]
    checked_at: datetime


@dataclass(frozen=True)
class StoredMetricDefinition:
    metric_id: str
    version: str
    definition: MetricDefinition
    definition_hash: str
    created_at: datetime


@dataclass(frozen=True)
class StoredMetricResult:
    result_id: str
    result: MetricResult
    computed_at: datetime


class CsdmRepository(_TenantRepository):
    _ENTITY_COLUMNS = (
        "entity_id, entity_type, source_system, source_id, data_class, payload, "
        "content_hash, effective_from, effective_to, source_updated_at, ingested_at"
    )

    def _entity_from_row(self, row: Mapping[str, Any]) -> StoredCsdmEntity:
        return StoredCsdmEntity(
            entity_id=str(row["entity_id"]),
            entity_type=str(row["entity_type"]),
            source_system=str(row["source_system"]),
            source_id=str(row["source_id"]),
            data_class=str(row["data_class"]),
            payload=dict(row["payload"] or {}),
            content_hash=str(row["content_hash"]),
            effective_from=_parse_dt(row["effective_from"], field_name="effective from")
            if row["effective_from"] is not None
            else None,
            effective_to=_parse_dt(row["effective_to"], field_name="effective to")
            if row["effective_to"] is not None
            else None,
            source_updated_at=_parse_dt(row["source_updated_at"], field_name="source updated time")
            if row["source_updated_at"] is not None
            else None,
            ingested_at=_parse_dt(row["ingested_at"], field_name="ingest time"),
        )

    def save_entity(
        self,
        entity_type: str,
        source_system: str,
        source_id: str,
        payload: Mapping[str, Any],
        *,
        data_class: str = "D3",
        effective_from: Optional[datetime] = None,
        effective_to: Optional[datetime] = None,
        source_updated_at: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> StoredCsdmEntity:
        if entity_type not in CANONICAL_ENTITY_NAMES:
            raise RepositoryError("That CSDM entity type is not recognised.", code="INVALID_INPUT")
        if not source_system or not source_id:
            raise RepositoryError(
                "A CSDM entity needs a source system and source identifier.",
                code="INVALID_INPUT",
            )
        normalised = _normal_json(dict(payload))
        content_hash = _sha256(
            canonical_json(
                {"entity_type": entity_type, "data_class": data_class, "payload": normalised}
            )
        )
        entity_id = "ent_" + _sha256(
            canonical_json(
                [self.group_id, self.school_id, entity_type, source_system, source_id]
            )
        )[:24]
        ts = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_csdm_entity (entity_id, group_id, school_id, entity_type, "
                    "source_system, source_id, data_class, payload, effective_from, effective_to, "
                    "source_updated_at, ingested_at, content_hash) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, entity_type, source_system, source_id) "
                    "DO UPDATE SET data_class = EXCLUDED.data_class, payload = EXCLUDED.payload, "
                    "effective_from = EXCLUDED.effective_from, effective_to = EXCLUDED.effective_to, "
                    "source_updated_at = EXCLUDED.source_updated_at, ingested_at = EXCLUDED.ingested_at, "
                    "content_hash = EXCLUDED.content_hash",
                    (
                        entity_id,
                        self.group_id,
                        self.school_id,
                        entity_type,
                        source_system,
                        source_id,
                        data_class,
                        Jsonb(normalised),
                        _utc_optional(effective_from, field_name="effective from"),
                        _utc_optional(effective_to, field_name="effective to"),
                        _utc_optional(source_updated_at, field_name="source updated time"),
                        ts,
                        content_hash,
                    ),
                )
                row = _fetchone(
                    cur,
                    f"SELECT {self._ENTITY_COLUMNS} FROM ent_csdm_entity "
                    "WHERE group_id = %s AND school_id = %s AND entity_type = %s "
                    "AND source_system = %s AND source_id = %s",
                    (self.group_id, self.school_id, entity_type, source_system, source_id),
                )
                if row is None:
                    raise RepositoryError("The CSDM entity could not be persisted.")
                return self._entity_from_row(row)

    def get_entity(
        self, entity_type: str, source_system: str, source_id: str
    ) -> Optional[StoredCsdmEntity]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._ENTITY_COLUMNS} FROM ent_csdm_entity "
                    "WHERE group_id = %s AND school_id = %s AND entity_type = %s "
                    "AND source_system = %s AND source_id = %s",
                    (self.group_id, self.school_id, entity_type, source_system, source_id),
                )
                return self._entity_from_row(row) if row is not None else None

    def list_entities(self, *, entity_type: Optional[str] = None) -> tuple[StoredCsdmEntity, ...]:
        sql = (
            f"SELECT {self._ENTITY_COLUMNS} FROM ent_csdm_entity "
            "WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if entity_type is not None:
            sql += " AND entity_type = %s"
            params.append(entity_type)
        sql += " ORDER BY entity_type, source_system, source_id"
        with _db_errors():
            with self._cur() as cur:
                return tuple(self._entity_from_row(row) for row in _fetchall(cur, sql, params))

    def _batch_from_row(self, row: Mapping[str, Any]) -> StoredBronzeBatch:
        return StoredBronzeBatch(
            batch_id=str(row["batch_id"]),
            source_system=str(row["source_system"]),
            entity_type=str(row["entity_type"]),
            received_at=_parse_dt(row["received_at"], field_name="batch received time"),
            watermark=row["watermark"],
            row_count=int(row["row_count"]),
            skipped_count=int(row["skipped_count"]),
            content_hash=str(row["content_hash"]),
            status=str(row["status"]),
            drift_fields=tuple(str(d) for d in (row["drift_fields"] or [])),
            metadata=dict(row["metadata"] or {}),
        )

    def save_bronze_batch(
        self,
        batch_id: str,
        source_system: str,
        entity_type: str,
        *,
        content_hash: str,
        watermark: Optional[str] = None,
        row_count: int = 0,
        skipped_count: int = 0,
        status: str = "RECEIVED",
        drift_fields: Sequence[str] = (),
        metadata: Optional[Mapping[str, Any]] = None,
        received_at: Optional[datetime] = None,
    ) -> StoredBronzeBatch:
        if not batch_id or not source_system or not entity_type or not content_hash:
            raise RepositoryError(
                "A bronze batch needs an identifier, source, entity type and content hash.",
                code="INVALID_INPUT",
            )
        ts = _utc(received_at or datetime.now(timezone.utc), field_name="batch received time")
        with _db_errors():
            with self._cur() as cur:
                existing = _fetchone(
                    cur,
                    "SELECT batch_id, source_system, entity_type, received_at, watermark, "
                    "row_count, skipped_count, content_hash, status, drift_fields, metadata "
                    "FROM ent_csdm_bronze_batch WHERE group_id = %s AND school_id = %s "
                    "AND batch_id = %s",
                    (self.group_id, self.school_id, batch_id),
                )
                if existing is not None:
                    if str(existing["content_hash"]) == content_hash:
                        return self._batch_from_row(existing)
                    raise RepositoryConflict(
                        "A different bronze batch already uses this identifier."
                    )
                cur.execute(
                    "INSERT INTO ent_csdm_bronze_batch (batch_id, group_id, school_id, "
                    "source_system, entity_type, received_at, watermark, row_count, "
                    "skipped_count, content_hash, status, drift_fields, metadata) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        batch_id,
                        self.group_id,
                        self.school_id,
                        source_system,
                        entity_type,
                        ts,
                        watermark,
                        row_count,
                        skipped_count,
                        content_hash,
                        status,
                        Jsonb(list(drift_fields)),
                        Jsonb(dict(metadata or {})),
                    ),
                )
                row = _fetchone(
                    cur,
                    "SELECT batch_id, source_system, entity_type, received_at, watermark, "
                    "row_count, skipped_count, content_hash, status, drift_fields, metadata "
                    "FROM ent_csdm_bronze_batch WHERE group_id = %s AND school_id = %s "
                    "AND batch_id = %s",
                    (self.group_id, self.school_id, batch_id),
                )
                if row is None:
                    raise RepositoryError("The bronze batch could not be persisted.")
                return self._batch_from_row(row)

    def get_bronze_batch(self, batch_id: str) -> Optional[StoredBronzeBatch]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT batch_id, source_system, entity_type, received_at, watermark, "
                    "row_count, skipped_count, content_hash, status, drift_fields, metadata "
                    "FROM ent_csdm_bronze_batch WHERE group_id = %s AND school_id = %s "
                    "AND batch_id = %s",
                    (self.group_id, self.school_id, batch_id),
                )
                return self._batch_from_row(row) if row is not None else None

    def list_bronze_batches(
        self, *, source_system: Optional[str] = None, entity_type: Optional[str] = None
    ) -> tuple[StoredBronzeBatch, ...]:
        sql = (
            "SELECT batch_id, source_system, entity_type, received_at, watermark, "
            "row_count, skipped_count, content_hash, status, drift_fields, metadata "
            "FROM ent_csdm_bronze_batch WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if source_system is not None:
            sql += " AND source_system = %s"
            params.append(source_system)
        if entity_type is not None:
            sql += " AND entity_type = %s"
            params.append(entity_type)
        sql += " ORDER BY received_at, batch_id"
        with _db_errors():
            with self._cur() as cur:
                return tuple(self._batch_from_row(row) for row in _fetchall(cur, sql, params))

    def _watermark_from_row(self, row: Mapping[str, Any]) -> StoredWatermark:
        return StoredWatermark(
            source_system=str(row["source_system"]),
            entity_type=str(row["entity_type"]),
            watermark=str(row["watermark"]),
            last_digest=row["last_digest"],
            revision=row["revision"],
            last_success_at=_parse_dt(row["last_success_at"], field_name="last success time")
            if row["last_success_at"] is not None
            else None,
            updated_at=_parse_dt(row["updated_at"], field_name="watermark update time"),
        )

    def set_watermark(
        self,
        source_system: str,
        entity_type: str,
        watermark: str,
        *,
        last_digest: Optional[str] = None,
        revision: Optional[str] = None,
        last_success_at: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> StoredWatermark:
        if not source_system or not entity_type or not watermark:
            raise RepositoryError(
                "A watermark needs a source, entity type and value.",
                code="INVALID_INPUT",
            )
        ts = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_csdm_watermark (group_id, school_id, source_system, "
                    "entity_type, watermark, last_digest, revision, last_success_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, source_system, entity_type) "
                    "DO UPDATE SET watermark = EXCLUDED.watermark, last_digest = EXCLUDED.last_digest, "
                    "revision = EXCLUDED.revision, last_success_at = EXCLUDED.last_success_at, "
                    "updated_at = EXCLUDED.updated_at",
                    (
                        self.group_id,
                        self.school_id,
                        source_system,
                        entity_type,
                        watermark,
                        last_digest,
                        revision,
                        _utc_optional(last_success_at, field_name="last success time"),
                        ts,
                    ),
                )
                row = _fetchone(
                    cur,
                    "SELECT source_system, entity_type, watermark, last_digest, revision, "
                    "last_success_at, updated_at FROM ent_csdm_watermark "
                    "WHERE group_id = %s AND school_id = %s AND source_system = %s "
                    "AND entity_type = %s",
                    (self.group_id, self.school_id, source_system, entity_type),
                )
                if row is None:
                    raise RepositoryError("The watermark could not be persisted.")
                return self._watermark_from_row(row)

    def get_watermark(self, source_system: str, entity_type: str) -> Optional[StoredWatermark]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT source_system, entity_type, watermark, last_digest, revision, "
                    "last_success_at, updated_at FROM ent_csdm_watermark "
                    "WHERE group_id = %s AND school_id = %s AND source_system = %s "
                    "AND entity_type = %s",
                    (self.group_id, self.school_id, source_system, entity_type),
                )
                return self._watermark_from_row(row) if row is not None else None

    def _health_from_row(self, row: Mapping[str, Any]) -> StoredDataHealth:
        raw_score = row["score"]
        score: Any = int(raw_score) if isinstance(raw_score, float) and raw_score.is_integer() else raw_score
        health = DataHealth(
            score=score,
            grade=str(row["grade"] or ""),
            reasons=tuple(str(r) for r in (row["reasons"] or [])),
            remediation=tuple(str(r) for r in (row["remediation"] or [])),
        )
        return StoredDataHealth(
            health_id=str(row["health_id"]),
            dataset=str(row["dataset"]),
            health=health,
            freshness_minutes=row["freshness_minutes"],
            checked_at=_parse_dt(row["checked_at"], field_name="health checked time"),
        )

    def save_data_health(
        self,
        dataset: str,
        health: DataHealth,
        *,
        health_id: Optional[str] = None,
        freshness_minutes: Optional[float] = None,
        checked_at: Optional[datetime] = None,
    ) -> StoredDataHealth:
        if not dataset:
            raise RepositoryError("A data health record needs a dataset.", code="INVALID_INPUT")
        ts = _utc(checked_at or datetime.now(timezone.utc), field_name="health checked time")
        hid = health_id or (
            "health_"
            + _sha256(
                canonical_json(
                    {
                        "group_id": self.group_id,
                        "school_id": self.school_id,
                        "dataset": dataset,
                        "checked_at": ts.isoformat(),
                    }
                )
            )[:24]
        )
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_data_health (health_id, group_id, school_id, dataset, "
                    "score, grade, reasons, remediation, freshness_minutes, checked_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (health_id) DO UPDATE SET dataset = EXCLUDED.dataset, "
                    "score = EXCLUDED.score, grade = EXCLUDED.grade, reasons = EXCLUDED.reasons, "
                    "remediation = EXCLUDED.remediation, freshness_minutes = EXCLUDED.freshness_minutes, "
                    "checked_at = EXCLUDED.checked_at",
                    (
                        hid,
                        self.group_id,
                        self.school_id,
                        dataset,
                        health.score,
                        health.grade,
                        Jsonb(list(health.reasons)),
                        Jsonb(list(health.remediation)),
                        freshness_minutes,
                        ts,
                    ),
                )
                row = _fetchone(
                    cur,
                    "SELECT health_id, dataset, score, grade, reasons, remediation, "
                    "freshness_minutes, checked_at FROM ent_data_health "
                    "WHERE group_id = %s AND school_id = %s AND health_id = %s",
                    (self.group_id, self.school_id, hid),
                )
                if row is None:
                    raise RepositoryError("The data health record could not be persisted.")
                return self._health_from_row(row)

    def get_data_health(self, health_id: str) -> Optional[StoredDataHealth]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT health_id, dataset, score, grade, reasons, remediation, "
                    "freshness_minutes, checked_at FROM ent_data_health "
                    "WHERE group_id = %s AND school_id = %s AND health_id = %s",
                    (self.group_id, self.school_id, health_id),
                )
                return self._health_from_row(row) if row is not None else None

    def latest_data_health(self, dataset: str) -> Optional[StoredDataHealth]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT health_id, dataset, score, grade, reasons, remediation, "
                    "freshness_minutes, checked_at FROM ent_data_health "
                    "WHERE group_id = %s AND school_id = %s AND dataset = %s "
                    "ORDER BY checked_at DESC, health_id DESC LIMIT 1",
                    (self.group_id, self.school_id, dataset),
                )
                return self._health_from_row(row) if row is not None else None

    def save_metric_definition(self, definition: MetricDefinition) -> StoredMetricDefinition:
        if not isinstance(definition, MetricDefinition):
            raise RepositoryError(
                "A metric definition contract is required.", code="INVALID_INPUT"
            )
        definition_hash = _sha256(canonical_json(definition.to_dict()))
        ts = datetime.now(timezone.utc)
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_metric_definition (group_id, school_id, metric_id, "
                    "version, title, definition, unit, aggregation, required_entities, "
                    "published_only, definition_hash) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, metric_id, version) DO UPDATE SET "
                    "title = EXCLUDED.title, definition = EXCLUDED.definition, "
                    "unit = EXCLUDED.unit, aggregation = EXCLUDED.aggregation, "
                    "required_entities = EXCLUDED.required_entities, "
                    "published_only = EXCLUDED.published_only, "
                    "definition_hash = EXCLUDED.definition_hash",
                    (
                        self.group_id,
                        self.school_id,
                        definition.metric_id,
                        definition.version,
                        definition.title,
                        definition.definition,
                        definition.unit,
                        definition.aggregation,
                        Jsonb(list(definition.required_entities)),
                        definition.published_only,
                        definition_hash,
                    ),
                )
                row = _fetchone(
                    cur,
                    "SELECT created_at FROM ent_metric_definition WHERE group_id = %s "
                    "AND school_id = %s AND metric_id = %s AND version = %s",
                    (self.group_id, self.school_id, definition.metric_id, definition.version),
                )
                created = _parse_dt(row["created_at"], field_name="definition created time") if row else ts
                return StoredMetricDefinition(
                    metric_id=definition.metric_id,
                    version=definition.version,
                    definition=definition,
                    definition_hash=definition_hash,
                    created_at=created,
                )

    def _definition_from_row(self, row: Mapping[str, Any]) -> MetricDefinition:
        return MetricDefinition(
            metric_id=str(row["metric_id"]),
            version=str(row["version"]),
            title=str(row["title"]),
            definition=str(row["definition"]),
            unit=str(row["unit"]),
            aggregation=str(row["aggregation"]),
            required_entities=tuple(str(e) for e in (row["required_entities"] or [])),
            published_only=bool(row["published_only"]),
        )

    def get_metric_definition(
        self, metric_id: str, version: str
    ) -> Optional[MetricDefinition]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT metric_id, version, title, definition, unit, aggregation, "
                    "required_entities, published_only FROM ent_metric_definition "
                    "WHERE group_id = %s AND school_id = %s AND metric_id = %s AND version = %s",
                    (self.group_id, self.school_id, metric_id, version),
                )
                return self._definition_from_row(row) if row is not None else None

    def list_metric_definitions(self) -> tuple[MetricDefinition, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    "SELECT metric_id, version, title, definition, unit, aggregation, "
                    "required_entities, published_only FROM ent_metric_definition "
                    "WHERE group_id = %s AND school_id = %s ORDER BY metric_id, version",
                    (self.group_id, self.school_id),
                )
                return tuple(self._definition_from_row(row) for row in rows)

    def save_metric_result(
        self,
        result: MetricResult,
        *,
        computed_at: Optional[datetime] = None,
    ) -> StoredMetricResult:
        if not isinstance(result, MetricResult):
            raise RepositoryError("A metric result contract is required.", code="INVALID_INPUT")
        ts = _utc(computed_at or datetime.now(timezone.utc), field_name="computed time")
        result_id = "res_" + _sha256(
            canonical_json(
                [self.group_id, self.school_id, result.to_dict()]
            )
        )[:24]
        calculation = result.calculation
        aggregate_text = canonical_json(dict(result.aggregate_descriptor))
        with _db_errors():
            with self._cur() as cur:
                existing = _fetchone(
                    cur,
                    "SELECT result_id FROM ent_metric_result WHERE group_id = %s "
                    "AND school_id = %s AND result_id = %s",
                    (self.group_id, self.school_id, result_id),
                )
                if existing is None:
                    cur.execute(
                        "INSERT INTO ent_metric_result (result_id, group_id, school_id, "
                        "metric_id, metric_version, scope, value, unit, numerator, denominator, "
                        "sample_size, suppressed, reason, calculation, query_plan, "
                        "aggregate_descriptor, caveats, computed_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                        "%s, %s, %s)",
                        (
                            result_id,
                            self.group_id,
                            self.school_id,
                            result.metric_id,
                            result.metric_version,
                            Jsonb(dict(result.scope)),
                            Jsonb(result.value),
                            result.unit,
                            result.numerator,
                            result.denominator,
                            result.sample_size,
                            result.suppressed,
                            result.reason,
                            Jsonb(calculation),
                            Jsonb(dict(result.query_plan)),
                            aggregate_text,
                            Jsonb(list(result.caveats)),
                            ts,
                        ),
                    )
                stored = self._get_metric_result(cur, result_id, definition=result.definition)
                if stored is None:
                    raise RepositoryError("The metric result could not be persisted.")
                return stored

    def _get_metric_result(
        self,
        cur: psycopg.Cursor[Any],
        result_id: str,
        *,
        definition: Optional[MetricDefinition] = None,
    ) -> Optional[StoredMetricResult]:
        row = _fetchone(
            cur,
            "SELECT result_id, metric_id, metric_version, scope, value, unit, numerator, "
            "denominator, sample_size, suppressed, reason, calculation, query_plan, "
            "aggregate_descriptor, caveats, computed_at FROM ent_metric_result "
            "WHERE group_id = %s AND school_id = %s AND result_id = %s",
            (self.group_id, self.school_id, result_id),
        )
        if row is None:
            return None
        defn = definition
        if defn is None:
            def_row = _fetchone(
                cur,
                "SELECT metric_id, version, title, definition, unit, aggregation, "
                "required_entities, published_only FROM ent_metric_definition "
                "WHERE group_id = %s AND school_id = %s AND metric_id = %s AND version = %s",
                (self.group_id, self.school_id, row["metric_id"], row["metric_version"]),
            )
            if def_row is None:
                raise RepositoryDataError(
                    "The metric definition for this result was not found in this tenant."
                )
            defn = self._definition_from_row(def_row)
        calc = row["calculation"]
        if not isinstance(calc, str):
            calc = canonical_json(calc)
        aggregate = row["aggregate_descriptor"]
        if isinstance(aggregate, str):
            try:
                aggregate_desc = json.loads(aggregate) if aggregate else {}
            except json.JSONDecodeError as exc:
                raise RepositoryDataError(
                    "The stored aggregate descriptor is malformed."
                ) from exc
        elif isinstance(aggregate, Mapping):
            aggregate_desc = dict(aggregate)
        else:
            aggregate_desc = {}
        result = MetricResult(
            metric_id=str(row["metric_id"]),
            metric_version=str(row["metric_version"]),
            definition=defn,
            value=row["value"],
            unit=str(row["unit"] or defn.unit),
            numerator=row["numerator"],
            denominator=row["denominator"],
            sample_size=row["sample_size"],
            suppressed=bool(row["suppressed"]),
            reason=row["reason"],
            scope=dict(row["scope"] or {}),
            calculation=str(calc),
            query_plan=dict(row["query_plan"] or {}),
            aggregate_descriptor=aggregate_desc,
            caveats=tuple(str(c) for c in (row["caveats"] or [])),
        )
        return StoredMetricResult(
            result_id=str(row["result_id"]),
            result=result,
            computed_at=_parse_dt(row["computed_at"], field_name="result computed time"),
        )

    def get_metric_result(
        self, result_id: str, *, definition: Optional[MetricDefinition] = None
    ) -> Optional[StoredMetricResult]:
        with _db_errors():
            with self._cur() as cur:
                return self._get_metric_result(cur, result_id, definition=definition)

    def list_metric_results(
        self, *, metric_id: Optional[str] = None
    ) -> tuple[StoredMetricResult, ...]:
        sql = (
            "SELECT result_id FROM ent_metric_result WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if metric_id is not None:
            sql += " AND metric_id = %s"
            params.append(metric_id)
        sql += " ORDER BY computed_at, result_id"
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(cur, sql, params)
                out: list[StoredMetricResult] = []
                for row in rows:
                    stored = self._get_metric_result(cur, str(row["result_id"]))
                    if stored is not None:
                        out.append(stored)
                return tuple(out)


# --------------------------------------------------------------------------
# Skills, evals, telemetry and marketplace packs
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredSkillEval:
    eval_id: str
    skill_id: str
    version: str
    status: str
    results: Mapping[str, Any]
    validated_at: datetime


@dataclass(frozen=True)
class StoredSkillTelemetry:
    telemetry_id: int
    skill_id: str
    version: str
    event_type: str
    actor_id: Optional[str]
    payload: Mapping[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class MarketplacePackRecord:
    pack: MarketplacePack
    status: str
    findings: tuple[str, ...]
    school_id: Optional[str]
    imported_by: str
    imported_at: str
    certified_by: str
    certified_at: str


def _skill_snapshot(package: SkillPackage) -> dict[str, Any]:
    return {
        "skill_id": package.skill_id,
        "name": package.name,
        "description": package.description,
        "version": package.version,
        "owner_actor_id": package.owner_actor_id,
        "group_id": package.group_id,
        "school_id": package.school_id,
        "scope_level": package.scope_level,
        "scope_role_ids": list(package.scope_role_ids),
        "owner_scopes": list(package.owner_scopes),
        "category": package.category,
        "triggers": list(package.triggers),
        "required_permissions": list(package.required_permissions),
        "data_requirements": list(package.data_requirements),
        "tool_steps": [dict(s) for s in package.tool_steps],
        "approval_policy": dict(package.approval_policy),
        "autonomy_ceiling": package.autonomy_ceiling,
        "output_schema": dict(package.output_schema),
        "slas": dict(package.slas),
        "eval_cases": [dict(c) for c in package.eval_cases],
        "provenance": dict(package.provenance),
        "queries": list(package.queries),
        "checks": list(package.checks),
        "templates": list(package.templates),
        "references": list(package.references),
        "skill_md": package.skill_md,
        "files": dict(package.files),
        "protected_core": package.protected_core,
        "two_key_promotion": package.two_key_promotion,
        "tools_sandboxed": package.tools_sandboxed,
        "activated": package.activated,
        "scheduled": package.scheduled,
        "created_at": package.created_at,
        "status": package.status,
    }


def _skill_from_snapshot(data: Mapping[str, Any]) -> SkillPackage:
    try:
        return SkillPackage(
            skill_id=str(data["skill_id"]),
            name=str(data["name"]),
            description=str(data["description"]),
            version=str(data["version"]),
            owner_actor_id=str(data["owner_actor_id"]),
            group_id=str(data["group_id"]),
            school_id=str(data["school_id"]),
            scope_level=str(data["scope_level"]),
            scope_role_ids=tuple(str(r) for r in data.get("scope_role_ids", [])),
            owner_scopes=tuple(str(s) for s in data.get("owner_scopes", [])),
            category=str(data["category"]),
            triggers=tuple(str(t) for t in data.get("triggers", [])),
            required_permissions=tuple(
                str(p) for p in data.get("required_permissions", [])
            ),
            data_requirements=tuple(str(d) for d in data.get("data_requirements", [])),
            tool_steps=tuple(dict(s) for s in data.get("tool_steps", [])),
            approval_policy=dict(data.get("approval_policy", {})),
            autonomy_ceiling=str(data["autonomy_ceiling"]),
            output_schema=dict(data.get("output_schema", {})),
            slas=dict(data.get("slas", {})),
            eval_cases=tuple(dict(c) for c in data.get("eval_cases", [])),
            provenance=dict(data.get("provenance", {})),
            queries=tuple(str(q) for q in data.get("queries", [])),
            checks=tuple(str(c) for c in data.get("checks", [])),
            templates=tuple(str(t) for t in data.get("templates", [])),
            references=tuple(str(r) for r in data.get("references", [])),
            skill_md=str(data.get("skill_md", "")),
            files=dict(data.get("files", {})),
            protected_core=bool(data.get("protected_core", False)),
            two_key_promotion=bool(data.get("two_key_promotion", False)),
            tools_sandboxed=bool(data.get("tools_sandboxed", False)),
            activated=bool(data.get("activated", False)),
            scheduled=bool(data.get("scheduled", False)),
            created_at=str(data.get("created_at", "")),
            status=str(data.get("status", "draft")),
        )
    except KeyError as exc:
        raise RepositoryDataError("The stored skill package is incomplete.") from exc


class SkillsRepository(_TenantRepository):
    _SKILL_COLUMNS = (
        "skill_id, version, name, description, owner_actor_id, scope_level, category, "
        "status, protected_core, two_key_promotion, activated, scheduled, checksum, "
        "package, created_at, updated_at"
    )

    def save_skill(self, record: SkillRecord, *, now: Optional[datetime] = None) -> SkillRecord:
        package = record.package
        self._require_tenant(package.group_id, package.school_id)
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        created_at = _parse_dt(package.created_at, field_name="skill created time") if package.created_at else ts_now
        updated_at = _parse_dt(record.updated_at, field_name="skill updated time") if record.updated_at else ts_now
        snapshot_json = json.dumps(
            _skill_snapshot(package), ensure_ascii=True, default=str
        )
        wrapped = {
            "snapshot_format": "json_text_v1",
            "package_snapshot_json": snapshot_json,
            "record_meta": {
                "updated_by": record.updated_by,
                "last_note": record.last_note,
                "last_diff": dict(record.last_diff),
            },
        }
        checksum = package.checksum()
        status = record.status or package.status
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_skill (group_id, school_id, skill_id, version, name, "
                    "description, owner_actor_id, scope_level, scope_role_ids, category, "
                    "status, protected_core, two_key_promotion, activated, scheduled, checksum, "
                    "package, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, skill_id, version) DO UPDATE SET "
                    "name = EXCLUDED.name, description = EXCLUDED.description, "
                    "owner_actor_id = EXCLUDED.owner_actor_id, scope_level = EXCLUDED.scope_level, "
                    "scope_role_ids = EXCLUDED.scope_role_ids, category = EXCLUDED.category, "
                    "status = EXCLUDED.status, protected_core = EXCLUDED.protected_core, "
                    "two_key_promotion = EXCLUDED.two_key_promotion, "
                    "activated = EXCLUDED.activated, scheduled = EXCLUDED.scheduled, "
                    "checksum = EXCLUDED.checksum, package = EXCLUDED.package, "
                    "updated_at = EXCLUDED.updated_at",
                    (
                        self.group_id,
                        self.school_id,
                        package.skill_id,
                        package.version,
                        package.name,
                        package.description,
                        package.owner_actor_id,
                        package.scope_level,
                        Jsonb(list(package.scope_role_ids)),
                        package.category,
                        status,
                        package.protected_core,
                        package.two_key_promotion,
                        package.activated,
                        package.scheduled,
                        checksum,
                        Jsonb(wrapped),
                        created_at,
                        updated_at,
                    ),
                )
                if record.eval_report:
                    eval_report = _normal_json(dict(record.eval_report))
                    eval_id = "eval_" + _sha256(
                        canonical_json(
                            [self.group_id, self.school_id, package.skill_id, package.version]
                        )
                    )[:24]
                    eval_status = str(eval_report.get("status") or "recorded")
                    cur.execute(
                        "INSERT INTO ent_skill_eval (eval_id, group_id, school_id, skill_id, "
                        "version, status, results, validated_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (eval_id) DO UPDATE SET status = EXCLUDED.status, "
                        "results = EXCLUDED.results, validated_at = EXCLUDED.validated_at",
                        (
                            eval_id,
                            self.group_id,
                            self.school_id,
                            package.skill_id,
                            package.version,
                            eval_status,
                            Jsonb(eval_report),
                            updated_at,
                        ),
                    )
                saved = self._get_skill(cur, package.skill_id, package.version)
                if saved is None:
                    raise RepositoryError("The skill could not be persisted.")
                return saved

    def _get_skill(
        self, cur: psycopg.Cursor[Any], skill_id: str, version: str
    ) -> Optional[SkillRecord]:
        row = _fetchone(
            cur,
            f"SELECT {self._SKILL_COLUMNS} FROM ent_skill WHERE group_id = %s "
            "AND school_id = %s AND skill_id = %s AND version = %s",
            (self.group_id, self.school_id, skill_id, version),
        )
        if row is None:
            return None
        raw_package = row["package"] or {}
        if isinstance(raw_package, Mapping) and "package_snapshot_json" in raw_package:
            snapshot_text = raw_package["package_snapshot_json"]
            if not isinstance(snapshot_text, str):
                raise RepositoryDataError("The stored skill package is incomplete.")
            try:
                snapshot = json.loads(snapshot_text)
            except json.JSONDecodeError as exc:
                raise RepositoryDataError("The stored skill package is malformed.") from exc
            meta = raw_package.get("record_meta") or {}
        elif isinstance(raw_package, Mapping) and "package_snapshot" in raw_package:
            snapshot = raw_package["package_snapshot"]
            meta = raw_package.get("record_meta") or {}
        elif isinstance(raw_package, Mapping) and "skill_id" in raw_package:
            snapshot = raw_package
            meta = {}
        else:
            raise RepositoryDataError("The stored skill package is incomplete.")
        package = _skill_from_snapshot(snapshot)
        self._require_tenant(package.group_id, package.school_id)
        stored_checksum = row["checksum"]
        if not stored_checksum or package.checksum() != stored_checksum:
            raise RepositoryDataError("The stored skill package does not match its checksum.")
        eval_row = _fetchone(
            cur,
            "SELECT results FROM ent_skill_eval WHERE group_id = %s AND school_id = %s "
            "AND skill_id = %s AND version = %s ORDER BY validated_at DESC, eval_id DESC LIMIT 1",
            (self.group_id, self.school_id, skill_id, version),
        )
        eval_report = dict(eval_row["results"] or {}) if eval_row is not None else {}
        return SkillRecord(
            package=package,
            status=str(row["status"]),
            eval_report=eval_report,
            updated_at=_parse_dt(row["updated_at"], field_name="skill updated time").isoformat(),
            updated_by=str(meta.get("updated_by") or package.owner_actor_id),
            history=(),
            last_note=str(meta.get("last_note") or ""),
            last_diff=dict(meta.get("last_diff") or {}),
        )

    def get_skill(self, skill_id: str, version: str) -> Optional[SkillRecord]:
        with _db_errors():
            with self._cur() as cur:
                return self._get_skill(cur, skill_id, version)

    def list_skills(self, *, skill_id: Optional[str] = None) -> tuple[SkillRecord, ...]:
        sql = (
            "SELECT skill_id, version FROM ent_skill WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if skill_id is not None:
            sql += " AND skill_id = %s"
            params.append(skill_id)
        sql += " ORDER BY skill_id, version"
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(cur, sql, params)
                out: list[SkillRecord] = []
                for row in rows:
                    rec = self._get_skill(cur, str(row["skill_id"]), str(row["version"]))
                    if rec is not None:
                        out.append(rec)
                return tuple(out)

    def list_evals(self, skill_id: str, version: str) -> tuple[StoredSkillEval, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    "SELECT eval_id, skill_id, version, status, results, validated_at "
                    "FROM ent_skill_eval WHERE group_id = %s AND school_id = %s "
                    "AND skill_id = %s AND version = %s ORDER BY validated_at, eval_id",
                    (self.group_id, self.school_id, skill_id, version),
                )
                return tuple(
                    StoredSkillEval(
                        eval_id=str(row["eval_id"]),
                        skill_id=str(row["skill_id"]),
                        version=str(row["version"]),
                        status=str(row["status"]),
                        results=dict(row["results"] or {}),
                        validated_at=_parse_dt(row["validated_at"], field_name="eval time"),
                    )
                    for row in rows
                )

    def record_telemetry(
        self,
        skill_id: str,
        version: str,
        event_type: str,
        *,
        actor_id: Optional[str] = None,
        payload: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> StoredSkillTelemetry:
        if not event_type:
            raise RepositoryError("A telemetry event needs an event type.", code="INVALID_INPUT")
        ts = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_skill_telemetry (group_id, school_id, skill_id, version, "
                    "event_type, actor_id, payload, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING telemetry_id",
                    (
                        self.group_id,
                        self.school_id,
                        skill_id,
                        version,
                        event_type,
                        actor_id,
                        Jsonb(dict(payload or {})),
                        ts,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
                return StoredSkillTelemetry(
                    telemetry_id=int(row[0]),
                    skill_id=skill_id,
                    version=version,
                    event_type=event_type,
                    actor_id=actor_id,
                    payload=dict(payload or {}),
                    created_at=ts,
                )

    def list_telemetry(self, skill_id: str, version: str) -> tuple[StoredSkillTelemetry, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    "SELECT telemetry_id, skill_id, version, event_type, actor_id, payload, "
                    "created_at FROM ent_skill_telemetry WHERE group_id = %s AND school_id = %s "
                    "AND skill_id = %s AND version = %s ORDER BY telemetry_id",
                    (self.group_id, self.school_id, skill_id, version),
                )
                return tuple(
                    StoredSkillTelemetry(
                        telemetry_id=int(row["telemetry_id"]),
                        skill_id=str(row["skill_id"]),
                        version=str(row["version"]),
                        event_type=str(row["event_type"]),
                        actor_id=row["actor_id"],
                        payload=dict(row["payload"] or {}),
                        created_at=_parse_dt(row["created_at"], field_name="telemetry time"),
                    )
                    for row in rows
                )

    def save_marketplace_pack(
        self,
        pack: MarketplacePack,
        *,
        school_id: Optional[str] = None,
        group_level: bool = False,
        status: str = "imported",
        findings: Sequence[str] = (),
        imported_by: str = "",
        imported_at: Optional[str | datetime] = None,
        certified_by: str = "",
        certified_at: Optional[str | datetime] = None,
        now: Optional[datetime] = None,
    ) -> MarketplacePackRecord:
        if group_level:
            if pack.scope != "group":
                raise RepositoryError(
                    "Only group-scope packs may be stored without a school.",
                    code="INVALID_INPUT",
                )
            resolved_school: Optional[str] = None
        else:
            if school_id is not None:
                self._require_tenant(self.group_id, school_id)
            resolved_school = self.school_id
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        imported_dt = _utc(imported_at or ts_now, field_name="import time")
        certified_dt = _utc_optional(certified_at, field_name="certification time")
        skill_payload = [
            json.dumps(_skill_snapshot(skill), ensure_ascii=True, default=str)
            for skill in pack.skills
        ]
        with _db_errors():
            with self._cur() as cur:
                existing = _fetchone(
                    cur,
                    "SELECT group_id FROM ent_marketplace_pack WHERE group_id = %s "
                    "AND pack_id = %s AND version = %s AND school_id IS NOT DISTINCT FROM %s",
                    (self.group_id, pack.pack_id, pack.version, resolved_school),
                )
                if existing is not None:
                    raise RepositoryConflict(
                        "A marketplace pack with this identifier already exists."
                    )
                cur.execute(
                    "INSERT INTO ent_marketplace_pack (group_id, pack_id, version, school_id, "
                    "title, scope, publisher_actor_id, publisher_group_id, publisher_school_id, "
                    "digest, signature, key_id, status, findings, provenance, skills, "
                    "imported_by, imported_at, certified_by, certified_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s, %s)",
                    (
                        self.group_id,
                        pack.pack_id,
                        pack.version,
                        resolved_school,
                        pack.title,
                        pack.scope,
                        pack.publisher_actor_id,
                        pack.publisher_group_id,
                        pack.publisher_school_id,
                        pack.digest,
                        pack.signature,
                        pack.key_id,
                        status,
                        Jsonb(list(findings)),
                        Jsonb(dict(pack.provenance)),
                        Jsonb(skill_payload),
                        imported_by,
                        imported_dt,
                        certified_by,
                        certified_dt,
                    ),
                )
                record = self._get_marketplace_pack(
                    cur, pack.pack_id, pack.version, group_level=group_level
                )
                if record is None:
                    raise RepositoryError("The marketplace pack could not be persisted.")
                return record

    def _get_marketplace_pack(
        self,
        cur: psycopg.Cursor[Any],
        pack_id: str,
        version: str,
        *,
        group_level: bool,
    ) -> Optional[MarketplacePackRecord]:
        school_clause = "school_id IS NULL" if group_level else "school_id = %s"
        params: list[Any] = [self.group_id, pack_id, version]
        if not group_level:
            params.append(self.school_id)
        row = _fetchone(
            cur,
            "SELECT pack_id, version, title, scope, publisher_actor_id, publisher_group_id, "
            "publisher_school_id, digest, signature, key_id, status, findings, provenance, "
            "skills, school_id, imported_by, imported_at, certified_by, certified_at "
            "FROM ent_marketplace_pack WHERE group_id = %s AND pack_id = %s AND version = %s "
            f"AND {school_clause}",
            params,
        )
        if row is None:
            return None
        parsed_skills = []
        for raw_skill in row["skills"] or []:
            if isinstance(raw_skill, str):
                try:
                    raw_skill = json.loads(raw_skill)
                except json.JSONDecodeError as exc:
                    raise RepositoryDataError("The stored pack skill is malformed.") from exc
            if not isinstance(raw_skill, Mapping):
                raise RepositoryDataError("The stored pack skill is malformed.")
            parsed_skills.append(_skill_from_snapshot(raw_skill))
        skills = tuple(parsed_skills)
        pack = MarketplacePack(
            pack_id=str(row["pack_id"]),
            version=str(row["version"]),
            title=str(row["title"]),
            scope=str(row["scope"]),
            publisher_actor_id=str(row["publisher_actor_id"] or ""),
            publisher_group_id=str(row["publisher_group_id"] or ""),
            publisher_school_id=str(row["publisher_school_id"] or ""),
            skills=skills,
            provenance=dict(row["provenance"] or {}),
            digest=str(row["digest"]),
            signature=str(row["signature"] or ""),
            key_id=str(row["key_id"] or ""),
        )
        return MarketplacePackRecord(
            pack=pack,
            status=str(row["status"]),
            findings=tuple(str(f) for f in (row["findings"] or [])),
            school_id=row["school_id"],
            imported_by=str(row["imported_by"] or ""),
            imported_at=_parse_dt(row["imported_at"], field_name="import time").isoformat(),
            certified_by=str(row["certified_by"] or ""),
            certified_at=_parse_dt(row["certified_at"], field_name="certification time").isoformat()
            if row["certified_at"] is not None
            else "",
        )

    def get_marketplace_pack(
        self, pack_id: str, version: str, *, group_level: bool = False
    ) -> Optional[MarketplacePackRecord]:
        with _db_errors():
            with self._cur() as cur:
                return self._get_marketplace_pack(
                    cur, pack_id, version, group_level=group_level
                )

    def list_marketplace_packs(
        self, *, include_group_level: bool = True
    ) -> tuple[MarketplacePackRecord, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    "SELECT pack_id, version, school_id FROM ent_marketplace_pack "
                    "WHERE group_id = %s ORDER BY pack_id, version, school_id NULLS FIRST",
                    (self.group_id,),
                )
                out: list[MarketplacePackRecord] = []
                for row in rows:
                    school_id = row["school_id"]
                    if school_id is None and not include_group_level:
                        continue
                    if school_id is not None and school_id != self.school_id:
                        continue
                    rec = self._get_marketplace_pack(
                        cur,
                        str(row["pack_id"]),
                        str(row["version"]),
                        group_level=school_id is None,
                    )
                    if rec is not None:
                        out.append(rec)
                return tuple(out)


# --------------------------------------------------------------------------
# Proactive Today
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredTodayBrief:
    brief_id: str
    actor_id: str
    brief_date: str
    payload: Mapping[str, Any]
    created_at: datetime
    group_id: str
    school_id: str

    def to_today_view(self) -> TodayView:
        data = dict(self.payload)
        cards = tuple(
            TodayCard(
                card_id=str(card.get("card_id", "")),
                bucket=str(card.get("bucket", "REVIEW_TODAY")),
                title=str(card.get("title", "")),
                summary=str(card.get("summary", "")),
                why_seeing_this=str(card.get("why_seeing_this", "")),
                source_type=str(card.get("source_type", "")),
                source_id=str(card.get("source_id", "")),
                priority=float(card.get("priority", 0.0)),
                created_at=str(card.get("created_at", "")),
                approval_id=card.get("approval_id"),
                evidence_ids=tuple(str(e) for e in card.get("evidence_ids", [])),
                due_date=card.get("due_date"),
            )
            for card in data.get("cards", [])
        )
        return TodayView(
            actor_id=str(data.get("actor_id", self.actor_id)),
            group_id=str(data.get("group_id", self.group_id)),
            school_id=str(data.get("school_id", self.school_id)),
            generated_at=str(data.get("generated_at", "")),
            cards=cards,
            counts=dict(data.get("counts", {})),
            empty=bool(data.get("empty", not cards)),
            empty_message=data.get("empty_message"),
            school_day=data.get("school_day"),
            rhythm_note=data.get("rhythm_note"),
            local_date=data.get("local_date"),
        )


@dataclass(frozen=True)
class StoredProactiveSignal:
    """A persisted proactive signal with its sentinel metadata and dedupe key."""

    signal: Signal
    sentinel_id: str
    payload: Mapping[str, Any]
    dedupe_key: Optional[str]
    status: str


class ProactiveRepository(_TenantRepository):
    _SIGNAL_COLUMNS = (
        "signal_id, role_ids, section_id, bucket, title, summary, why_seeing_this, "
        "source_type, source_id, priority_score, created_at, status"
    )
    _TASK_COLUMNS = (
        "task_id, title, owner_role, owner_actor_id, status, due_date, source_type, "
        "source_id, section_id, evidence_ids, created_at, updated_at"
    )
    _CASE_COLUMNS = (
        "case_id, signal_id, thread_id, title, state, owner_role, owner_actor_id, "
        "approval_id, outbox_id, evidence_ids, outcome, sla_due_at, follow_up_due_at, "
        "escalation_level, created_at, updated_at"
    )

    def _signal_from_row(self, row: Mapping[str, Any]) -> Signal:
        created = _parse_dt(row["created_at"], field_name="signal created time").isoformat()
        return Signal(
            signal_id=str(row["signal_id"]),
            group_id=self.group_id,
            school_id=self.school_id,
            role_ids=tuple(str(r) for r in (row["role_ids"] or [])),
            section_id=row["section_id"],
            bucket=str(row["bucket"]),
            title=str(row["title"]),
            summary=str(row["summary"] or ""),
            why_seeing_this=str(row["why_seeing_this"] or ""),
            source_type=str(row["source_type"]),
            source_id=str(row["source_id"]),
            priority_score=float(row["priority_score"] or 0.0),
            created_at=created,
        )

    def save_signal(
        self,
        signal: Signal,
        *,
        sentinel_id: Optional[str] = None,
        family_id: Optional[str] = None,
        dedupe_key: Optional[str] = None,
        status: str = "open",
        urgent: bool = False,
        evidence_refs: Sequence[str] = (),
        labels: Sequence[str] = (),
        impact: Optional[float] = None,
        urgency: Optional[float] = None,
        role_relevance: Optional[float] = None,
        confidence: Optional[float] = None,
        actionability: Optional[float] = None,
        effort: Optional[float] = None,
        noise_risk: Optional[float] = None,
        payload: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> Signal:
        self._require_tenant(signal.group_id, signal.school_id)
        created = (
            _parse_dt(signal.created_at, field_name="signal created time")
            if signal.created_at
            else _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        )
        updated = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_proactive_signal (signal_id, group_id, school_id, "
                    "sentinel_id, role_ids, section_id, family_id, bucket, title, summary, "
                    "why_seeing_this, source_type, source_id, priority_score, impact, urgency, "
                    "role_relevance, confidence, actionability, effort, noise_risk, urgent, "
                    "evidence_refs, labels, payload, dedupe_key, status, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, signal_id) DO UPDATE SET "
                    "sentinel_id = EXCLUDED.sentinel_id, "
                    "role_ids = EXCLUDED.role_ids, section_id = EXCLUDED.section_id, "
                    "family_id = EXCLUDED.family_id, bucket = EXCLUDED.bucket, "
                    "title = EXCLUDED.title, summary = EXCLUDED.summary, "
                    "why_seeing_this = EXCLUDED.why_seeing_this, "
                    "source_type = EXCLUDED.source_type, source_id = EXCLUDED.source_id, "
                    "priority_score = EXCLUDED.priority_score, payload = EXCLUDED.payload, "
                    "dedupe_key = EXCLUDED.dedupe_key, status = EXCLUDED.status, "
                    "updated_at = EXCLUDED.updated_at",
                    (
                        signal.signal_id,
                        self.group_id,
                        self.school_id,
                        (sentinel_id.strip() if isinstance(sentinel_id, str) and sentinel_id.strip() else signal.source_type),
                        Jsonb(list(signal.role_ids)),
                        signal.section_id,
                        family_id,
                        signal.bucket,
                        signal.title,
                        signal.summary,
                        signal.why_seeing_this,
                        signal.source_type,
                        signal.source_id,
                        signal.priority_score,
                        impact,
                        urgency,
                        role_relevance,
                        confidence,
                        actionability,
                        effort,
                        noise_risk,
                        urgent,
                        Jsonb(list(evidence_refs)),
                        Jsonb(list(labels)),
                        Jsonb(dict(payload or {})),
                        dedupe_key,
                        status,
                        created,
                        updated,
                    ),
                )
                row = _fetchone(
                    cur,
                    f"SELECT {self._SIGNAL_COLUMNS} FROM ent_proactive_signal "
                    "WHERE group_id = %s AND school_id = %s AND signal_id = %s",
                    (self.group_id, self.school_id, signal.signal_id),
                )
                if row is None:
                    raise RepositoryError("The proactive signal could not be persisted.")
                return self._signal_from_row(row)

    def get_signal(self, signal_id: str) -> Optional[Signal]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._SIGNAL_COLUMNS} FROM ent_proactive_signal "
                    "WHERE group_id = %s AND school_id = %s AND signal_id = %s",
                    (self.group_id, self.school_id, signal_id),
                )
                return self._signal_from_row(row) if row is not None else None

    def list_signal_records(
        self, *, status: Optional[str] = None
    ) -> tuple[StoredProactiveSignal, ...]:
        sql = (
            f"SELECT {self._SIGNAL_COLUMNS}, sentinel_id, payload, dedupe_key "
            "FROM ent_proactive_signal WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if status is not None:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY created_at, signal_id"
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(cur, sql, params)
        return tuple(
            StoredProactiveSignal(
                signal=self._signal_from_row(row),
                sentinel_id=str(row["sentinel_id"] or ""),
                payload=dict(row["payload"] or {}),
                dedupe_key=row["dedupe_key"],
                status=str(row["status"] or "open"),
            )
            for row in rows
        )

    def list_signals(
        self, *, status: Optional[str] = None, bucket: Optional[str] = None
    ) -> tuple[Signal, ...]:
        sql = (
            f"SELECT {self._SIGNAL_COLUMNS} FROM ent_proactive_signal "
            "WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if status is not None:
            sql += " AND status = %s"
            params.append(status)
        if bucket is not None:
            sql += " AND bucket = %s"
            params.append(bucket)
        sql += " ORDER BY created_at, signal_id"
        with _db_errors():
            with self._cur() as cur:
                return tuple(self._signal_from_row(row) for row in _fetchall(cur, sql, params))

    def _task_from_row(self, row: Mapping[str, Any]) -> Task:
        due = row["due_date"]
        due_text = due.isoformat() if isinstance(due, date) else str(due or "")
        created = (
            _parse_dt(row["created_at"], field_name="task created time").isoformat()
            if row["created_at"] is not None
            else ""
        )
        return Task(
            task_id=str(row["task_id"]),
            group_id=self.group_id,
            school_id=self.school_id,
            title=str(row["title"]),
            owner_role=str(row["owner_role"]),
            owner_actor_id=row["owner_actor_id"],
            status=str(row["status"]),
            due_date=due_text,
            source_type=str(row["source_type"]),
            source_id=str(row["source_id"]),
            section_id=row["section_id"],
            evidence_ids=tuple(str(e) for e in (row["evidence_ids"] or [])),
            created_at=created,
        )

    def save_task(self, task: Task, *, now: Optional[datetime] = None) -> Task:
        self._require_tenant(task.group_id, task.school_id)
        if not task.title or not task.owner_role:
            raise RepositoryError(
                "A task needs a title and an owner role.", code="INVALID_INPUT"
            )
        due = _parse_date(task.due_date, field_name="task due date")
        if due is None:
            raise RepositoryError("A task needs a due date.", code="INVALID_INPUT")
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        created = (
            _parse_dt(task.created_at, field_name="task created time")
            if task.created_at
            else ts_now
        )
        with _db_errors():
            with self._cur() as cur:
                existing = _fetchone(
                    cur,
                    "SELECT task_id FROM ent_proactive_task WHERE group_id = %s "
                    "AND school_id = %s AND task_id = %s",
                    (self.group_id, self.school_id, task.task_id),
                )
                if existing is None:
                    cur.execute(
                        "INSERT INTO ent_proactive_task (task_id, group_id, school_id, title, "
                        "owner_role, owner_actor_id, status, due_date, source_type, source_id, "
                        "section_id, evidence_ids, created_at, updated_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            task.task_id,
                            self.group_id,
                            self.school_id,
                            task.title,
                            task.owner_role,
                            task.owner_actor_id,
                            task.status,
                            due,
                            task.source_type,
                            task.source_id,
                            task.section_id,
                            Jsonb(list(task.evidence_ids)),
                            created,
                            ts_now,
                        ),
                    )
                else:
                    cur.execute(
                        "UPDATE ent_proactive_task SET title = %s, owner_role = %s, "
                        "owner_actor_id = %s, status = %s, due_date = %s, source_type = %s, "
                        "source_id = %s, section_id = %s, evidence_ids = %s, updated_at = %s "
                        "WHERE group_id = %s AND school_id = %s AND task_id = %s",
                        (
                            task.title,
                            task.owner_role,
                            task.owner_actor_id,
                            task.status,
                            due,
                            task.source_type,
                            task.source_id,
                            task.section_id,
                            Jsonb(list(task.evidence_ids)),
                            ts_now,
                            self.group_id,
                            self.school_id,
                            task.task_id,
                        ),
                    )
                row = _fetchone(
                    cur,
                    f"SELECT {self._TASK_COLUMNS} FROM ent_proactive_task "
                    "WHERE group_id = %s AND school_id = %s AND task_id = %s",
                    (self.group_id, self.school_id, task.task_id),
                )
                if row is None:
                    raise RepositoryError("The proactive task could not be persisted.")
                return self._task_from_row(row)

    def get_task(self, task_id: str) -> Optional[Task]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._TASK_COLUMNS} FROM ent_proactive_task "
                    "WHERE group_id = %s AND school_id = %s AND task_id = %s",
                    (self.group_id, self.school_id, task_id),
                )
                return self._task_from_row(row) if row is not None else None

    def list_tasks(self, *, status: Optional[str] = None) -> tuple[Task, ...]:
        sql = (
            f"SELECT {self._TASK_COLUMNS} FROM ent_proactive_task "
            "WHERE group_id = %s AND school_id = %s"
        )
        params: list[Any] = [self.group_id, self.school_id]
        if status is not None:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY due_date NULLS LAST, task_id"
        with _db_errors():
            with self._cur() as cur:
                return tuple(self._task_from_row(row) for row in _fetchall(cur, sql, params))

    def save_brief(
        self,
        view: TodayView,
        *,
        brief_date: Optional[str | date] = None,
        brief_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> StoredTodayBrief:
        self._require_tenant(view.group_id, view.school_id)
        day = _parse_date(brief_date or view.local_date or view.generated_at[:10], field_name="brief date")
        if day is None:
            raise RepositoryError("A Today brief needs a date.", code="INVALID_INPUT")
        ts = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        payload = _normal_json(view.to_dict())
        bid = brief_id or (
            "brief_"
            + _sha256(
                canonical_json(
                    [self.group_id, self.school_id, view.actor_id, day.isoformat()]
                )
            )[:24]
        )
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_today_brief (brief_id, group_id, school_id, actor_id, "
                    "brief_date, payload, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, actor_id, brief_date) DO UPDATE SET "
                    "payload = EXCLUDED.payload",
                    (
                        bid,
                        self.group_id,
                        self.school_id,
                        view.actor_id,
                        day,
                        Jsonb(payload),
                        ts,
                    ),
                )
                row = _fetchone(
                    cur,
                    "SELECT brief_id, actor_id, brief_date, payload, created_at FROM ent_today_brief "
                    "WHERE group_id = %s AND school_id = %s AND actor_id = %s AND brief_date = %s",
                    (self.group_id, self.school_id, view.actor_id, day),
                )
                if row is None:
                    raise RepositoryError("The Today brief could not be persisted.")
                return self._brief_from_row(row)

    def _brief_from_row(self, row: Mapping[str, Any]) -> StoredTodayBrief:
        day = row["brief_date"]
        day_text = day.isoformat() if isinstance(day, date) else str(day)[:10]
        return StoredTodayBrief(
            brief_id=str(row["brief_id"]),
            actor_id=str(row["actor_id"]),
            brief_date=day_text,
            payload=dict(row["payload"] or {}),
            created_at=_parse_dt(row["created_at"], field_name="brief created time"),
            group_id=self.group_id,
            school_id=self.school_id,
        )

    def get_brief(self, actor_id: str, brief_date: str | date) -> Optional[StoredTodayBrief]:
        day = _parse_date(brief_date, field_name="brief date")
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT brief_id, actor_id, brief_date, payload, created_at FROM ent_today_brief "
                    "WHERE group_id = %s AND school_id = %s AND actor_id = %s AND brief_date = %s",
                    (self.group_id, self.school_id, actor_id, day),
                )
                return self._brief_from_row(row) if row is not None else None

    def get_latest_brief(self, actor_id: str) -> Optional[StoredTodayBrief]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    "SELECT brief_id, actor_id, brief_date, payload, created_at FROM ent_today_brief "
                    "WHERE group_id = %s AND school_id = %s AND actor_id = %s "
                    "ORDER BY brief_date DESC, created_at DESC LIMIT 1",
                    (self.group_id, self.school_id, actor_id),
                )
                return self._brief_from_row(row) if row is not None else None

    def get_today_view(self, actor_id: str, brief_date: str | date) -> Optional[TodayView]:
        brief = self.get_brief(actor_id, brief_date)
        return brief.to_today_view() if brief is not None else None

    def _case_from_row(
        self, cur: psycopg.Cursor[Any], row: Mapping[str, Any]
    ) -> CaseRecord:
        raw_state = str(row["state"])
        try:
            # Legacy rows (and the additive 0002 default) stored OPEN before
            # the case loop introduced explicit SIGNAL..LEARNED states.
            state = CaseState.SIGNAL if raw_state == "OPEN" else CaseState(raw_state)
        except ValueError as exc:
            raise RepositoryDataError("The stored case state is not recognised.") from exc
        decisions_rows = _fetchall(
            cur,
            "SELECT actor_id, state, detail, decided_at FROM ent_case_decision "
            "WHERE group_id = %s AND school_id = %s AND case_id = %s "
            "ORDER BY decision_id",
            (self.group_id, self.school_id, row["case_id"]),
        )
        decisions: list[CaseDecision] = []
        for dr in decisions_rows:
            detail_raw = dr["detail"]
            if isinstance(detail_raw, str):
                detail = detail_raw
            elif detail_raw is None:
                detail = ""
            else:
                detail = canonical_json(detail_raw)
            decisions.append(
                CaseDecision(
                    state=str(dr["state"]),
                    actor_id=str(dr["actor_id"]),
                    at=_parse_dt(dr["decided_at"], field_name="case decision time").isoformat(),
                    detail=detail,
                )
            )
        return CaseRecord(
            case_id=str(row["case_id"]),
            thread_id=str(row["thread_id"] or ""),
            group_id=self.group_id,
            school_id=self.school_id,
            signal_id=str(row["signal_id"] or ""),
            title=str(row["title"]),
            state=state,
            owner_role=str(row["owner_role"] or ""),
            owner_actor_id=str(row["owner_actor_id"] or ""),
            approval_id=row["approval_id"],
            outbox_id=row["outbox_id"],
            evidence_ids=tuple(str(e) for e in (row["evidence_ids"] or [])),
            outcome=str(row["outcome"] or ""),
            sla_due_at=_parse_dt(row["sla_due_at"], field_name="case SLA due time").isoformat()
            if row["sla_due_at"] is not None
            else "",
            follow_up_due_at=_parse_dt(
                row["follow_up_due_at"], field_name="case follow-up time"
            ).isoformat()
            if row["follow_up_due_at"] is not None
            else None,
            escalation_level=int(row["escalation_level"] or 0),
            created_at=_parse_dt(row["created_at"], field_name="case created time").isoformat(),
            updated_at=_parse_dt(row["updated_at"], field_name="case updated time").isoformat(),
            decisions=tuple(decisions),
        )

    def save_case(self, record: CaseRecord, *, now: Optional[datetime] = None) -> CaseRecord:
        self._require_tenant(record.group_id, record.school_id)
        if not record.case_id or not record.title:
            raise RepositoryError(
                "A case needs an identifier and a title.", code="INVALID_INPUT"
            )
        if not record.owner_role or not record.owner_actor_id:
            raise RepositoryError(
                "A case needs an owner role and owner actor.", code="INVALID_INPUT"
            )
        ts_now = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        created_at = (
            _parse_dt(record.created_at, field_name="case created time")
            if record.created_at
            else ts_now
        )
        updated_at = (
            _parse_dt(record.updated_at, field_name="case updated time")
            if record.updated_at
            else ts_now
        )
        sla_due = _utc(record.sla_due_at, field_name="case SLA due time")
        follow_up = _utc_optional(record.follow_up_due_at, field_name="case follow-up time")
        with _db_errors():
            with self._cur() as cur:
                cur.execute(
                    "INSERT INTO ent_proactive_case (case_id, group_id, school_id, signal_id, "
                    "thread_id, title, state, owner_role, owner_actor_id, approval_id, "
                    "outbox_id, evidence_ids, outcome, sla_due_at, follow_up_due_at, "
                    "escalation_level, payload, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, case_id) DO UPDATE SET "
                    "signal_id = EXCLUDED.signal_id, thread_id = EXCLUDED.thread_id, "
                    "title = EXCLUDED.title, state = EXCLUDED.state, "
                    "owner_role = EXCLUDED.owner_role, owner_actor_id = EXCLUDED.owner_actor_id, "
                    "approval_id = EXCLUDED.approval_id, outbox_id = EXCLUDED.outbox_id, "
                    "evidence_ids = EXCLUDED.evidence_ids, outcome = EXCLUDED.outcome, "
                    "sla_due_at = EXCLUDED.sla_due_at, follow_up_due_at = EXCLUDED.follow_up_due_at, "
                    "escalation_level = EXCLUDED.escalation_level, updated_at = EXCLUDED.updated_at",
                    (
                        record.case_id,
                        self.group_id,
                        self.school_id,
                        record.signal_id or None,
                        record.thread_id or None,
                        record.title,
                        record.state.value,
                        record.owner_role,
                        record.owner_actor_id,
                        record.approval_id,
                        record.outbox_id,
                        Jsonb(list(record.evidence_ids)),
                        record.outcome or None,
                        sla_due,
                        follow_up,
                        record.escalation_level,
                        Jsonb({}),
                        created_at,
                        updated_at,
                    ),
                )
                existing_rows = _fetchall(
                    cur,
                    "SELECT decision_id, actor_id, state, detail, decided_at FROM ent_case_decision "
                    "WHERE group_id = %s AND school_id = %s AND case_id = %s "
                    "ORDER BY decision_id",
                    (self.group_id, self.school_id, record.case_id),
                )
                start = min(len(existing_rows), len(record.decisions))
                if len(record.decisions) > len(existing_rows):
                    for decision in record.decisions[start:]:
                        decided = (
                            _parse_dt(decision.at, field_name="case decision time")
                            if decision.at
                            else updated_at
                        )
                        cur.execute(
                            "INSERT INTO ent_case_decision (group_id, school_id, case_id, "
                            "actor_id, state, detail, decided_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (
                                self.group_id,
                                self.school_id,
                                record.case_id,
                                decision.actor_id,
                                decision.state,
                                Jsonb(decision.detail),
                                decided,
                            ),
                        )
                row = _fetchone(
                    cur,
                    f"SELECT {self._CASE_COLUMNS} FROM ent_proactive_case "
                    "WHERE group_id = %s AND school_id = %s AND case_id = %s",
                    (self.group_id, self.school_id, record.case_id),
                )
                if row is None:
                    raise RepositoryError("The proactive case could not be persisted.")
                return self._case_from_row(cur, row)

    def get_case(self, case_id: str) -> Optional[CaseRecord]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._CASE_COLUMNS} FROM ent_proactive_case "
                    "WHERE group_id = %s AND school_id = %s AND case_id = %s",
                    (self.group_id, self.school_id, case_id),
                )
                return self._case_from_row(cur, row) if row is not None else None

    def list_cases(self) -> tuple[CaseRecord, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    f"SELECT {self._CASE_COLUMNS} FROM ent_proactive_case "
                    "WHERE group_id = %s AND school_id = %s ORDER BY created_at, case_id",
                    (self.group_id, self.school_id),
                )
                return tuple(self._case_from_row(cur, row) for row in rows)


# --------------------------------------------------------------------------
# Service identity (tenant-scoped extension table)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ServiceIdentityRecord:
    service_id: str
    group_id: str
    school_id: str
    owner_actor_id: str
    scopes: tuple[str, ...]
    expires_at: datetime
    revoked_at: Optional[datetime] = None
    recertified_at: Optional[datetime] = None
    recertified_by: Optional[str] = None
    created_at: Optional[datetime] = None


class ServiceIdentityRepository(_TenantRepository):
    _COLUMNS = (
        "service_id, owner_actor_id, scopes, expires_at, revoked_at, recertified_at, "
        "recertified_by, created_at"
    )

    def _record_from_row(self, row: Mapping[str, Any]) -> ServiceIdentityRecord:
        return ServiceIdentityRecord(
            service_id=str(row["service_id"]),
            group_id=self.group_id,
            school_id=self.school_id,
            owner_actor_id=str(row["owner_actor_id"]),
            scopes=tuple(str(s) for s in (row["scopes"] or [])),
            expires_at=_parse_dt(row["expires_at"], field_name="grant expiry"),
            revoked_at=_parse_dt(row["revoked_at"], field_name="revocation time")
            if row["revoked_at"] is not None
            else None,
            recertified_at=_parse_dt(row["recertified_at"], field_name="recertification time")
            if row["recertified_at"] is not None
            else None,
            recertified_by=row["recertified_by"],
            created_at=_parse_dt(row["created_at"], field_name="created time")
            if row["created_at"] is not None
            else None,
        )

    def save(
        self, record: ServiceIdentityRecord, *, now: Optional[datetime] = None
    ) -> ServiceIdentityRecord:
        self._require_tenant(record.group_id, record.school_id)
        if not record.service_id or not record.owner_actor_id:
            raise RepositoryError(
                "A service identity needs an identifier and an owner.", code="INVALID_INPUT"
            )
        ts = _utc(now if now is not None else datetime.now(timezone.utc), field_name="now")
        created = _utc(record.created_at or ts, field_name="created time")
        with _db_errors():
            with self._cur() as cur:
                existing = _fetchone(
                    cur,
                    "SELECT service_id FROM ent_service_identity WHERE group_id = %s "
                    "AND school_id = %s AND service_id = %s",
                    (self.group_id, self.school_id, record.service_id),
                )
                if existing is None:
                    cur.execute(
                        "INSERT INTO ent_service_identity (service_id, group_id, school_id, "
                        "owner_actor_id, scopes, expires_at, revoked_at, recertified_at, "
                        "recertified_by, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            record.service_id,
                            self.group_id,
                            self.school_id,
                            record.owner_actor_id,
                            Jsonb(list(record.scopes)),
                            _utc(record.expires_at, field_name="grant expiry"),
                            _utc_optional(record.revoked_at, field_name="revocation time"),
                            _utc_optional(
                                record.recertified_at, field_name="recertification time"
                            ),
                            record.recertified_by,
                            created,
                        ),
                    )
                else:
                    cur.execute(
                        "UPDATE ent_service_identity SET owner_actor_id = %s, scopes = %s, "
                        "expires_at = %s, revoked_at = %s, recertified_at = %s, "
                        "recertified_by = %s WHERE group_id = %s AND school_id = %s "
                        "AND service_id = %s",
                        (
                            record.owner_actor_id,
                            Jsonb(list(record.scopes)),
                            _utc(record.expires_at, field_name="grant expiry"),
                            _utc_optional(record.revoked_at, field_name="revocation time"),
                            _utc_optional(
                                record.recertified_at, field_name="recertification time"
                            ),
                            record.recertified_by,
                            self.group_id,
                            self.school_id,
                            record.service_id,
                        ),
                    )
                row = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_service_identity WHERE group_id = %s "
                    "AND school_id = %s AND service_id = %s",
                    (self.group_id, self.school_id, record.service_id),
                )
                if row is None:
                    raise RepositoryError("The service identity could not be persisted.")
                return self._record_from_row(row)

    def get(self, service_id: str) -> Optional[ServiceIdentityRecord]:
        with _db_errors():
            with self._cur() as cur:
                row = _fetchone(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_service_identity WHERE group_id = %s "
                    "AND school_id = %s AND service_id = %s",
                    (self.group_id, self.school_id, service_id),
                )
                return self._record_from_row(row) if row is not None else None

    def list_records(self) -> tuple[ServiceIdentityRecord, ...]:
        with _db_errors():
            with self._cur() as cur:
                rows = _fetchall(
                    cur,
                    f"SELECT {self._COLUMNS} FROM ent_service_identity WHERE group_id = %s "
                    "AND school_id = %s ORDER BY service_id",
                    (self.group_id, self.school_id),
                )
                return tuple(self._record_from_row(row) for row in rows)


# --------------------------------------------------------------------------
# Tenant-scoped repository bundle
# --------------------------------------------------------------------------


class EnterpriseRepositories:
    """Bundle of tenant-bound repositories sharing one connection."""

    def __init__(
        self,
        conn: psycopg.Connection[Any],
        *,
        group_id: str,
        school_id: str,
        cursor: Optional[psycopg.Cursor[Any]] = None,
    ) -> None:
        self._conn = conn
        self._cursor = cursor
        self.group_id = group_id
        self.school_id = school_id
        common = {"group_id": group_id, "school_id": school_id, "cursor": cursor}
        self.approvals = ApprovalRepository(conn, **common)
        self.outbox = OutboxRepository(conn, **common)
        self.audit = AuditRepository(conn, **common)
        self.evidence = EvidenceRepository(conn, **common)
        self.csdm = CsdmRepository(conn, **common)
        self.skills = SkillsRepository(conn, **common)
        self.proactive = ProactiveRepository(conn, **common)
        self.service_identities = ServiceIdentityRepository(conn, **common)

    @classmethod
    def for_actor(
        cls, conn: psycopg.Connection[Any], actor: ActorContext
    ) -> "EnterpriseRepositories":
        return cls(conn, group_id=actor.group_id, school_id=actor.school_id)

    @contextmanager
    def transaction(self) -> Iterator["EnterpriseRepositories"]:
        if self._cursor is not None:
            yield self
            return
        with tenant_cursor(self._conn, self.group_id, self.school_id) as cur:
            yield EnterpriseRepositories(
                self._conn,
                group_id=self.group_id,
                school_id=self.school_id,
                cursor=cur,
            )
