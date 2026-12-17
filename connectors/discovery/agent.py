"""P3.2 Schema Discovery Agent workflow (synthetic clone contract).

read-only connect -> masked introspection -> PII/sensitivity/quality and key/join
classification -> CSDM mapping proposal with confidence and human questions ->
read-only canonical view + DQ checks -> human data-owner Gate approval -> shadow
sync + reconciliation -> certify/publish -> monitor schema drift, pausing
affected claims until a re-verified mapping is approved and published.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from connectors.sdk.mapping import FieldMapping, MappingError, MappingSpec
from gate.action_classifier import ActionClass, AutonomyLevel
from gate.approvals import Approval, ApprovalService, ApprovalStatus, GateError
from gate.audit import AuditLog

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_PHONE_RE = re.compile(r"^\+?[\d\s-]{8,15}$")
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_WRITE_SCOPE_RE = re.compile(r"(?i)(write|delete|drop|admin|alter|truncate)")
_READ_SCOPE_RE = re.compile(r"(?i)(^|[.:/_-])(read|select|view)($|[.:/_-])")

_FIELD_ALIASES: dict[str, tuple[str, str, str, str]] = {
    # source alias -> (csdm target, data_class, transform, confidence)
    "id": ("record_id", "D1", "none", "0.9"),
    "student_id": ("student_id", "D3", "none", "0.98"),
    "student_ext_id": ("student_id", "D3", "none", "0.9"),
    "first_name": ("first_name", "D3", "strip", "0.95"),
    "last_name": ("last_name", "D3", "strip", "0.95"),
    "student_name": ("full_name", "D3", "strip", "0.85"),
    "parent_name": ("guardian_name", "D3", "strip", "0.8"),
    "email": ("email", "D3", "lower", "0.95"),
    "guardian_email": ("guardian_email", "D3", "lower", "0.95"),
    "phone": ("phone", "D3", "strip", "0.9"),
    "mobile": ("phone", "D3", "strip", "0.85"),
    "dob": ("date_of_birth", "D3", "date_iso", "0.95"),
    "date_of_birth": ("date_of_birth", "D3", "date_iso", "0.98"),
    "emirates_id": ("national_id", "D3", "none", "0.95"),
    "eid": ("national_id", "D3", "none", "0.85"),
    "grade": ("grade_level", "D2", "strip", "0.8"),
    "grade_level": ("grade_level", "D2", "strip", "0.95"),
    "section": ("section", "D1", "strip", "0.9"),
    "score": ("assessment_score", "D2", "int", "0.9"),
    "assessment_score": ("assessment_score", "D2", "int", "0.98"),
    "attendance_date": ("attendance_date", "D2", "date_iso", "0.95"),
    "date": ("date", "D2", "date_iso", "0.85"),
    "status": ("status", "D1", "lower", "0.9"),
    "amount": ("amount", "D2", "int", "0.9"),
    "invoice_amount": ("invoice_amount", "D2", "int", "0.95"),
    "updated_at": ("updated_at", "D1", "strip", "0.9"),
    "diagnosis": ("clinical_note", "D4", "none", "0.85"),
    "notes": ("notes", "D3", "strip", "0.6"),
}


class DiscoveryError(ValueError):
    """Schema discovery state or contract violation."""

    def __init__(self, message: str, *, code: str = "DISCOVERY_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _now(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise DiscoveryError("time must be timezone-aware", code="CONFIG_ERROR")
    return value


def _infer_type(values: Sequence[Any]) -> str:
    present = [v for v in values if v is not None]
    if not present:
        return "unknown"
    if all(isinstance(v, bool) for v in present):
        return "boolean"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        return "integer"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        return "number"
    text = [str(v) for v in present]
    if all(re.match(r"^\d{4}-\d{2}-\d{2}", t) for t in text):
        return "date"
    return "string"


def _classify_column(name: str, values: Sequence[Any]) -> tuple[str, str]:
    lowered = name.lower()
    if any(token in lowered for token in ("diagnosis", "medication", "allergy", "clinical", "safeguard", "health")):
        return "D4", "clinical"
    if any(token in lowered for token in ("emirate", "eid", "passport", "national_id")):
        return "D3", "identifier"
    if lowered in ("student_id", "staff_id", "parent_id", "guardian_id", "family_id"):
        return "D3", "identifier"
    if "email" in lowered:
        return "D3", "email"
    if any(token in lowered for token in ("phone", "mobile", "whatsapp")):
        return "D3", "phone"
    if any(token in lowered for token in ("first_name", "last_name", "name", "parent", "guardian")):
        return "D3", "name"
    if any(token in lowered for token in ("dob", "birth")):
        return "D3", "date_of_birth"
    if "address" in lowered:
        return "D3", "address"
    if any(token in lowered for token in ("fee", "amount", "invoice", "balance", "score", "grade", "attendance", "mark")):
        return "D2", "academic_finance"
    samples = [str(v) for v in values if v is not None][:10]
    if samples and any(_EMAIL_RE.match(s) for s in samples):
        return "D3", "email"
    if samples and any(_PHONE_RE.match(s) and any(c.isdigit() for c in s) and len(re.sub(r"\D", "", s)) >= 9 for s in samples):
        return "D3", "phone"
    return "D1", "operational"


def _mask_value(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind == "email":
        return "***@***"
    if kind == "phone":
        return "***"
    if kind == "identifier":
        return "[redacted-id]"
    if kind == "date_of_birth":
        return "[redacted-date]"
    if kind == "address":
        return "[redacted-address]"
    if kind == "clinical":
        return "[redacted-clinical]"
    if kind in ("name", "email", "phone"):
        return "[redacted]"
    return value


@dataclass(frozen=True)
class SchemaColumn:
    name: str
    data_type: str
    nullable: bool
    pii_class: str
    pii_kind: str
    masked: bool
    quality: float
    candidate_key: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "data_type": self.data_type,
            "nullable": self.nullable,
            "pii_class": self.pii_class,
            "masked": self.masked,
            "quality": self.quality,
            "candidate_key": self.candidate_key,
        }


@dataclass(frozen=True)
class JoinCandidate:
    left_column: str
    right_entity: str
    right_column: str
    confidence: float
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "left_column": self.left_column,
            "right_entity": self.right_entity,
            "right_column": self.right_column,
            "confidence": self.confidence,
            "rationale": self.rationale,
        }


@dataclass(frozen=True)
class SchemaSnapshot:
    snapshot_id: str
    session_id: str
    connector_id: str
    entity: str
    columns: tuple[SchemaColumn, ...]
    sample_rows: tuple[dict[str, Any], ...]
    row_count: int
    candidate_joins: tuple[JoinCandidate, ...]
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "connector_id": self.connector_id,
            "entity": self.entity,
            "columns": [c.to_dict() for c in self.columns],
            "sample_rows": [dict(r) for r in self.sample_rows],
            "sample_rows_masked": True,
            "row_count": self.row_count,
            "candidate_joins": [j.to_dict() for j in self.candidate_joins],
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class MappingProposal:
    proposal_id: str
    session_id: str
    group_id: str
    school_id: str
    connector_id: str
    entity: str
    source_fingerprint: str
    fields: tuple[FieldMapping, ...]
    human_questions: tuple[str, ...]
    confidence: float
    status: str = "proposed"
    version: int = 1

    def spec(self) -> MappingSpec:
        fields = self.fields
        dq: list[str] = []
        targets = {f.target: f for f in fields}
        if any(f.required for f in fields):
            for f in fields:
                if f.required:
                    dq.append(f"required:{f.target}")
        for target, field in targets.items():
            if target.endswith("_id") or target == "record_id":
                dq.append(f"unique:{target}")
            if target in ("amount", "invoice_amount", "assessment_score"):
                dq.append(f"non_negative:{target}")
        return MappingSpec(
            connector_id=self.connector_id,
            entity=self.entity,
            fields=fields,
            dq_checks=tuple(dict.fromkeys(dq)),
        )

    def fingerprint(self) -> str:
        canonical = json.dumps(
            {
                "proposal_id": self.proposal_id,
                "connector_id": self.connector_id,
                "entity": self.entity,
                "version": self.version,
                "source_fingerprint": self.source_fingerprint,
                "fields": [f.to_dict() for f in self.fields],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "connector_id": self.connector_id,
            "entity": self.entity,
            "version": self.version,
            "status": self.status,
            "confidence": self.confidence,
            "human_questions": list(self.human_questions),
            "fields": [f.to_dict() for f in self.fields],
            "source_fingerprint": self.source_fingerprint,
            "fingerprint": self.fingerprint(),
        }


@dataclass(frozen=True)
class CanonicalView:
    connector_id: str
    entity: str
    columns: tuple[dict[str, Any], ...]
    dq_checks: tuple[str, ...]
    read_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "entity": self.entity,
            "columns": [dict(c) for c in self.columns],
            "dq_checks": list(self.dq_checks),
            "read_only": self.read_only,
        }


@dataclass(frozen=True)
class ReconciliationReport:
    report_id: str
    group_id: str
    school_id: str
    proposal_id: str
    connector_id: str
    entity: str
    source_rows: int
    mapped_rows: int
    rejected_rows: int
    discrepancies: tuple[str, ...]
    reconciled: bool
    digest: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "proposal_id": self.proposal_id,
            "connector_id": self.connector_id,
            "entity": self.entity,
            "source_rows": self.source_rows,
            "mapped_rows": self.mapped_rows,
            "rejected_rows": self.rejected_rows,
            "discrepancies": list(self.discrepancies),
            "reconciled": self.reconciled,
            "digest": self.digest,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class PublishedMapping:
    publication_id: str
    proposal_id: str
    group_id: str
    school_id: str
    connector_id: str
    entity: str
    version: int
    source_fingerprint: str
    approval_id: str
    report_id: str
    approved_by: str
    published_at: str
    digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "publication_id": self.publication_id,
            "proposal_id": self.proposal_id,
            "connector_id": self.connector_id,
            "entity": self.entity,
            "version": self.version,
            "source_fingerprint": self.source_fingerprint,
            "approval_id": self.approval_id,
            "report_id": self.report_id,
            "approved_by": self.approved_by,
            "published_at": self.published_at,
            "digest": self.digest,
        }


@dataclass(frozen=True)
class SchemaChangeRequest:
    request_id: str
    group_id: str
    school_id: str
    connector_id: str
    entity: str
    change_type: str
    details: tuple[str, ...]
    detected_at: str
    status: str = "open"
    resolution_proposal_id: Optional[str] = None
    resolved_at: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "connector_id": self.connector_id,
            "entity": self.entity,
            "change_type": self.change_type,
            "details": list(self.details),
            "detected_at": self.detected_at,
            "status": self.status,
            "resolution_proposal_id": self.resolution_proposal_id,
            "resolved_at": self.resolved_at,
        }


class SchemaDiscoveryAgent:
    """Automates schema discovery while keeping every publish human-gated."""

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
        self._sessions: dict[str, dict[str, Any]] = {}
        self._snapshots: dict[tuple[str, str], SchemaSnapshot] = {}
        self._proposals: dict[str, MappingProposal] = {}
        self._reports: dict[str, ReconciliationReport] = {}
        self._publications: dict[tuple[str, str, str, str], PublishedMapping] = {}
        self._published_proposals: dict[str, MappingProposal] = {}
        self._claims: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._change_requests: dict[str, SchemaChangeRequest] = {}
        self._counter = 0

    def _id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}_{self._counter:05d}"

    @staticmethod
    def _require_staff(actor: Any) -> None:
        if getattr(actor, "actor_type", "") != "staff":
            raise DiscoveryError("schema discovery requires a staff session", code="AUTHORIZATION_DENIED")

    @staticmethod
    def validate_read_only_scopes(scopes: Sequence[str]) -> tuple[str, ...]:
        normalized = tuple(sorted(set(str(scope).strip() for scope in scopes if str(scope).strip())))
        if not normalized:
            raise DiscoveryError("at least one scope is required", code="LEAST_PRIVILEGE")
        for scope in normalized:
            if _WRITE_SCOPE_RE.search(scope):
                raise DiscoveryError(
                    f"write-capable scope rejected: {scope}", code="LEAST_PRIVILEGE"
                )
        if not any(_READ_SCOPE_RE.search(scope) or scope.lower() in ("read", "reads") for scope in normalized):
            raise DiscoveryError("at least one read scope is required", code="LEAST_PRIVILEGE")
        return normalized

    def connect_read_only(
        self,
        actor: Any,
        *,
        connector_id: str,
        source: Mapping[str, Sequence[Mapping[str, Any]]],
        credentials_ref: str,
        scopes: Sequence[str],
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        if not connector_id.strip() or not _IDENTIFIER_RE.match(connector_id.replace("-", "_")):
            raise DiscoveryError("connector_id is required", code="INVALID_INPUT")
        if not _ENV_NAME_RE.match(credentials_ref):
            raise DiscoveryError(
                "credentials_ref must be an environment variable name, never a secret",
                code="INVALID_INPUT",
            )
        safe_scopes = self.validate_read_only_scopes(scopes)
        if not isinstance(source, Mapping) or not source:
            raise DiscoveryError("source must expose at least one entity", code="INVALID_INPUT")
        session_id = self._id("disc")
        self._sessions[session_id] = {
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            "connector_id": connector_id,
            "credentials_ref": credentials_ref,
            "scopes": safe_scopes,
            "source": {str(k): [dict(r) for r in rows] for k, rows in source.items()},
        }
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.discovery_connected",
            subject_id=session_id,
            payload={
                "connector_id": connector_id,
                "credentials_ref": credentials_ref,
                "scopes": list(safe_scopes),
                "read_only": True,
            },
            occurred_at=ts,
        )
        return {
            "session_id": session_id,
            "connector_id": connector_id,
            "read_only": True,
            "scopes": list(safe_scopes),
            "entities": sorted(self._sessions[session_id]["source"]),
            "credentials_ref": credentials_ref,
        }

    def _session(self, actor: Any, session_id: str) -> dict[str, Any]:
        state = self._sessions.get(session_id)
        if state is None:
            raise DiscoveryError("discovery session not found", code="NOT_FOUND")
        if state["group_id"] != actor.group_id or state["school_id"] != actor.school_id:
            raise DiscoveryError("cross-tenant discovery access denied", code="TENANT_DENIED")
        return state

    def introspect(
        self,
        actor: Any,
        *,
        session_id: str,
        entity: str,
        limit: int = 10,
        now: Optional[datetime] = None,
    ) -> SchemaSnapshot:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        state = self._session(actor, session_id)
        rows = state["source"].get(entity)
        if rows is None:
            raise DiscoveryError("entity not found in discovery session", code="NOT_FOUND")
        if limit < 1:
            raise DiscoveryError("sample limit must be >= 1", code="INVALID_INPUT")
        row_count = len(rows)
        columns: list[SchemaColumn] = []
        names = sorted({key for row in rows for key in row})
        masked_rows: list[dict[str, Any]] = []
        column_kinds: dict[str, str] = {}
        for name in names:
            values = [row.get(name) for row in rows]
            pii_class, kind = _classify_column(name, values)
            column_kinds[name] = kind
            data_type = _infer_type(values)
            non_null = [v for v in values if v is not None]
            completeness = round(len(non_null) / max(1, row_count), 4)
            unique_ratio = round(len(set(map(str, non_null))) / max(1, len(non_null)), 4)
            quality = round((completeness + unique_ratio) / 2, 4)
            candidate_key = (
                bool(non_null)
                and len(non_null) == row_count
                and len(set(map(str, non_null))) == row_count
                and (name == "id" or name.endswith("_id"))
            )
            columns.append(
                SchemaColumn(
                    name=name,
                    data_type=data_type,
                    nullable=len(non_null) < row_count,
                    pii_class=pii_class,
                    pii_kind=kind,
                    masked=pii_class in ("D3", "D4") or kind not in ("operational", "academic_finance"),
                    quality=quality,
                    candidate_key=candidate_key,
                )
            )
        for row in rows[:limit]:
            masked: dict[str, Any] = {}
            for column in columns:
                raw = row.get(column.name)
                if column.masked:
                    masked[column.name] = _mask_value(column_kinds[column.name], raw)
                else:
                    masked[column.name] = raw
            masked_rows.append(masked)
        joins: list[JoinCandidate] = []
        entity_names = set(state["source"].keys())
        for column in columns:
            if column.name.endswith("_id") and not column.candidate_key:
                target = column.name[:-3]
                if target in entity_names:
                    joins.append(
                        JoinCandidate(
                            left_column=column.name,
                            right_entity=target,
                            right_column="id",
                            confidence=0.9,
                            rationale="column name matches declared entity",
                        )
                    )
                elif target in ("student", "staff", "family", "guardian"):
                    joins.append(
                        JoinCandidate(
                            left_column=column.name,
                            right_entity=target + "s",
                            right_column="id",
                            confidence=0.7,
                            rationale="identifier naming convention; confirm target entity",
                        )
                    )
        fingerprint = hashlib.sha256(
            json.dumps(
                [[c.name, c.data_type, c.pii_class] for c in columns],
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        snapshot = SchemaSnapshot(
            snapshot_id=self._id("snap"),
            session_id=session_id,
            connector_id=state["connector_id"],
            entity=entity,
            columns=tuple(columns),
            sample_rows=tuple(masked_rows),
            row_count=row_count,
            candidate_joins=tuple(joins),
            fingerprint=fingerprint,
        )
        self._snapshots[(session_id, entity)] = snapshot
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.schema_introspected",
            subject_id=snapshot.snapshot_id,
            payload={
                "connector_id": state["connector_id"],
                "entity": entity,
                "row_count": row_count,
                "column_count": len(columns),
                "masked_columns": sum(1 for c in columns if c.masked),
                "fingerprint": fingerprint,
            },
            occurred_at=ts,
        )
        return snapshot

    def propose_mappings(
        self,
        actor: Any,
        *,
        session_id: str,
        entity: str,
        now: Optional[datetime] = None,
    ) -> MappingProposal:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        state = self._session(actor, session_id)
        snapshot = self._snapshots.get((session_id, entity))
        if snapshot is None:
            snapshot = self.introspect(actor, session_id=session_id, entity=entity, now=ts)
        fields: list[FieldMapping] = []
        questions: list[str] = []
        confidences: list[float] = []
        used_targets: set[str] = set()
        for column in snapshot.columns:
            alias = _FIELD_ALIASES.get(column.name)
            if alias is not None:
                target, data_class, transform, confidence_text = alias
                confidence = float(confidence_text)
            else:
                target = column.name if _IDENTIFIER_RE.match(column.name) else f"field_{len(fields) + 1}"
                data_class = column.pii_class
                transform = "date_iso" if column.data_type == "date" else "strip"
                confidence = 0.5
                questions.append(
                    f"Confirm what {column.name} means and whether it should map to {target}."
                )
            if target in used_targets:
                target = f"{target}_{len(fields) + 1}"
                questions.append(f"Two source fields look like {target}; confirm the right one.")
            used_targets.add(target)
            required = bool(column.candidate_key)
            if data_class in ("D3", "D4") and not required:
                questions.append(
                    f"Confirm whether {column.name} may be stored in the canonical view or should stay masked."
                )
            fields.append(
                FieldMapping(
                    source=column.name,
                    target=target,
                    transform=transform,
                    data_class=max(data_class, column.pii_class),
                    required=required,
                )
            )
            confidences.append(confidence)
        if not fields:
            raise DiscoveryError("entity has no columns to map", code="NO_EVIDENCE")
        proposal = MappingProposal(
            proposal_id=self._id("map"),
            session_id=session_id,
            group_id=state["group_id"],
            school_id=state["school_id"],
            connector_id=state["connector_id"],
            entity=entity,
            source_fingerprint=snapshot.fingerprint,
            fields=tuple(fields),
            human_questions=tuple(questions),
            confidence=round(sum(confidences) / len(confidences), 4),
        )
        self._proposals[proposal.proposal_id] = proposal
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.mapping_proposed",
            subject_id=proposal.proposal_id,
            payload={
                "connector_id": proposal.connector_id,
                "entity": entity,
                "confidence": proposal.confidence,
                "question_count": len(questions),
            },
            occurred_at=ts,
        )
        return proposal

    @staticmethod
    def canonical_view(proposal: MappingProposal) -> CanonicalView:
        spec = proposal.spec()
        view = spec.canonical_view()
        return CanonicalView(
            connector_id=proposal.connector_id,
            entity=proposal.entity,
            columns=tuple(view["columns"]),
            dq_checks=tuple(view["dq_checks"]),
            read_only=True,
        )

    def _proposal(self, actor: Any, proposal_id: str) -> MappingProposal:
        proposal = self._proposals.get(proposal_id)
        if proposal is None:
            raise DiscoveryError("mapping proposal not found", code="NOT_FOUND")
        if proposal.group_id != actor.group_id or proposal.school_id != actor.school_id:
            raise DiscoveryError("cross-tenant proposal access denied", code="TENANT_DENIED")
        return proposal

    def stage_approval(
        self,
        actor: Any,
        *,
        proposal_id: str,
        now: Optional[datetime] = None,
    ) -> Approval:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        proposal = self._proposal(actor, proposal_id)
        payload = {
            "proposal_id": proposal.proposal_id,
            "connector_id": proposal.connector_id,
            "entity": proposal.entity,
            "version": proposal.version,
            "fingerprint": proposal.fingerprint(),
            "mapping_count": len(proposal.fields),
            "data_classes": sorted({f.data_class for f in proposal.fields}),
        }
        approval = self._approvals.stage(
            actor,
            action_type="schema_discovery_approval",
            action_class=ActionClass.INTERNAL_WRITE,
            autonomy_level=AutonomyLevel.L2,
            payload=payload,
            destination="internal:connector_discovery",
            recipients=(),
            idempotency_key=f"schema:{proposal.proposal_id}:v{proposal.version}",
            expires_at=ts.replace(microsecond=0) + timedelta(hours=4),
            recommendation="Approve canonical mapping, read-only view and data-quality checks",
            evidence_ids=(proposal.source_fingerprint,),
            now=ts,
        )
        return approval

    def shadow_sync(
        self,
        actor: Any,
        *,
        proposal_id: str,
        rows: Optional[Sequence[Mapping[str, Any]]] = None,
        now: Optional[datetime] = None,
    ) -> ReconciliationReport:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        proposal = self._proposal(actor, proposal_id)
        state = self._sessions.get(proposal.session_id)
        if state is None:
            raise DiscoveryError("discovery session not found", code="NOT_FOUND")
        source_rows = list(rows) if rows is not None else list(state["source"].get(proposal.entity, []))
        spec = proposal.spec()
        mapped_count = 0
        rejected = 0
        for row in source_rows:
            try:
                spec.apply_row(row)
                mapped_count += 1
            except MappingError:
                rejected += 1
        dq = spec.dq_report(source_rows)
        discrepancies: list[str] = []
        if mapped_count + rejected != len(source_rows):
            discrepancies.append("row count mismatch")
        if not dq["ok"]:
            discrepancies.append(f"data quality findings: {len(dq['findings'])}")
        if rejected:
            discrepancies.append(f"rejected rows: {rejected}")
        reconciled = not discrepancies and mapped_count == len(source_rows)
        digest = hashlib.sha256(
            json.dumps(
                {
                    "proposal_id": proposal.proposal_id,
                    "rows": source_rows,
                    "fingerprint": proposal.fingerprint(),
                },
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()
        report = ReconciliationReport(
            report_id=self._id("recon"),
            group_id=proposal.group_id,
            school_id=proposal.school_id,
            proposal_id=proposal.proposal_id,
            connector_id=proposal.connector_id,
            entity=proposal.entity,
            source_rows=len(source_rows),
            mapped_rows=mapped_count,
            rejected_rows=rejected,
            discrepancies=tuple(discrepancies),
            reconciled=reconciled,
            digest=digest,
            created_at=ts.isoformat(),
        )
        self._reports[report.report_id] = report
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.shadow_sync",
            subject_id=report.report_id,
            payload={
                "proposal_id": proposal.proposal_id,
                "source_rows": report.source_rows,
                "mapped_rows": report.mapped_rows,
                "rejected_rows": report.rejected_rows,
                "reconciled": report.reconciled,
            },
            occurred_at=ts,
        )
        return report

    def publish(
        self,
        actor: Any,
        *,
        proposal_id: str,
        approval_id: str,
        report_id: str,
        now: Optional[datetime] = None,
    ) -> PublishedMapping:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        proposal = self._proposal(actor, proposal_id)
        report = self._reports.get(report_id)
        if report is None or report.proposal_id != proposal.proposal_id:
            raise DiscoveryError("reconciliation report does not match proposal", code="INVALID_INPUT")
        if not report.reconciled:
            raise DiscoveryError("shadow sync is not reconciled", code="RECONCILIATION_FAILED")
        try:
            approval = self._approvals.get(actor, approval_id)
        except GateError as exc:
            raise DiscoveryError(str(exc), code=exc.code) from exc
        if approval.status is not ApprovalStatus.APPROVED:
            raise DiscoveryError("data-owner approval is not approved", code="APPROVAL_REQUIRED")
        if approval.action_type != "schema_discovery_approval":
            raise DiscoveryError("approval is for a different action", code="APPROVAL_MISMATCH")
        if approval.payload.get("proposal_id") != proposal.proposal_id:
            raise DiscoveryError("approval does not match proposal", code="APPROVAL_MISMATCH")
        if approval.payload.get("version") != proposal.version:
            raise DiscoveryError("approval is for another proposal version", code="APPROVAL_MISMATCH")
        if approval.payload.get("fingerprint") != proposal.fingerprint():
            raise DiscoveryError("proposal changed after approval", code="APPROVAL_MISMATCH")
        key = (proposal.group_id, proposal.school_id, proposal.connector_id, proposal.entity)
        previous = self._publications.get(key)
        version = (previous.version + 1) if previous else proposal.version
        publication = PublishedMapping(
            publication_id=self._id("pub"),
            proposal_id=proposal.proposal_id,
            group_id=proposal.group_id,
            school_id=proposal.school_id,
            connector_id=proposal.connector_id,
            entity=proposal.entity,
            version=version,
            source_fingerprint=proposal.source_fingerprint,
            approval_id=approval_id,
            report_id=report.report_id,
            approved_by=",".join(approval.approver_ids),
            published_at=ts.isoformat(),
            digest=proposal.fingerprint(),
        )
        self._publications[key] = publication
        self._published_proposals[proposal.proposal_id] = proposal
        claim_key = (proposal.group_id, proposal.connector_id, proposal.entity)
        self._claims[claim_key] = {
            "state": "active",
            "version": version,
            "publication_id": publication.publication_id,
            "updated_at": ts.isoformat(),
        }
        for request_id, change in list(self._change_requests.items()):
            if (
                change.group_id == proposal.group_id
                and change.connector_id == proposal.connector_id
                and change.entity == proposal.entity
                and change.status == "open"
                and change.school_id == proposal.school_id
            ):
                self._change_requests[request_id] = replace(
                    change,
                    status="resolved",
                    resolution_proposal_id=proposal.proposal_id,
                    resolved_at=ts.isoformat(),
                )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.mapping_published",
            subject_id=publication.publication_id,
            payload={
                "connector_id": proposal.connector_id,
                "entity": proposal.entity,
                "version": version,
                "approval_id": approval_id,
                "report_id": report.report_id,
                "digest": publication.digest,
            },
            occurred_at=ts,
        )
        return publication

    def monitor_schema(
        self,
        actor: Any,
        *,
        session_id: str,
        entity: str,
        now: Optional[datetime] = None,
    ) -> Optional[SchemaChangeRequest]:
        self._require_staff(actor)
        ts = _now(now, self._clock)
        state = self._session(actor, session_id)
        connector_id = state["connector_id"]
        key = (actor.group_id, actor.school_id, connector_id, entity)
        published = self._publications.get(key)
        if published is None:
            raise DiscoveryError("no published mapping to monitor", code="NO_EVIDENCE")
        snapshot = self.introspect(actor, session_id=session_id, entity=entity, now=ts)
        if snapshot.fingerprint == published.source_fingerprint:
            return None
        proposal = self._published_proposals[published.proposal_id]
        old_fields = {f.source: f for f in proposal.fields}
        new_columns = {c.name: c for c in snapshot.columns}
        details: list[str] = []
        for name in sorted(set(old_fields) - set(new_columns)):
            details.append(f"removed:{name}")
        for name in sorted(set(new_columns) - set(old_fields)):
            details.append(f"added:{name}")
        if not details:
            # Column set unchanged: fingerprint drift is a type/class change.
            details.append("column_type_or_class_changed")
        request = SchemaChangeRequest(
            request_id=self._id("drift"),
            group_id=actor.group_id,
            school_id=actor.school_id,
            connector_id=connector_id,
            entity=entity,
            change_type=details[0].split(":", 1)[0] if ":" in details[0] else "schema_drift",
            details=tuple(details),
            detected_at=ts.isoformat(),
        )
        self._change_requests[request.request_id] = request
        claim_key = (actor.group_id, connector_id, entity)
        self._claims[claim_key] = {
            "state": "paused",
            "request_id": request.request_id,
            "version": published.version,
            "updated_at": ts.isoformat(),
        }
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.schema_drift",
            subject_id=request.request_id,
            payload={
                "connector_id": connector_id,
                "entity": entity,
                "details": details,
                "claims_paused": True,
            },
            occurred_at=ts,
        )
        return request

    def claim_decision(
        self,
        actor: Any,
        *,
        connector_id: str,
        entity: str,
    ) -> dict[str, Any]:
        self._require_staff(actor)
        claim = self._claims.get((actor.group_id, connector_id, entity))
        if claim is None:
            return {
                "allowed": False,
                "state": "not_published",
                "reason": "No approved mapping has been published for this entity.",
            }
        if claim["state"] != "active":
            return {
                "allowed": False,
                "state": claim["state"],
                "reason": "A mapping is paused while a schema change is re-verified.",
                "request_id": claim.get("request_id"),
            }
        return {
            "allowed": True,
            "state": "active",
            "version": claim["version"],
            "publication_id": claim["publication_id"],
        }

    def change_requests(self, actor: Any) -> tuple[SchemaChangeRequest, ...]:
        self._require_staff(actor)
        return tuple(
            sorted(
                (
                    change
                    for change in self._change_requests.values()
                    if change.group_id == actor.group_id and change.school_id == actor.school_id
                ),
                key=lambda c: c.request_id,
            )
        )
