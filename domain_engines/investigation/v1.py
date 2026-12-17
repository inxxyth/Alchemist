"""P2.2 investigation engine v1: patterns, statistical integrity, persistence.

Reuses the Phase 0 generic artifact schema and metrics registry.  Adds clinic,
finance and admissions topics, reusable pattern checks, deterministic statistical
intervals, replayable persisted records and explicit unjustified-refusal paths.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Mapping, Optional, Sequence

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.tenancy import ActorContext, TenantViolation, ensure_tenant
from data.csdm.metrics import (
    MetricDefinition,
    MetricScope,
    MetricResult,
    MetricsRegistry,
    default_registry,
)
from data.csdm.quality import preflight
from domain_engines.investigation.artifact import (
    ActionProposal,
    Decomposition,
    Finding,
    Hypothesis,
    InvestigationArtifact,
    assert_artifact_valid,
    verify_artifact,
)
from domain_engines.investigation.engine import (
    InvestigationEngine,
    stage_artifact_actions,
)
from gate.evidence import EvidenceItem, EvidenceLedger


class InvestigationV1Error(ValueError):
    """Invalid v1 investigation request or record."""


class StigmatisingLabelError(ValueError):
    """Artifact text contains a banned stigmatising label."""


class InvestigationPattern(str, Enum):
    TREND_CHANGE_POINT = "trend_change_point"
    DRIVER_DECOMPOSITION = "driver_decomposition"
    COHORT_CONTROL = "cohort_control"
    EXCEPTION_LIST = "exception_list"
    FORECAST = "forecast"
    FUNNEL = "funnel"
    ROOT_CAUSE_CASE_FILE = "root_cause_case_file"


PATTERN_KINDS = tuple(p.value for p in InvestigationPattern)
SUPPORTED_TOPICS = ("attendance", "assessment", "clinic", "finance", "admissions")
DATASET_FOR_TOPIC = {
    "attendance": "attendance",
    "assessment": "gradebook",
    "clinic": "clinic",
    "finance": "finance",
    "admissions": "admissions",
}
BANNED_STIGMATISING_TERMS = (
    "truant",
    "lazy",
    "bad kid",
    "problem child",
    "delinquent",
    "slow learner",
    "failing student",
    "naughty",
)

SMALL_CELL_THRESHOLD = 5

FINANCE_OVERDUE_COUNT = MetricDefinition(
    metric_id="overdue_fee_invoice_count",
    version="1.0",
    title="Overdue fee invoice count",
    definition="Count of fee invoices with status 'overdue' in the selected school scope.",
    unit="invoices",
    aggregation="count",
    required_entities=("FeeInvoice", "Family"),
)
FINANCE_OVERDUE_TOTAL = MetricDefinition(
    metric_id="overdue_fee_invoice_total",
    version="1.0",
    title="Overdue fee invoice total",
    definition="Sum of amount_aed for fee invoices with status 'overdue' in scope.",
    unit="AED",
    aggregation="sum",
    required_entities=("FeeInvoice",),
)
FINANCE_OVERDUE_FAMILIES = MetricDefinition(
    metric_id="overdue_fee_family_count",
    version="1.0",
    title="Families with overdue fee invoices",
    definition="Distinct families with at least one fee invoice with status 'overdue'.",
    unit="families",
    aggregation="distinct_count",
    required_entities=("FeeInvoice", "Family"),
)
ADMISSIONS_STAGE_COUNT = MetricDefinition(
    metric_id="admissions_stage_count",
    version="1.0",
    title="Admissions funnel stage count",
    definition="Count of applicants at an admissions funnel stage from the school projection.",
    unit="applicants",
    aggregation="count",
    required_entities=("AdmissionApplication", "Enquiry", "Offer"),
)
ADMISSIONS_CONVERSION = MetricDefinition(
    metric_id="admissions_stage_conversion",
    version="1.0",
    title="Admissions stage conversion",
    definition="Percentage of the prior funnel stage that progressed to the selected stage.",
    unit="percent",
    aggregation="rate",
    required_entities=("AdmissionApplication", "Enquiry", "Offer"),
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def assert_no_stigmatising_labels(text: str) -> None:
    lowered = text.casefold()
    for term in BANNED_STIGMATISING_TERMS:
        if term in lowered:
            raise StigmatisingLabelError(
                f"stigmatising label is forbidden in investigation text: {term!r}"
            )


def wilson_interval(successes: int, n: int, *, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        raise ValueError("Wilson interval requires n > 0")
    if successes < 0 or successes > n:
        raise ValueError("successes must be within [0, n]")
    p = successes / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    margin = (
        z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denom
    )
    return (round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4))


def mean_confidence_interval(
    values: Sequence[float], *, z: float = 1.96
) -> dict[str, Any]:
    nums = [float(v) for v in values]
    if not nums:
        raise ValueError("mean confidence interval requires at least one value")
    if any(not math.isfinite(v) for v in nums):
        raise ValueError("values must be finite")
    n = len(nums)
    mean = sum(nums) / n
    if n == 1:
        return {
            "mean": round(mean, 4),
            "ci_low": round(mean, 4),
            "ci_high": round(mean, 4),
            "sample_size": 1,
            "method": "single_value",
        }
    variance = sum((v - mean) ** 2 for v in nums) / (n - 1)
    stderr = math.sqrt(variance / n)
    return {
        "mean": round(mean, 4),
        "ci_low": round(mean - z * stderr, 4),
        "ci_high": round(mean + z * stderr, 4),
        "sample_size": n,
        "method": "normal_approximation",
    }


def detect_change_point(
    values: Sequence[float], *, min_segment: int = 2, min_gap: float = 1.0
) -> Optional[int]:
    nums = [float(v) for v in values]
    if len(nums) < min_segment * 2:
        return None
    best_idx: Optional[int] = None
    best_gap = -1.0
    for idx in range(min_segment, len(nums) - min_segment + 1):
        left = sum(nums[:idx]) / idx
        right = sum(nums[idx:]) / (len(nums) - idx)
        gap = abs(left - right)
        if gap > best_gap:
            best_gap = gap
            best_idx = idx
    if best_idx is None or best_gap < min_gap:
        return None
    return best_idx


def linear_forecast(values: Sequence[float], *, periods: int) -> tuple[float, ...]:
    if periods < 1:
        raise ValueError("periods must be >= 1")
    nums = [float(v) for v in values]
    if not nums:
        raise ValueError("forecast requires at least one value")
    n = len(nums)
    if n == 1:
        return tuple(round(nums[0], 4) for _ in range(periods))
    xs = list(range(1, n + 1))
    x_mean = sum(xs) / n
    y_mean = sum(nums) / n
    denom = sum((x - x_mean) ** 2 for x in xs)
    slope = (
        sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, nums)) / denom
        if denom
        else 0.0
    )
    intercept = y_mean - slope * x_mean
    return tuple(
        round(intercept + slope * (n + offset), 4)
        for offset in range(1, periods + 1)
    )


@dataclass(frozen=True)
class StatisticalCheck:
    kind: str
    method: str
    sample_size: int
    value: Any
    ci_low: Optional[float] = None
    ci_high: Optional[float] = None
    comparator: str = ""
    passed: bool = True
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "method": self.method,
            "sample_size": self.sample_size,
            "value": self.value,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "comparator": self.comparator,
            "passed": self.passed,
            "note": self.note,
        }


@dataclass(frozen=True)
class InvestigationQuery:
    topic: str
    scope: Mapping[str, Any] = None  # type: ignore[assignment]
    pattern: str = InvestigationPattern.ROOT_CAUSE_CASE_FILE.value
    comparator: str = ""
    follow_up_days: int = 14
    trigger_source: str = "human_question"

    def __post_init__(self) -> None:
        if not isinstance(self.topic, str) or not self.topic.strip():
            raise InvestigationV1Error("query topic is required")
        if self.pattern not in PATTERN_KINDS:
            raise InvestigationV1Error(f"unknown investigation pattern: {self.pattern!r}")
        if self.scope is None:
            object.__setattr__(self, "scope", {})
        if not isinstance(self.scope, Mapping):
            raise InvestigationV1Error("query scope must be a mapping")
        object.__setattr__(self, "scope", dict(self.scope))
        if not isinstance(self.follow_up_days, int) or not 1 <= self.follow_up_days <= 365:
            raise InvestigationV1Error("follow_up_days must be an integer 1-365")
        if not isinstance(self.trigger_source, str) or not self.trigger_source.strip():
            raise InvestigationV1Error("trigger_source is required")


@dataclass(frozen=True)
class InvestigationRecord:
    record_id: str
    artifact_id: str
    group_id: str
    school_id: str
    schema_version: str
    topic: str
    pattern: str
    title: str
    status: str
    created_at: str
    as_of: str
    comparator: str
    owner_actor_id: str
    artifact: InvestigationArtifact
    statistical_checks: tuple[StatisticalCheck, ...]
    replay_hash: str
    record_version: int
    follow_up_subscription: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "artifact_id": self.artifact_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "schema_version": self.schema_version,
            "topic": self.topic,
            "pattern": self.pattern,
            "title": self.title,
            "status": self.status,
            "created_at": self.created_at,
            "as_of": self.as_of,
            "comparator": self.comparator,
            "owner_actor_id": self.owner_actor_id,
            "artifact": self.artifact.to_dict(),
            "statistical_checks": [c.to_dict() for c in self.statistical_checks],
            "replay_hash": self.replay_hash,
            "record_version": self.record_version,
            "follow_up_subscription": dict(self.follow_up_subscription),
        }


def replay_hash(
    artifact: InvestigationArtifact,
    checks: Sequence[StatisticalCheck],
    comparator: str,
) -> str:
    payload = {
        "artifact": artifact.to_dict(),
        "statistical_checks": [c.to_dict() for c in checks],
        "comparator": comparator,
    }
    return _sha(_canonical(payload))


@dataclass(frozen=True)
class InvestigationV1Result:
    artifact: Optional[InvestigationArtifact]
    record: Optional[InvestigationRecord]
    refusal: Optional[RefusalEnvelope]
    checks: tuple[StatisticalCheck, ...] = ()

    @property
    def ok(self) -> bool:
        return self.record is not None and self.refusal is None


class InvestigationRepository:
    """Tenant-scoped persisted investigation records with versions and replay checks."""

    def __init__(self, *, audit: Any, clock: Callable[[], datetime] = _utcnow) -> None:
        self._audit = audit
        self._clock = clock
        self._records: dict[str, InvestigationRecord] = {}
        self._versions: dict[str, list[InvestigationRecord]] = {}
        self._by_artifact: dict[tuple[str, str, str], str] = {}
        self._counter = 0

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise InvestigationV1Error("clock must be timezone-aware")
        return ts

    def save(
        self, record: InvestigationRecord, *, now: Optional[datetime] = None
    ) -> InvestigationRecord:
        ts = self._now(now)
        if not record.group_id or not record.school_id:
            raise InvestigationV1Error("tenant scope is required")
        key = (record.group_id, record.school_id, record.artifact_id)
        if record.record_id and record.record_id in self._records:
            existing = self._records[record.record_id]
            if (existing.group_id, existing.school_id) != (
                record.group_id,
                record.school_id,
            ):
                raise TenantViolation("record id belongs to another tenant")
            record_id = record.record_id
            version = len(self._versions[record_id]) + 1
        elif key in self._by_artifact:
            record_id = self._by_artifact[key]
            version = len(self._versions[record_id]) + 1
        else:
            self._counter += 1
            record_id = f"rec_{self._counter:06d}"
            version = 1
            self._by_artifact[key] = record_id
        saved = replace(
            record,
            record_id=record_id,
            record_version=version,
            replay_hash=replay_hash(
                record.artifact, record.statistical_checks, record.comparator
            ),
        )
        self._records[record_id] = saved
        self._versions.setdefault(record_id, []).append(saved)
        self._audit.append(
            group_id=saved.group_id,
            school_id=saved.school_id,
            actor_id=saved.owner_actor_id,
            event_type="investigation.persisted",
            subject_id=record_id,
            payload={
                "artifact_id": saved.artifact_id,
                "topic": saved.topic,
                "pattern": saved.pattern,
                "version": version,
                "replay_hash": saved.replay_hash,
            },
            occurred_at=ts,
        )
        return saved

    def _tenant_record(
        self, actor: ActorContext, record_id: str, *, ts: datetime
    ) -> InvestigationRecord:
        record = self._records.get(record_id)
        if record is None:
            raise KeyError(f"unknown investigation record: {record_id}")
        if record.group_id != actor.group_id or record.school_id != actor.school_id:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=record_id,
                payload={"why": "investigation record cross-tenant access"},
                occurred_at=ts,
            )
            raise TenantViolation("cross-tenant investigation record denied")
        return record

    def list(self, actor: ActorContext) -> tuple[InvestigationRecord, ...]:
        if actor.actor_type != "staff":
            return ()
        records = [
            r
            for r in self._records.values()
            if r.group_id == actor.group_id and r.school_id == actor.school_id
        ]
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
        return self._tenant_record(actor, record_id, ts=self._now(now))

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
        self._tenant_record(actor, record_id, ts=self._now(now))
        versions = self._versions.get(record_id, [])
        for item in versions:
            if item.record_version == version:
                return item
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
        for record in self._records.values():
            if record.group_id != actor.group_id or record.school_id != actor.school_id:
                continue
            sub = record.follow_up_subscription
            if sub.get("status") not in ("proposed_subscription", "active"):
                continue
            due_at = sub.get("due_at")
            if not due_at or str(due_at) > now_iso:
                continue
            out.append(record)
        out.sort(key=lambda r: (str(r.follow_up_subscription.get("due_at")), r.record_id))
        return tuple(out)


def _metric_scope(scope: Mapping[str, Any]) -> MetricScope:
    allowed = {
        "grade",
        "grades",
        "section_id",
        "subject",
        "assessment_id",
        "week_start",
        "week_end",
        "subgroup",
        "student_id",
    }
    kwargs = {k: v for k, v in scope.items() if k in allowed and v is not None}
    if "grades" in kwargs and isinstance(kwargs["grades"], list):
        kwargs["grades"] = tuple(kwargs["grades"])
    return MetricScope(**kwargs)


def _new_artifact_id(
    dataset: Any, actor: ActorContext, topic: str, title: str, as_of: str, pattern: str
) -> str:
    digest = _sha(
        f"{getattr(dataset, 'seed', '')}|{actor.school_id}|{topic}|{pattern}|{title}|{as_of}"
    )[:24]
    return f"inv_{digest}"


def _access_check(actor: ActorContext) -> dict[str, Any]:
    return {
        "actor_id": actor.actor_id,
        "role_ids": list(actor.role_ids),
        "tenant_match": True,
        "group_id": actor.group_id,
        "school_id": actor.school_id,
    }


def _add_evidence(
    ledger: EvidenceLedger,
    *,
    metric_definition: MetricDefinition,
    actor: ActorContext,
    as_of: str,
    value: Any,
    unit: str,
    calculation: str,
    query_plan: Mapping[str, Any],
    aggregate_descriptor: Any,
    source_scope: Optional[Mapping[str, Any]] = None,
    caveats: Sequence[str] = (),
) -> EvidenceItem:
    return ledger.add(
        metric_id=metric_definition.metric_id,
        metric_version=metric_definition.version,
        source_system="csdm-silver",
        source_scope={
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            **dict(source_scope or {}),
        },
        as_of=as_of,
        access_check=_access_check(actor),
        calculation=calculation,
        value=value,
        unit=unit,
        query_plan={"metric_id": metric_definition.metric_id, **dict(query_plan)},
        aggregate_descriptor=aggregate_descriptor,
        caveats=caveats,
    )


def _metric_defs(*definitions: MetricDefinition) -> tuple[dict[str, Any], ...]:
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for definition in definitions:
        seen[(definition.metric_id, definition.version)] = definition.to_dict()
    return tuple(seen[key] for key in sorted(seen))


def _refusal_result(
    code: str,
    *,
    missing: Sequence[str],
    next_steps: Sequence[str],
    detail: str = "",
) -> InvestigationV1Result:
    return InvestigationV1Result(
        artifact=None,
        record=None,
        refusal=refuse(
            code,
            missing=missing,
            next_steps=next_steps,
            detail=detail,
        ),
        checks=(),
    )


def _validate_artifact_text(artifact: InvestigationArtifact) -> None:
    parts: list[str] = []
    for finding in artifact.findings:
        parts.append(finding.text)
    for hypothesis in artifact.hypotheses:
        parts.append(hypothesis.statement)
        parts.append(hypothesis.rationale)
    parts.extend(artifact.caveats)
    for action in artifact.actions:
        parts.append(action.title)
        parts.append(action.expected_effect)
        parts.append(action.rationale)
    for decomposition in artifact.decompositions:
        parts.append(decomposition.title)
    assert_no_stigmatising_labels("\n".join(parts))


class InvestigationServiceV1:
    def __init__(
        self,
        *,
        audit: Any,
        repository: InvestigationRepository,
        registry: Optional[MetricsRegistry] = None,
        engine: Optional[InvestigationEngine] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._repository = repository
        self._registry = registry or default_registry()
        self._engine = engine or InvestigationEngine(registry=self._registry)
        self._clock = clock

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise InvestigationV1Error("investigation clock must be timezone-aware")
        return ts

    def _deny_cross_tenant(self, actor: ActorContext, subject: str, ts: datetime) -> None:
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.cross_denied",
            subject_id=subject,
            payload={"why": "investigation cross-tenant dataset request"},
            occurred_at=ts,
        )

    def investigate(
        self,
        actor: ActorContext,
        dataset: Any,
        query: InvestigationQuery,
        *,
        now: Optional[datetime] = None,
    ) -> InvestigationV1Result:
        ts = self._now(now)
        if not isinstance(query, InvestigationQuery):
            raise InvestigationV1Error("query must be an InvestigationQuery")
        if actor.actor_type != "staff":
            raise PermissionError("only staff can request investigations")
        if getattr(dataset, "group_id", None) != actor.group_id or actor.school_id not in dataset.school_ids():
            self._deny_cross_tenant(actor, query.topic, ts)
            raise TenantViolation("cross-tenant investigation denied")
        if query.topic not in SUPPORTED_TOPICS:
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=["a supported investigation topic"],
                next_steps=[
                    "Choose one of: attendance, assessment, clinic, finance, admissions"
                ],
                detail="I cannot investigate that topic yet because it is not a supported investigation topic.",
            )
        report = preflight(dataset, actor=actor, now=ts, scope=dict(query.scope))
        dataset_name = DATASET_FOR_TOPIC[query.topic]
        stale = report.stale_for(dataset_name)
        if stale is not None:
            return _refusal_result(
                "STALE_DATA",
                missing=[f"a fresh {dataset_name} sync ({stale.message})"],
                next_steps=[stale.remediation, "Then re-run the investigation"],
                detail="I will not compute an investigation from stale source data.",
            )
        if report.has_code("NO_DATA"):
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=["active records in the selected scope"],
                next_steps=["Adjust the grade, section or scope and try again"],
            )

        checks: tuple[StatisticalCheck, ...]
        if query.topic in ("attendance", "assessment"):
            legacy = self._engine.investigate(
                actor,
                dataset,
                topic=query.topic,
                scope=dict(query.scope),
                now=ts,
                trigger_source=query.trigger_source,
            )
            if legacy.refusal is not None or legacy.artifact is None:
                return InvestigationV1Result(
                    artifact=None,
                    record=None,
                    refusal=legacy.refusal,
                    checks=(),
                )
            artifact = legacy.artifact
            checks = self._checks_for_artifact(artifact, query, actor, dataset)
        elif query.topic == "clinic":
            built = self._build_clinic(dataset, actor, query, report, ts)
            if isinstance(built, InvestigationV1Result):
                return built
            artifact, checks = built
        elif query.topic == "finance":
            built = self._build_finance(dataset, actor, query, report, ts)
            if isinstance(built, InvestigationV1Result):
                return built
            artifact, checks = built
        else:
            built = self._build_admissions(dataset, actor, query, report, ts)
            if isinstance(built, InvestigationV1Result):
                return built
            artifact, checks = built

        _validate_artifact_text(artifact)
        issues = verify_artifact(artifact)
        if issues:
            raise InvestigationV1Error(
                "generated artifact failed verification: " + "; ".join(issues)
            )
        assert_artifact_valid(artifact)
        comparator = query.comparator or {
            "attendance": "control_grades",
            "assessment": "control_subject",
            "clinic": "school_baseline",
            "finance": "school_baseline",
            "admissions": "prior_stage",
        }[query.topic]
        follow_up_days = query.follow_up_days
        subscription = {
            **dict(artifact.follow_up),
            "recheck_after_days": follow_up_days,
            "due_at": (ts + timedelta(days=follow_up_days)).isoformat(),
            "subscribed_by": actor.actor_id,
            "status": "proposed_subscription",
        }
        record = InvestigationRecord(
            record_id="",
            artifact_id=artifact.artifact_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            schema_version="1.0",
            topic=query.topic,
            pattern=query.pattern,
            title=artifact.title,
            status="complete",
            created_at=ts.isoformat(),
            as_of=artifact.as_of,
            comparator=comparator,
            owner_actor_id=actor.actor_id,
            artifact=artifact,
            statistical_checks=checks,
            replay_hash=replay_hash(artifact, checks, comparator),
            record_version=0,
            follow_up_subscription=subscription,
        )
        saved = self._repository.save(record, now=ts)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="investigation.created",
            subject_id=saved.record_id,
            payload={
                "artifact_id": saved.artifact_id,
                "topic": saved.topic,
                "pattern": saved.pattern,
                "comparator": saved.comparator,
                "evidence_count": len(saved.artifact.evidence_ledger),
                "replay_hash": saved.replay_hash,
            },
            occurred_at=ts,
        )
        return InvestigationV1Result(
            artifact=saved.artifact,
            record=saved,
            refusal=None,
            checks=saved.statistical_checks,
        )

    def stage_actions(
        self,
        record: InvestigationRecord,
        actor: ActorContext,
        approvals: Any,
        *,
        expires_at: datetime,
        now: Optional[datetime] = None,
    ) -> tuple[Any, ...]:
        ts = self._now(now)
        ensure_tenant(actor, group_id=record.group_id, school_id=record.school_id)
        if verify_artifact(record.artifact):
            raise InvestigationV1Error("cannot stage actions for an invalid artifact")
        staged = stage_artifact_actions(
            record.artifact,
            actor,
            approvals,
            expires_at=expires_at,
            now=ts,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="investigation.actions_staged",
            subject_id=record.record_id,
            payload={
                "approval_ids": [a.id for a in staged],
                "count": len(staged),
            },
            occurred_at=ts,
        )
        return staged

    # ------------------------------------------------------------------
    # Statistical checks and topic builders
    # ------------------------------------------------------------------
    def _checks_for_artifact(
        self,
        artifact: InvestigationArtifact,
        query: InvestigationQuery,
        actor: ActorContext,
        dataset: Any,
    ) -> tuple[StatisticalCheck, ...]:
        target_values: list[float] = []
        control_values: list[float] = []
        for decomp in artifact.decompositions:
            if decomp.kind != "trend_vs_control":
                continue
            for point in decomp.data.get("points", []):
                if point.get("suppressed"):
                    continue
                if isinstance(point.get("value"), (int, float)):
                    target_values.append(float(point["value"]))
                if isinstance(point.get("control_value"), (int, float)):
                    control_values.append(float(point["control_value"]))
        checks: list[StatisticalCheck] = []
        if target_values:
            mean_ci = mean_confidence_interval(target_values)
            if query.pattern == InvestigationPattern.TREND_CHANGE_POINT.value:
                change_idx = detect_change_point(target_values)
                checks.append(
                    StatisticalCheck(
                        kind="trend_change_point",
                        method="max_mean_split",
                        sample_size=mean_ci["sample_size"],
                        value=change_idx,
                        ci_low=mean_ci["ci_low"],
                        ci_high=mean_ci["ci_high"],
                        comparator="prior_period",
                        passed=change_idx is not None,
                        note=(
                            f"Detected change point at series index {change_idx}."
                            if change_idx is not None
                            else "No change point passed the minimum mean-gap threshold."
                        ),
                    )
                )
            if query.pattern == InvestigationPattern.COHORT_CONTROL.value:
                if control_values:
                    target_mean = round(sum(target_values) / len(target_values), 4)
                    control_mean = round(sum(control_values) / len(control_values), 4)
                    diff = round(target_mean - control_mean, 4)
                    note = (
                        f"Target mean {target_mean} minus comparator mean "
                        f"{control_mean} = {diff} over {len(target_values)} periods."
                    )
                    checks.append(
                        StatisticalCheck(
                            kind="cohort_control",
                            method="control_series_difference",
                            sample_size=sum(mean_ci["sample_size"] for _ in [0]),
                            value=diff,
                            ci_low=mean_ci["ci_low"] - control_mean,
                            ci_high=mean_ci["ci_high"] - control_mean,
                            comparator="control_series",
                            passed=len(control_values) == len(target_values),
                            note=note,
                        )
                    )
                else:
                    checks.append(
                        StatisticalCheck(
                            kind="cohort_control",
                            method="control_series_difference",
                            sample_size=mean_ci["sample_size"],
                            value=None,
                            ci_low=mean_ci["ci_low"],
                            ci_high=mean_ci["ci_high"],
                            comparator="unavailable",
                            passed=False,
                            note="No comparator series was available for this scope.",
                        )
                    )
            if not any(
                c.kind in ("trend_change_point", "cohort_control") for c in checks
            ):
                checks.append(
                    StatisticalCheck(
                        kind="summary",
                        method=mean_ci["method"],
                        sample_size=mean_ci["sample_size"],
                        value=mean_ci["mean"],
                        ci_low=mean_ci["ci_low"],
                        ci_high=mean_ci["ci_high"],
                        comparator="prior_period",
                        passed=True,
                        note="Mean of the target trend series with confidence interval.",
                    )
                )
        if not checks:
            # Fallback deterministic check over active students in scope.
            students = [
                s
                for s in dataset.students
                if s.group_id == actor.group_id
                and s.school_id == actor.school_id
                and s.active
            ]
            checks.append(
                StatisticalCheck(
                    kind="summary",
                    method="scope_count",
                    sample_size=max(1, len(students)),
                    value=len(students),
                    comparator="none",
                    passed=True,
                    note="No trend series was available; scope record count is reported.",
                )
            )
        return tuple(checks)

    def _base_artifact_kwargs(
        self,
        *,
        actor: ActorContext,
        dataset: Any,
        query: InvestigationQuery,
        title: str,
        now: datetime,
        assumptions: Sequence[str],
        metric_definitions: Sequence[Mapping[str, Any]],
        report: Any,
        decompositions: Sequence[Decomposition],
        hypotheses: Sequence[Hypothesis],
        findings: Sequence[Finding],
        caveats: Sequence[str],
        ledger: EvidenceLedger,
        actions: Sequence[ActionProposal],
        follow_up: Mapping[str, Any],
    ) -> InvestigationArtifact:
        as_of = now.isoformat()
        artifact_id = _new_artifact_id(
            dataset, actor, query.topic, title, as_of, query.pattern
        )
        return InvestigationArtifact(
            artifact_id=artifact_id,
            version="1.0",
            topic=query.topic,
            title=title,
            status="complete",
            trigger_source=query.trigger_source,
            created_at=as_of,
            as_of=as_of,
            scope={
                "group_id": actor.group_id,
                "school_id": actor.school_id,
                **dict(query.scope),
                "pattern": query.pattern,
            },
            assumptions=tuple(assumptions),
            metric_definitions=tuple(dict(m) for m in metric_definitions),
            data_quality=tuple(f.to_dict() for f in report.findings),
            decompositions=tuple(decompositions),
            hypotheses=tuple(hypotheses),
            findings=tuple(findings),
            caveats=tuple(dict.fromkeys(caveats)),
            evidence_ledger=ledger.items(),
            actions=tuple(actions),
            follow_up=dict(follow_up),
        )

    def _build_clinic(
        self,
        dataset: Any,
        actor: ActorContext,
        query: InvestigationQuery,
        report: Any,
        now: datetime,
    ) -> InvestigationV1Result | tuple[InvestigationArtifact, tuple[StatisticalCheck, ...]]:
        scope = _metric_scope(query.scope)
        result = self._registry.compute("clinic_visit_count", dataset, actor=actor, scope=scope)
        if result.suppressed:
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=[
                    "at least 5 distinct students contributing clinic visits in the selected scope"
                ],
                next_steps=[
                    "Broaden the scope or wait for more visit records",
                    "Do not interpret a suppressed small cell as zero",
                ],
                detail=(
                    "I cannot show a clinic visit investigation because the small-cell "
                    "threshold is not met for this scope."
                ),
            )
        definition = self._registry.definition("clinic_visit_count")
        ledger = EvidenceLedger()
        as_of = now.isoformat()
        overall = _add_evidence(
            ledger,
            metric_definition=definition,
            actor=actor,
            as_of=as_of,
            value=result.value,
            unit=result.unit,
            calculation=result.calculation,
            query_plan=result.query_plan,
            aggregate_descriptor=result.aggregate_descriptor,
            source_scope=result.scope,
        )
        tiles = [
            {
                "label": "Clinic visits in scope",
                "value": result.value,
                "unit": result.unit,
                "evidence_id": overall.evidence_id,
            }
        ]
        bars: list[dict[str, Any]] = []
        section_caveats: list[str] = []
        for section in sorted(
            (
                s
                for s in dataset.sections
                if s.group_id == actor.group_id and s.school_id == actor.school_id
            ),
            key=lambda s: s.section_id,
        ):
            if scope.grade is not None and section.grade != scope.grade:
                continue
            if scope.section_id is not None and section.section_id != scope.section_id:
                continue
            sec_result = self._registry.compute(
                "clinic_visit_count",
                dataset,
                actor=actor,
                scope=replace(scope, section_id=section.section_id),
            )
            if sec_result.suppressed:
                bars.append(
                    {
                        "label": section.label,
                        "value": None,
                        "unit": "visits",
                        "evidence_id": None,
                        "suppressed": True,
                        "suppressed_reason": sec_result.reason or "suppressed",
                    }
                )
                section_caveats.append(
                    f"Section {section.label} was suppressed by small-cell rules ({sec_result.reason})."
                )
                continue
            sec_ev = _add_evidence(
                ledger,
                metric_definition=definition,
                actor=actor,
                as_of=as_of,
                value=sec_result.value,
                unit=sec_result.unit,
                calculation=sec_result.calculation,
                query_plan=sec_result.query_plan,
                aggregate_descriptor=sec_result.aggregate_descriptor,
                source_scope=sec_result.scope,
            )
            bars.append(
                {
                    "label": section.label,
                    "value": sec_result.value,
                    "unit": "visits",
                    "evidence_id": sec_ev.evidence_id,
                    "suppressed": False,
                }
            )
        decompositions = [
            Decomposition(
                id="kpi",
                kind="kpi_tiles",
                title="Clinic visit summary",
                data={"tiles": tiles},
            ),
            Decomposition(
                id="drivers",
                kind="driver_bars",
                title="Clinic visits by section (small cells suppressed)",
                data={"bars": bars},
            ),
        ]
        # Count confidence interval approximated from sample size; no student detail.
        sample_size = int(result.sample_size or 0)
        count = float(result.value)
        se = math.sqrt(count) if count > 0 else 0.0
        checks = (
            StatisticalCheck(
                kind="summary",
                method="normal_approximation_count",
                sample_size=sample_size,
                value=result.value,
                ci_low=round(max(0.0, count - 1.96 * se), 2),
                ci_high=round(count + 1.96 * se, 2),
                comparator="school_baseline",
                passed=sample_size >= SMALL_CELL_THRESHOLD,
                note="Aggregate visit count confidence interval using Poisson-normal approximation.",
            ),
        )
        findings = [
            Finding(
                id="headline",
                text=(
                    f"{result.value} clinic visits were recorded in the selected scope "
                    f"across {sample_size} contributing students."
                ),
                evidence_ids=(overall.evidence_id,),
            ),
            Finding(
                id="dq",
                text=(
                    "Data-quality preflight completed; findings and caveats are listed "
                    "before any operational action."
                ),
                evidence_ids=(overall.evidence_id,),
            ),
        ]
        hypotheses = [
            Hypothesis(
                rank=1,
                statement=(
                    "Clinic visits are concentrated in particular sections rather than "
                    "spread evenly across the school."
                ),
                evidence_grade="A",
                confidence="medium",
                rationale="Deterministic decomposition by section with small cells suppressed.",
                evidence_ids=(overall.evidence_id,),
            ),
            Hypothesis(
                rank=2,
                statement=(
                    "Any cluster signal should be checked against attendance and "
                    "data-quality context before operational follow-up."
                ),
                evidence_grade="B",
                confidence="medium",
                rationale="Cross-domain corroboration is not established by this artifact alone.",
                evidence_ids=(overall.evidence_id,),
            ),
        ]
        actions = [
            ActionProposal(
                action_id="clinic-review",
                action_type="clinic_review",
                action_class="DRAFT_INTERNAL",
                autonomy_level="L2",
                title="Draft a clinic review task for the clinical lead",
                destination="internal:work_queue",
                owner_role="head_of_clinic",
                effort="low",
                expected_effect="Create an internal review note without exposing clinical details",
                rationale="Operational review stays internal and never sends a parent message automatically.",
                evidence_ids=(overall.evidence_id,),
            )
        ]
        artifact = self._base_artifact_kwargs(
            actor=actor,
            dataset=dataset,
            query=query,
            title="Clinic visit investigation",
            now=now,
            assumptions=(
                "Clinic visits are aggregated; individual notes and student identities are never exposed.",
                "Counts below the small-cell threshold are suppressed rather than shown as zero.",
            ),
            metric_definitions=_metric_defs(definition),
            report=report,
            decompositions=decompositions,
            hypotheses=hypotheses,
            findings=findings,
            caveats=[
                "Clinic detail is aggregated and student-level notes are excluded.",
                *section_caveats,
            ],
            ledger=ledger,
            actions=actions,
            follow_up={
                "metric_id": "clinic_visit_count",
                "recheck_after_days": query.follow_up_days,
                "status": "proposed_subscription",
            },
        )
        return artifact, checks

    def _build_finance(
        self,
        dataset: Any,
        actor: ActorContext,
        query: InvestigationQuery,
        report: Any,
        now: datetime,
    ) -> InvestigationV1Result | tuple[InvestigationArtifact, tuple[StatisticalCheck, ...]]:
        scope = query.scope
        grade = scope.get("grade")
        section_id = scope.get("section_id")
        allowed_students = {
            s.student_id
            for s in dataset.students
            if s.group_id == actor.group_id
            and s.school_id == actor.school_id
            and s.active
            and (grade is None or s.grade == grade)
            and (section_id is None or s.section_id == section_id)
        }
        overdue = [
            inv
            for inv in sorted(dataset.fee_invoices, key=lambda i: i.invoice_id)
            if inv.group_id == actor.group_id
            and inv.school_id == actor.school_id
            and inv.status == "overdue"
            and (not allowed_students or inv.student_id in allowed_students)
        ]
        families = sorted({inv.family_id for inv in overdue})
        if len(overdue) < SMALL_CELL_THRESHOLD or len(families) < SMALL_CELL_THRESHOLD:
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=["at least 5 overdue invoices across at least 5 families in scope"],
                next_steps=[
                    "Broaden the scope or wait for more billing records",
                    "Do not treat a suppressed small cell as zero",
                ],
                detail=(
                    "I cannot show an overdue-fee investigation because the small-cell "
                    "or minimum-count threshold is not met."
                ),
            )
        ledger = EvidenceLedger()
        as_of = now.isoformat()
        total_amount = round(sum(float(inv.amount_aed) for inv in overdue), 2)
        common_qp = {
            "group_id": actor.group_id,
            "school_id": actor.school_id,
            "scope": dict(scope),
            "status": "overdue",
        }
        count_ev = _add_evidence(
            ledger,
            metric_definition=FINANCE_OVERDUE_COUNT,
            actor=actor,
            as_of=as_of,
            value=len(overdue),
            unit="invoices",
            calculation="value = count(fee_invoices where status = overdue)",
            query_plan=common_qp,
            aggregate_descriptor={"invoice_ids": [i.invoice_id for i in overdue], "count": len(overdue)},
        )
        total_ev = _add_evidence(
            ledger,
            metric_definition=FINANCE_OVERDUE_TOTAL,
            actor=actor,
            as_of=as_of,
            value=total_amount,
            unit="AED",
            calculation="value = sum(amount_aed where status = overdue)",
            query_plan=common_qp,
            aggregate_descriptor={"invoice_ids": [i.invoice_id for i in overdue], "total": total_amount},
        )
        families_ev = _add_evidence(
            ledger,
            metric_definition=FINANCE_OVERDUE_FAMILIES,
            actor=actor,
            as_of=as_of,
            value=len(families),
            unit="families",
            calculation="value = count(distinct family_id where status = overdue)",
            query_plan=common_qp,
            aggregate_descriptor={"family_count": len(families)},
        )
        tiles = [
            {
                "label": "Overdue invoices",
                "value": len(overdue),
                "unit": "invoices",
                "evidence_id": count_ev.evidence_id,
            },
            {
                "label": "Overdue total",
                "value": total_amount,
                "unit": "AED",
                "evidence_id": total_ev.evidence_id,
            },
            {
                "label": "Families with overdue invoices",
                "value": len(families),
                "unit": "families",
                "evidence_id": families_ev.evidence_id,
            },
        ]
        bands = (
            ("Up to AED 2750", [i for i in overdue if float(i.amount_aed) <= 2750.0]),
            ("Above AED 2750", [i for i in overdue if float(i.amount_aed) > 2750.0]),
        )
        bars: list[dict[str, Any]] = []
        band_caveats: list[str] = []
        for label, rows in bands:
            band_families = {i.family_id for i in rows}
            if len(band_families) < SMALL_CELL_THRESHOLD:
                bars.append(
                    {
                        "label": label,
                        "value": None,
                        "unit": "invoices",
                        "evidence_id": None,
                        "suppressed": True,
                        "suppressed_reason": "small_cell_suppression",
                    }
                )
                band_caveats.append(f"{label} band was suppressed by small-cell rules.")
                continue
            band_ev = _add_evidence(
                ledger,
                metric_definition=FINANCE_OVERDUE_COUNT,
                actor=actor,
                as_of=as_of,
                value=len(rows),
                unit="invoices",
                calculation="value = count(fee_invoices in amount band where status = overdue)",
                query_plan={**common_qp, "band": label},
                aggregate_descriptor={"invoice_ids": [i.invoice_id for i in rows], "count": len(rows)},
                source_scope={"band": label},
            )
            bars.append(
                {
                    "label": label,
                    "value": len(rows),
                    "unit": "invoices",
                    "evidence_id": band_ev.evidence_id,
                    "suppressed": False,
                }
            )
        amounts = [float(i.amount_aed) for i in overdue]
        mean_ci = mean_confidence_interval(amounts)
        checks: list[StatisticalCheck] = []
        if query.pattern == InvestigationPattern.FORECAST.value:
            projected = linear_forecast(amounts, periods=1)[0]
            checks.append(
                StatisticalCheck(
                    kind="forecast",
                    method="linear_trend_projection",
                    sample_size=mean_ci["sample_size"],
                    value=round(projected, 2),
                    ci_low=mean_ci["ci_low"],
                    ci_high=mean_ci["ci_high"],
                    comparator="amount_distribution",
                    passed=True,
                    note=(
                        "Indicative linear projection of the overdue invoice amount "
                        "distribution; not a forecast of future revenue."
                    ),
                )
            )
        else:
            checks.append(
                StatisticalCheck(
                    kind="summary",
                    method=mean_ci["method"],
                    sample_size=mean_ci["sample_size"],
                    value=mean_ci["mean"],
                    ci_low=mean_ci["ci_low"],
                    ci_high=mean_ci["ci_high"],
                    comparator="school_baseline",
                    passed=True,
                    note="Mean overdue invoice amount with confidence interval.",
                )
            )
        decompositions = [
            Decomposition(
                id="kpi",
                kind="kpi_tiles",
                title="Overdue fee summary",
                data={"tiles": tiles},
            ),
            Decomposition(
                id="drivers",
                kind="driver_bars",
                title="Overdue invoices by amount band",
                data={"bars": bars},
            ),
        ]
        findings = [
            Finding(
                id="headline",
                text=(
                    f"{len(overdue)} overdue invoices across {len(families)} families "
                    f"total AED {total_amount}."
                ),
                evidence_ids=(count_ev.evidence_id, total_ev.evidence_id, families_ev.evidence_id),
            ),
            Finding(
                id="dq",
                text="Data-quality preflight completed before billing calculations.",
                evidence_ids=(count_ev.evidence_id,),
            ),
        ]
        hypotheses = [
            Hypothesis(
                rank=1,
                statement=(
                    "Overdue balances are distributed across multiple families rather "
                    "than concentrated in a single account."
                ),
                evidence_grade="A",
                confidence="high",
                rationale="Distinct family count is derived directly from overdue invoice rows.",
                evidence_ids=(families_ev.evidence_id, count_ev.evidence_id),
            ),
            Hypothesis(
                rank=2,
                statement=(
                    "Follow-up should use internal draft tasks first and never send "
                    "fee escalation without named human approval."
                ),
                evidence_grade="B",
                confidence="high",
                rationale="Policy requires staged human approval for external fee communication.",
                evidence_ids=(count_ev.evidence_id,),
            ),
        ]
        actions = [
            ActionProposal(
                action_id="fee-follow-up",
                action_type="fee_reminder",
                action_class="DRAFT_INTERNAL",
                autonomy_level="L2",
                title="Draft internal fee follow-up work item",
                destination="internal:work_queue",
                owner_role="bursar",
                effort="medium",
                expected_effect="Prepare an internal follow-up list without sending any parent message",
                rationale="External fee communication remains staged through the Gate only.",
                evidence_ids=(count_ev.evidence_id, families_ev.evidence_id),
            )
        ]
        artifact = self._base_artifact_kwargs(
            actor=actor,
            dataset=dataset,
            query=query,
            title="Overdue fee investigation",
            now=now,
            assumptions=(
                "Overdue means fee invoice status equals 'overdue' in this synthetic CSDM projection.",
                "Amounts are aggregated; no family contact details are included.",
            ),
            metric_definitions=_metric_defs(
                FINANCE_OVERDUE_COUNT, FINANCE_OVERDUE_TOTAL, FINANCE_OVERDUE_FAMILIES
            ),
            report=report,
            decompositions=decompositions,
            hypotheses=hypotheses,
            findings=findings,
            caveats=[
                "Fee follow-up is internal-only until a named human approves any external message.",
                *band_caveats,
            ],
            ledger=ledger,
            actions=actions,
            follow_up={
                "metric_id": "overdue_fee_invoice_count",
                "recheck_after_days": query.follow_up_days,
                "status": "proposed_subscription",
            },
        )
        return artifact, tuple(checks)

    def _build_admissions(
        self,
        dataset: Any,
        actor: ActorContext,
        query: InvestigationQuery,
        report: Any,
        now: datetime,
    ) -> InvestigationV1Result | tuple[InvestigationArtifact, tuple[StatisticalCheck, ...]]:
        markers = dataset.markers if isinstance(dataset.markers, Mapping) else {}
        funnel = markers.get("admissions_funnel")
        if not isinstance(funnel, Mapping) or not funnel:
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=["an admissions funnel projection for this school"],
                next_steps=[
                    "Connect or refresh the admissions source for this school",
                    "Then re-run the admissions investigation",
                ],
                detail="I cannot show an admissions funnel because no funnel projection is available.",
            )
        stages: list[tuple[str, int]] = []
        for stage, raw in funnel.items():
            name = str(stage).strip()
            try:
                count = int(raw)
            except (TypeError, ValueError):
                return _refusal_result(
                    "INSUFFICIENT_DATA",
                    missing=[f"a numeric count for admissions stage {name!r}"],
                    next_steps=["Correct the admissions funnel projection and try again"],
                )
            if count < 0:
                return _refusal_result(
                    "INSUFFICIENT_DATA",
                    missing=[f"a non-negative count for admissions stage {name!r}"],
                    next_steps=["Correct the admissions funnel projection and try again"],
                )
            stages.append((name, count))
        if len(stages) < 2:
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=["at least two admissions funnel stages"],
                next_steps=["Provide a multi-stage admissions funnel projection"],
            )
        if any(count < SMALL_CELL_THRESHOLD for _, count in stages):
            return _refusal_result(
                "INSUFFICIENT_DATA",
                missing=["at least 5 applicants at every funnel stage in scope"],
                next_steps=[
                    "Broaden the scope or wait for more applicant records",
                    "Do not treat a suppressed small cell as zero",
                ],
                detail=(
                    "I cannot show an admissions funnel because at least one stage is "
                    "below the small-cell threshold."
                ),
            )
        ledger = EvidenceLedger()
        as_of = now.isoformat()
        stage_ev: dict[str, EvidenceItem] = {}
        for name, count in stages:
            stage_ev[name] = _add_evidence(
                ledger,
                metric_definition=ADMISSIONS_STAGE_COUNT,
                actor=actor,
                as_of=as_of,
                value=count,
                unit="applicants",
                calculation=f"value = count(applicants at stage '{name}')",
                query_plan={
                    "group_id": actor.group_id,
                    "school_id": actor.school_id,
                    "stage": name,
                },
                aggregate_descriptor={"stage": name, "count": count},
                source_scope={"stage": name},
            )
        conversion_ev: dict[tuple[str, str], EvidenceItem] = {}
        for idx in range(1, len(stages)):
            prev_name, prev_count = stages[idx - 1]
            name, count = stages[idx]
            rate = round(100.0 * count / prev_count, 2)
            conversion_ev[(prev_name, name)] = _add_evidence(
                ledger,
                metric_definition=ADMISSIONS_CONVERSION,
                actor=actor,
                as_of=as_of,
                value=rate,
                unit="percent",
                calculation=f"rate = round(100 * {name} / {prev_name}, 2)",
                query_plan={
                    "group_id": actor.group_id,
                    "school_id": actor.school_id,
                    "from_stage": prev_name,
                    "to_stage": name,
                },
                aggregate_descriptor={
                    "from_stage": prev_name,
                    "from_count": prev_count,
                    "to_stage": name,
                    "to_count": count,
                },
                source_scope={"from_stage": prev_name, "to_stage": name},
            )
        first_name, first_count = stages[0]
        last_name, last_count = stages[-1]
        overall_rate = round(100.0 * last_count / first_count, 2)
        overall_ev = _add_evidence(
            ledger,
            metric_definition=ADMISSIONS_CONVERSION,
            actor=actor,
            as_of=as_of,
            value=overall_rate,
            unit="percent",
            calculation=f"rate = round(100 * {last_name} / {first_name}, 2)",
            query_plan={
                "group_id": actor.group_id,
                "school_id": actor.school_id,
                "from_stage": first_name,
                "to_stage": last_name,
            },
            aggregate_descriptor={
                "from_stage": first_name,
                "from_count": first_count,
                "to_stage": last_name,
                "to_count": last_count,
            },
            source_scope={"from_stage": first_name, "to_stage": last_name},
        )
        tiles = [
            {
                "label": f"{first_name.title()} to {last_name.title()} conversion",
                "value": overall_rate,
                "unit": "percent",
                "evidence_id": overall_ev.evidence_id,
            },
            {
                "label": f"{first_name.title()} applicants",
                "value": first_count,
                "unit": "applicants",
                "evidence_id": stage_ev[first_name].evidence_id,
            },
            {
                "label": f"{last_name.title()} applicants",
                "value": last_count,
                "unit": "applicants",
                "evidence_id": stage_ev[last_name].evidence_id,
            },
        ]
        bars = []
        for idx in range(1, len(stages)):
            prev_name, prev_count = stages[idx - 1]
            name, count = stages[idx]
            ev = conversion_ev[(prev_name, name)]
            bars.append(
                {
                    "label": f"{prev_name} to {name}",
                    "value": round(100.0 * count / prev_count, 2),
                    "unit": "percent",
                    "evidence_id": ev.evidence_id,
                    "suppressed": False,
                }
            )
        points = [
            {
                "label": name,
                "value": count,
                "evidence_id": stage_ev[name].evidence_id,
                "suppressed": False,
            }
            for name, count in stages
        ]
        decompositions = [
            Decomposition(
                id="kpi",
                kind="kpi_tiles",
                title="Admissions funnel summary",
                data={"tiles": tiles},
            ),
            Decomposition(
                id="drivers",
                kind="driver_bars",
                title="Stage-to-stage conversion rates",
                data={"bars": bars},
            ),
            Decomposition(
                id="funnel",
                kind="trend_vs_control",
                title="Applicants by admissions stage",
                data={"points": points, "value_label": "Applicants", "control_label": "No comparator"},
            ),
        ]
        ci_low, ci_high = wilson_interval(last_count, first_count)
        checks = (
            StatisticalCheck(
                kind="funnel",
                method="wilson_interval",
                sample_size=first_count,
                value=overall_rate,
                ci_low=round(ci_low * 100.0, 2),
                ci_high=round(ci_high * 100.0, 2),
                comparator="prior_stage",
                passed=True,
                note="Overall funnel conversion with Wilson 95% interval on applicant counts.",
            ),
        )
        findings = [
            Finding(
                id="headline",
                text=(
                    f"{last_count} of {first_count} {first_name} applicants reached "
                    f"{last_name} ({overall_rate}% overall conversion)."
                ),
                evidence_ids=(overall_ev.evidence_id, stage_ev[first_name].evidence_id, stage_ev[last_name].evidence_id),
            ),
            Finding(
                id="dq",
                text="Data-quality preflight completed before funnel calculations.",
                evidence_ids=(overall_ev.evidence_id,),
            ),
        ]
        hypotheses = [
            Hypothesis(
                rank=1,
                statement=(
                    "Conversion loss is concentrated at specific handoff stages rather "
                    "than spread evenly across the funnel."
                ),
                evidence_grade="A",
                confidence="high",
                rationale="Stage conversion bars are computed directly from stage counts.",
                evidence_ids=tuple(e.evidence_id for e in conversion_ev.values()),
            ),
            Hypothesis(
                rank=2,
                statement=(
                    "Applicant follow-up should be reviewed internally before any "
                    "family-facing message is staged."
                ),
                evidence_grade="B",
                confidence="medium",
                rationale="External family communication always requires named human approval.",
                evidence_ids=(overall_ev.evidence_id,),
            ),
        ]
        actions = [
            ActionProposal(
                action_id="admissions-follow-up",
                action_type="admissions_review",
                action_class="DRAFT_INTERNAL",
                autonomy_level="L2",
                title="Draft an admissions conversion review task",
                destination="internal:work_queue",
                owner_role="admissions",
                effort="low",
                expected_effect="Prepare an internal review note with no applicant contact details",
                rationale="No family-facing outreach is sent without the Gate.",
                evidence_ids=(overall_ev.evidence_id,),
            )
        ]
        artifact = self._base_artifact_kwargs(
            actor=actor,
            dataset=dataset,
            query=query,
            title="Admissions funnel investigation",
            now=now,
            assumptions=(
                "Stage counts come from the school's admissions funnel projection.",
                "No applicant or family personal data is included in the artifact.",
            ),
            metric_definitions=_metric_defs(ADMISSIONS_STAGE_COUNT, ADMISSIONS_CONVERSION),
            report=report,
            decompositions=decompositions,
            hypotheses=hypotheses,
            findings=findings,
            caveats=[
                "Admissions data is a projection and should be refreshed before high-stakes decisions.",
            ],
            ledger=ledger,
            actions=actions,
            follow_up={
                "metric_id": "admissions_stage_conversion",
                "recheck_after_days": query.follow_up_days,
                "status": "proposed_subscription",
            },
        )
        return artifact, checks
