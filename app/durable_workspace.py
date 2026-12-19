"""PostgreSQL-backed work queue, investigation records and notification state.

These adapters extend the existing in-memory domain services with additive
persistence through ``data/migrations/0009_ent_durable_workspace_state.sql``.
Business rules, tenant checks, audit events and Gate verification remain owned
by ``agent_core.work_queue`` and ``domain_engines.investigation.v1``.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Mapping, Optional

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from agent_core.work_queue import (
    DecisionEntry,
    WorkItem,
    WorkItemStatus,
    WorkQueueService,
)
from alan_platform.tenancy import ActorContext, TenantViolation
from app.db import tenant_cursor
from domain_engines.investigation.artifact import (
    ActionProposal,
    Decomposition,
    Finding,
    Hypothesis,
    InvestigationArtifact,
    verify_artifact,
)
from domain_engines.investigation.v1 import (
    InvestigationRecord,
    InvestigationRepository,
    InvestigationV1Error,
    StatisticalCheck,
    replay_hash,
)
from gate.evidence import EvidenceItem


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: Any, *, field: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise InvestigationV1Error(f"{field} is not a valid timestamp") from exc
    else:
        raise InvestigationV1Error(f"{field} is not a valid timestamp")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class PgWorkQueueService(WorkQueueService):
    """Durable WorkQueueService persisting every item and decision entry."""

    def __init__(
        self,
        dsn: str,
        *,
        audit: Any,
        approvals: Any = None,
        outbox: Any = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        super().__init__(
            audit=audit, approvals=approvals, outbox=outbox, clock=clock
        )
        if not isinstance(dsn, str) or not dsn.strip():
            raise InvestigationV1Error("a PostgreSQL DSN is required for durable work items")
        self._dsn = dsn

    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection[Any]]:
        with psycopg.connect(self._dsn, connect_timeout=5) as conn:
            yield conn

    def _load_item(
        self, group_id: str, school_id: str, item_id: str
    ) -> Optional[WorkItem]:
        with self._conn() as conn:
            with tenant_cursor(conn, group_id, school_id) as cur:
                cur.row_factory = dict_row
                cur.execute(
                    "SELECT item_id, group_id, school_id, title, source, owner_id, "
                    "status, due_at, evidence_refs, approval_id, requires_gate, "
                    "created_at, updated_at, decision_log FROM ent_work_item "
                    "WHERE group_id = %s AND school_id = %s AND item_id = %s",
                    (group_id, school_id, item_id),
                )
                row = cur.fetchone()
                return self._row_to_item(row) if row is not None else None

    def _load_all(self, actor: ActorContext) -> tuple[WorkItem, ...]:
        with self._conn() as conn:
            with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                cur.row_factory = dict_row
                cur.execute(
                    "SELECT item_id, group_id, school_id, title, source, owner_id, "
                    "status, due_at, evidence_refs, approval_id, requires_gate, "
                    "created_at, updated_at, decision_log FROM ent_work_item "
                    "WHERE group_id = %s AND school_id = %s ORDER BY item_id",
                    (actor.group_id, actor.school_id),
                )
                return tuple(self._row_to_item(row) for row in cur.fetchall())

    def _foreign_tenant(self, item_id: str) -> Optional[tuple[str, str]]:
        with self._conn() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT group_id, school_id FROM ent_work_item WHERE item_id = %s",
                    (item_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return (str(row["group_id"]), str(row["school_id"]))

    def _next_id(self) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT nextval('ent_work_item_id_seq')"
            ).fetchone()
            if row is None:
                raise InvestigationV1Error("could not allocate a work item identifier")
            return f"wrk_{int(row[0]):04d}"

    @staticmethod
    def _row_to_item(row: Mapping[str, Any]) -> WorkItem:
        entries = tuple(
            DecisionEntry(
                sequence=int(entry["sequence"]),
                at=str(entry["at"]),
                actor_id=str(entry["actor_id"]),
                event=str(entry["event"]),
                note=str(entry.get("note") or ""),
                approval_id=entry.get("approval_id"),
                outbox_id=entry.get("outbox_id"),
                outcome_ref=entry.get("outcome_ref"),
            )
            for entry in (row.get("decision_log") or [])
        )
        return WorkItem(
            item_id=str(row["item_id"]),
            group_id=str(row["group_id"]),
            school_id=str(row["school_id"]),
            title=str(row["title"]),
            source=str(row["source"]),
            owner_id=str(row["owner_id"]),
            status=WorkItemStatus(str(row["status"])),
            due_at=row["due_at"],
            evidence_refs=tuple(str(ref) for ref in (row.get("evidence_refs") or [])),
            approval_id=row.get("approval_id"),
            requires_gate=bool(row.get("requires_gate")),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            decision_log=entries,
        )

    def _save_item(self, item: WorkItem) -> None:
        with self._conn() as conn:
            with tenant_cursor(conn, item.group_id, item.school_id) as cur:
                cur.execute(
                    "INSERT INTO ent_work_item (item_id, group_id, school_id, title, "
                    "source, owner_id, status, due_at, evidence_refs, approval_id, "
                    "requires_gate, created_at, updated_at, decision_log) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (item_id) DO UPDATE SET title = EXCLUDED.title, "
                    "source = EXCLUDED.source, owner_id = EXCLUDED.owner_id, "
                    "status = EXCLUDED.status, due_at = EXCLUDED.due_at, "
                    "evidence_refs = EXCLUDED.evidence_refs, "
                    "approval_id = EXCLUDED.approval_id, "
                    "requires_gate = EXCLUDED.requires_gate, "
                    "updated_at = EXCLUDED.updated_at, "
                    "decision_log = EXCLUDED.decision_log "
                    "WHERE ent_work_item.group_id = EXCLUDED.group_id "
                    "AND ent_work_item.school_id = EXCLUDED.school_id",
                    (
                        item.item_id,
                        item.group_id,
                        item.school_id,
                        item.title,
                        item.source,
                        item.owner_id,
                        item.status.value,
                        item.due_at,
                        Jsonb(list(item.evidence_refs)),
                        item.approval_id,
                        item.requires_gate,
                        item.created_at,
                        item.updated_at,
                        Jsonb([entry.to_dict() for entry in item.decision_log]),
                    ),
                )

    def _find(
        self, actor: ActorContext, item_id: str, *, now: datetime
    ) -> WorkItem:
        if item_id not in self._items:
            loaded = self._load_item(actor.group_id, actor.school_id, item_id)
            if loaded is not None:
                self._items[item_id] = loaded
        if item_id not in self._items:
            foreign = self._foreign_tenant(item_id)
            if foreign is not None and foreign != (actor.group_id, actor.school_id):
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="tenant.cross_denied",
                    subject_id=item_id,
                    payload={
                        "operation": "work_item",
                        "target_group_id": foreign[0],
                        "target_school_id": foreign[1],
                    },
                    occurred_at=now,
                )
                raise TenantViolation("cross-tenant work item access denied")
        return super()._find(actor, item_id, now=now)

    def list_items(
        self,
        actor: ActorContext,
        *,
        status: Optional[WorkItemStatus | str] = None,
        owner_id: Optional[str] = None,
    ) -> tuple[WorkItem, ...]:
        self._require_staff(actor)
        self._items = {item.item_id: item for item in self._load_all(actor)}
        return super().list_items(actor, status=status, owner_id=owner_id)

    def create(
        self,
        actor: ActorContext,
        *,
        title: str,
        source: str,
        owner_id: Optional[str] = None,
        due_at: Optional[datetime] = None,
        evidence_refs: Any = (),
        approval_id: Optional[str] = None,
        requires_gate: bool = False,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> WorkItem:
        next_identifier = self._next_id()
        self._counter = int(next_identifier.split("_", 1)[1]) - 1
        item = super().create(
            actor,
            title=title,
            source=source,
            owner_id=owner_id,
            due_at=due_at,
            evidence_refs=evidence_refs,
            approval_id=approval_id,
            requires_gate=requires_gate,
            note=note,
            now=now,
        )
        self._save_item(item)
        return item

    def add_note(
        self,
        actor: ActorContext,
        item_id: str,
        note: str,
        *,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().add_note(actor, item_id, note, now=now)
        self._save_item(item)
        return item

    def start(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        note: str = "Work started",
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().start(actor, item_id, note=note, now=now)
        self._save_item(item)
        return item

    def handoff(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        to_owner_id: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().handoff(
            actor, item_id, to_owner_id=to_owner_id, reason=reason, now=now
        )
        self._save_item(item)
        return item

    def link_approval(
        self,
        actor: ActorContext,
        item_id: str,
        approval_id: str,
        *,
        note: str = "Approval linked",
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().link_approval(
            actor, item_id, approval_id, note=note, now=now
        )
        self._save_item(item)
        return item

    def block(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().block(actor, item_id, reason=reason, now=now)
        self._save_item(item)
        return item

    def cancel(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().cancel(actor, item_id, reason=reason, now=now)
        self._save_item(item)
        return item

    def complete(
        self,
        actor: ActorContext,
        item_id: str,
        *,
        note: str = "",
        outcome_ref: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> WorkItem:
        item = super().complete(
            actor, item_id, note=note, outcome_ref=outcome_ref, now=now
        )
        self._save_item(item)
        return item


class PgNotificationStateStore:
    """Per-actor in-app notification dismiss/acknowledge status."""

    def __init__(
        self, dsn: str, *, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise InvestigationV1Error("a PostgreSQL DSN is required for notification state")
        self._dsn = dsn
        self._clock = clock

    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection[Any]]:
        with psycopg.connect(self._dsn, connect_timeout=5) as conn:
            yield conn

    def get(self, actor: ActorContext, notification_id: str) -> Optional[str]:
        with self._conn() as conn:
            with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                cur.row_factory = dict_row
                cur.execute(
                    "SELECT status FROM ent_approval_notification_state "
                    "WHERE group_id = %s AND school_id = %s AND actor_id = %s "
                    "AND notification_id = %s",
                    (actor.group_id, actor.school_id, actor.actor_id, notification_id),
                )
                row = cur.fetchone()
                return str(row["status"]) if row is not None else None

    def set(self, actor: ActorContext, notification_id: str, status: str) -> None:
        if status not in ("dismissed", "acknowledged"):
            raise InvestigationV1Error("unknown notification status")
        now = self._clock()
        if now.tzinfo is None:
            raise InvestigationV1Error("notification clock must be timezone-aware")
        with self._conn() as conn:
            with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                cur.execute(
                    "INSERT INTO ent_approval_notification_state (group_id, school_id, "
                    "actor_id, notification_id, status, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (group_id, school_id, actor_id, notification_id) "
                    "DO UPDATE SET status = EXCLUDED.status, updated_at = EXCLUDED.updated_at",
                    (
                        actor.group_id,
                        actor.school_id,
                        actor.actor_id,
                        notification_id,
                        status,
                        now.astimezone(timezone.utc),
                    ),
                )


def _evidence_from_dict(data: Mapping[str, Any]) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=str(data["evidence_id"]),
        metric_id=str(data["metric_id"]),
        metric_version=str(data["metric_version"]),
        query_id=str(data["query_id"]),
        query_plan_hash=str(data["query_plan_hash"]),
        source_system=str(data["source_system"]),
        source_scope=dict(data.get("source_scope") or {}),
        as_of=str(data["as_of"]),
        row_range_or_aggregate_hash=str(data["row_range_or_aggregate_hash"]),
        access_check=dict(data.get("access_check") or {}),
        calculation=str(data["calculation"]),
        value=data.get("value"),
        unit=str(data["unit"]),
        caveats=tuple(str(item) for item in (data.get("caveats") or [])),
        citations=tuple(dict(item) for item in (data.get("citations") or [])),
    )


def _record_from_dict(data: Mapping[str, Any]) -> InvestigationRecord:
    artifact_data = data.get("artifact") or {}
    artifact = InvestigationArtifact(
        artifact_id=str(artifact_data["artifact_id"]),
        version=str(artifact_data["version"]),
        topic=str(artifact_data["topic"]),
        title=str(artifact_data["title"]),
        status=str(artifact_data["status"]),
        trigger_source=str(artifact_data["trigger_source"]),
        created_at=str(artifact_data["created_at"]),
        as_of=str(artifact_data["as_of"]),
        scope=dict(artifact_data.get("scope") or {}),
        assumptions=tuple(str(v) for v in (artifact_data.get("assumptions") or [])),
        metric_definitions=tuple(
            dict(v) for v in (artifact_data.get("metric_definitions") or [])
        ),
        data_quality=tuple(
            dict(v) for v in (artifact_data.get("data_quality") or [])
        ),
        decompositions=tuple(
            Decomposition(
                id=str(d["id"]),
                kind=str(d["kind"]),
                title=str(d["title"]),
                data=dict(d.get("data") or {}),
            )
            for d in (artifact_data.get("decompositions") or [])
        ),
        hypotheses=tuple(
            Hypothesis(
                rank=int(h["rank"]),
                statement=str(h["statement"]),
                evidence_grade=str(h["evidence_grade"]),
                confidence=str(h["confidence"]),
                rationale=str(h["rationale"]),
                evidence_ids=tuple(str(v) for v in (h.get("evidence_ids") or [])),
            )
            for h in (artifact_data.get("hypotheses") or [])
        ),
        findings=tuple(
            Finding(
                id=str(f["id"]),
                text=str(f["text"]),
                evidence_ids=tuple(str(v) for v in (f.get("evidence_ids") or [])),
            )
            for f in (artifact_data.get("findings") or [])
        ),
        caveats=tuple(str(v) for v in (artifact_data.get("caveats") or [])),
        evidence_ledger=tuple(
            _evidence_from_dict(item)
            for item in (artifact_data.get("evidence_ledger") or [])
        ),
        actions=tuple(
            ActionProposal(
                action_id=str(a["action_id"]),
                action_type=str(a["action_type"]),
                action_class=str(a["action_class"]),
                autonomy_level=str(a["autonomy_level"]),
                title=str(a["title"]),
                destination=str(a["destination"]),
                owner_role=str(a["owner_role"]),
                effort=str(a["effort"]),
                expected_effect=str(a["expected_effect"]),
                rationale=str(a["rationale"]),
                evidence_ids=tuple(str(v) for v in (a.get("evidence_ids") or [])),
                recipients=tuple(str(v) for v in (a.get("recipients") or [])),
                payload=dict(a.get("payload") or {}),
            )
            for a in (artifact_data.get("actions") or [])
        ),
        follow_up=dict(artifact_data.get("follow_up") or {}),
    )
    checks = tuple(
        StatisticalCheck(
            kind=str(c["kind"]),
            method=str(c["method"]),
            sample_size=int(c["sample_size"]),
            value=c.get("value"),
            ci_low=c.get("ci_low"),
            ci_high=c.get("ci_high"),
            comparator=str(c.get("comparator") or ""),
            passed=bool(c.get("passed", True)),
            note=str(c.get("note") or ""),
        )
        for c in (data.get("statistical_checks") or [])
    )
    return InvestigationRecord(
        record_id=str(data["record_id"]),
        artifact_id=str(data["artifact_id"]),
        group_id=str(data["group_id"]),
        school_id=str(data["school_id"]),
        schema_version=str(data["schema_version"]),
        topic=str(data["topic"]),
        pattern=str(data["pattern"]),
        title=str(data["title"]),
        status=str(data["status"]),
        created_at=str(data["created_at"]),
        as_of=str(data["as_of"]),
        comparator=str(data["comparator"]),
        owner_actor_id=str(data["owner_actor_id"]),
        artifact=artifact,
        statistical_checks=checks,
        replay_hash=str(data["replay_hash"]),
        record_version=int(data["record_version"]),
        follow_up_subscription=dict(data.get("follow_up_subscription") or {}),
    )


class PgInvestigationRepository(InvestigationRepository):
    """Durable InvestigationRepository preserving artifacts, versions and replay."""

    def __init__(
        self,
        dsn: str,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        super().__init__(audit=audit, clock=clock)
        if not isinstance(dsn, str) or not dsn.strip():
            raise InvestigationV1Error("a PostgreSQL DSN is required for durable investigation records")
        self._dsn = dsn

    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection[Any]]:
        with psycopg.connect(self._dsn, connect_timeout=5) as conn:
            yield conn

    def _foreign_record(
        self, record_id: str, *, group_id: str, school_id: str
    ) -> Optional[tuple[str, str]]:
        with self._conn() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT group_id, school_id FROM ent_investigation_record "
                    "WHERE record_id = %s LIMIT 1",
                    (record_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                scope = (str(row["group_id"]), str(row["school_id"]))
                return scope if scope != (group_id, school_id) else None

    def _deny_cross_tenant(
        self, actor: ActorContext, record_id: str, *, ts: datetime
    ) -> None:
        foreign = self._foreign_record(
            record_id, group_id=actor.group_id, school_id=actor.school_id
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.cross_denied",
            subject_id=record_id,
            payload={
                "why": "investigation record cross-tenant access",
                "target_group_id": foreign[0] if foreign else None,
                "target_school_id": foreign[1] if foreign else None,
            },
            occurred_at=ts,
        )
        raise TenantViolation("cross-tenant investigation record denied")

    def _latest_row(
        self, group_id: str, school_id: str, record_id: str
    ) -> Optional[Mapping[str, Any]]:
        with self._conn() as conn:
            with tenant_cursor(conn, group_id, school_id) as cur:
                cur.row_factory = dict_row
                cur.execute(
                    "SELECT record_json FROM ent_investigation_record "
                    "WHERE group_id = %s AND school_id = %s AND record_id = %s "
                    "ORDER BY record_version DESC LIMIT 1",
                    (group_id, school_id, record_id),
                )
                return cur.fetchone()

    def save(
        self, record: InvestigationRecord, *, now: Optional[datetime] = None
    ) -> InvestigationRecord:
        ts = self._now(now)
        if not record.group_id or not record.school_id:
            raise InvestigationV1Error("tenant scope is required")
        with self._conn() as conn:
            with tenant_cursor(conn, record.group_id, record.school_id) as cur:
                cur.row_factory = dict_row
                record_id = ""
                version = 1
                if record.record_id:
                    cur.execute(
                        "SELECT record_id, MAX(record_version) AS max_version "
                        "FROM ent_investigation_record WHERE group_id = %s "
                        "AND school_id = %s AND record_id = %s "
                        "GROUP BY record_id",
                        (record.group_id, record.school_id, record.record_id),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        record_id = str(row["record_id"])
                        version = int(row["max_version"]) + 1
                    else:
                        cur.execute(
                            "SELECT 1 FROM ent_investigation_record WHERE record_id = %s "
                            "AND (group_id <> %s OR school_id <> %s) LIMIT 1",
                            (record.record_id, record.group_id, record.school_id),
                        )
                        if cur.fetchone() is not None:
                            raise TenantViolation(
                                "record id belongs to another tenant"
                            )
                if not record_id:
                    cur.execute(
                        "SELECT record_id, MAX(record_version) AS max_version "
                        "FROM ent_investigation_record WHERE group_id = %s "
                        "AND school_id = %s AND artifact_id = %s "
                        "GROUP BY record_id ORDER BY record_id LIMIT 1",
                        (record.group_id, record.school_id, record.artifact_id),
                    )
                    row = cur.fetchone()
                    if row is not None:
                        record_id = str(row["record_id"])
                        version = int(row["max_version"]) + 1
                    else:
                        seq = cur.execute(
                            "SELECT nextval('ent_investigation_record_id_seq')"
                        ).fetchone()
                        if seq is None:
                            raise InvestigationV1Error(
                                "could not allocate an investigation record identifier"
                            )
                        raw_seq = seq["nextval"] if isinstance(seq, Mapping) else seq[0]
                        record_id = f"rec_{int(raw_seq):06d}"
                        version = 1
                saved = replace(
                    record,
                    record_id=record_id,
                    record_version=version,
                    replay_hash=replay_hash(
                        record.artifact,
                        record.statistical_checks,
                        record.comparator,
                    ),
                )
                cur.execute(
                    "INSERT INTO ent_investigation_record (group_id, school_id, "
                    "record_id, record_version, artifact_id, topic, pattern, title, "
                    "status, owner_actor_id, replay_hash, created_at, record_json) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        saved.group_id,
                        saved.school_id,
                        saved.record_id,
                        saved.record_version,
                        saved.artifact_id,
                        saved.topic,
                        saved.pattern,
                        saved.title,
                        saved.status,
                        saved.owner_actor_id,
                        saved.replay_hash,
                        _parse_iso(saved.created_at, field="created_at"),
                        Jsonb(saved.to_dict()),
                    ),
                )
        self._audit.append(
            group_id=saved.group_id,
            school_id=saved.school_id,
            actor_id=saved.owner_actor_id,
            event_type="investigation.persisted",
            subject_id=saved.record_id,
            payload={
                "artifact_id": saved.artifact_id,
                "topic": saved.topic,
                "pattern": saved.pattern,
                "version": saved.record_version,
                "replay_hash": saved.replay_hash,
            },
            occurred_at=ts,
        )
        return saved

    def list(self, actor: ActorContext) -> tuple[InvestigationRecord, ...]:
        if actor.actor_type != "staff":
            return ()
        with self._conn() as conn:
            with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                cur.row_factory = dict_row
                cur.execute(
                    "SELECT DISTINCT ON (record_id) record_json "
                    "FROM ent_investigation_record WHERE group_id = %s "
                    "AND school_id = %s ORDER BY record_id, record_version DESC",
                    (actor.group_id, actor.school_id),
                )
                rows = cur.fetchall()
        records = [_record_from_dict(row["record_json"]) for row in rows]
        records.sort(key=lambda r: r.record_id)
        return tuple(records)

    def open(
        self,
        actor: ActorContext,
        record_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> InvestigationRecord:
        if actor.actor_type != "staff":
            raise PermissionError("only staff can open investigation records")
        ts = self._now(now)
        row = self._latest_row(actor.group_id, actor.school_id, record_id)
        if row is None:
            self._deny_cross_tenant(actor, record_id, ts=ts)
            raise KeyError(f"unknown investigation record: {record_id}")
        return _record_from_dict(row["record_json"])

    def get_version(
        self,
        actor: ActorContext,
        record_id: str,
        version: int,
        *,
        now: Optional[datetime] = None,
    ) -> InvestigationRecord:
        if actor.actor_type != "staff":
            raise PermissionError("only staff can read investigation records")
        ts = self._now(now)
        with self._conn() as conn:
            with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
                cur.row_factory = dict_row
                cur.execute(
                    "SELECT record_json FROM ent_investigation_record "
                    "WHERE group_id = %s AND school_id = %s AND record_id = %s "
                    "AND record_version = %s",
                    (actor.group_id, actor.school_id, record_id, version),
                )
                row = cur.fetchone()
                if row is not None:
                    return _record_from_dict(row["record_json"])
                cur.execute(
                    "SELECT 1 FROM ent_investigation_record WHERE record_id = %s "
                    "LIMIT 1",
                    (record_id,),
                )
                exists = cur.fetchone() is not None
        if not exists:
            self._deny_cross_tenant(actor, record_id, ts=ts)
            raise KeyError(f"unknown investigation record: {record_id}")
        raise KeyError(f"unknown investigation record version: {record_id}@{version}")

    def verify_replay(
        self,
        actor: ActorContext,
        record_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> bool:
        record = self.open(actor, record_id, now=now)
        if verify_artifact(record.artifact):
            return False
        expected = replay_hash(
            record.artifact, record.statistical_checks, record.comparator
        )
        if expected != record.replay_hash:
            return False
        self._audit.append(
            group_id=record.group_id,
            school_id=record.school_id,
            actor_id=actor.actor_id,
            event_type="investigation.replayed",
            subject_id=record.record_id,
            payload={"replay_hash": record.replay_hash, "verified": True},
            occurred_at=self._now(now),
        )
        return True

    def follow_up_due(
        self, actor: ActorContext, now: datetime
    ) -> tuple[InvestigationRecord, ...]:
        if now.tzinfo is None:
            raise InvestigationV1Error("follow-up check requires a timezone-aware now")
        if actor.actor_type != "staff":
            return ()
        now_iso = now.isoformat()
        out: list[InvestigationRecord] = []
        for record in self.list(actor):
            sub = record.follow_up_subscription
            if sub.get("status") not in ("proposed_subscription", "active"):
                continue
            due_at = sub.get("due_at")
            if not due_at or str(due_at) > now_iso:
                continue
            out.append(record)
        out.sort(key=lambda r: (str(r.follow_up_subscription.get("due_at")), r.record_id))
        return tuple(out)
