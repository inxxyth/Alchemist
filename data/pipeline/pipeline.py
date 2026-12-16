"""Phase 1 P1.5 synthetic data pipeline, ingestion tracking and Data Health."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, PrivilegeViolation, TenantViolation
from data.csdm.quality import DataQualityReport

PRODUCTION_SOURCE_TIERS = (1, 2, 3)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class DataHealth:
    score: int
    grade: str
    reasons: tuple[str, ...]
    remediation: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "grade": self.grade,
            "reasons": list(self.reasons),
            "remediation": list(self.remediation),
        }


def assess_data_health(report: DataQualityReport) -> DataHealth:
    score = 100
    reasons: list[str] = []
    remediation: list[str] = []
    for finding in report.findings:
        penalty = {"high": 30, "medium": 15, "low": 5}.get(finding.severity, 10)
        score = max(0, score - penalty)
        reasons.append(f"{finding.code}: {finding.message}")
        if finding.remediation and finding.remediation not in remediation:
            remediation.append(finding.remediation)
    if score >= 85:
        grade = "healthy"
    elif score >= 60:
        grade = "needs_attention"
    else:
        grade = "degraded"
    return DataHealth(
        score=score,
        grade=grade,
        reasons=tuple(reasons),
        remediation=tuple(remediation),
    )


@dataclass(frozen=True)
class SourceConfig:
    group_id: str
    school_id: str
    source_id: str
    tier: int
    schema: Mapping[str, tuple[str, ...]]


@dataclass
class _SourceState:
    config: SourceConfig
    revision: int = 0
    watermark: str = "rev-0000"
    last_digest: str = ""
    last_success_at: Optional[datetime] = None
    batches: list[dict[str, Any]] = None  # type: ignore[assignment]
    rows: dict[str, dict[str, dict[str, Any]]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.batches is None:
            self.batches = []
        if self.rows is None:
            self.rows = {}


@dataclass(frozen=True)
class IngestionReport:
    source_id: str
    revision: int
    watermark: str
    rows_read: int
    rows_upserted: int
    rows_skipped: int
    drift_fields: tuple[str, ...]
    claims_blocked: bool
    freshness_hours: float
    data_health: DataHealth
    remediation: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "revision": self.revision,
            "watermark": self.watermark,
            "rows_read": self.rows_read,
            "rows_upserted": self.rows_upserted,
            "rows_skipped": self.rows_skipped,
            "drift_fields": list(self.drift_fields),
            "claims_blocked": self.claims_blocked,
            "freshness_hours": self.freshness_hours,
            "data_health": self.data_health.to_dict(),
            "remediation": list(self.remediation),
        }


class DataPipeline:
    """Additive synthetic ingestion pipeline with immutable batch history."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _utcnow,
        freshness_max_hours: float = 6.0,
    ) -> None:
        self._clock = clock
        self._freshness_max_hours = freshness_max_hours
        self._sources: dict[tuple[str, str, str], _SourceState] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        return ts

    def register_source(
        self,
        actor: ActorContext,
        source_id: str,
        *,
        tier: int,
        schema: Mapping[str, Sequence[str]],
    ) -> SourceConfig:
        if actor.actor_type != "staff" or "it_admin" not in actor.role_ids:
            raise PrivilegeViolation("source registration requires an IT Admin session")
        if tier not in PRODUCTION_SOURCE_TIERS:
            raise ValueError("only production connector tiers 1-3 may be registered")
        if not source_id.strip() or not schema:
            raise ValueError("source_id and schema are required")
        normalized = {
            str(entity): tuple(str(field) for field in fields)
            for entity, fields in schema.items()
            if str(entity).strip()
        }
        if not normalized or any(not fields for fields in normalized.values()):
            raise ValueError("every entity needs at least one schema field")
        key = (actor.group_id, actor.school_id, source_id)
        if key in self._sources:
            raise ValueError(f"source already registered: {source_id}")
        config = SourceConfig(
            group_id=actor.group_id,
            school_id=actor.school_id,
            source_id=source_id,
            tier=tier,
            schema=normalized,
        )
        self._sources[key] = _SourceState(config=config)
        return config

    def _state(self, actor: ActorContext, source_id: str) -> _SourceState:
        key = (actor.group_id, actor.school_id, source_id)
        state = self._sources.get(key)
        if state is not None:
            return state
        if any(k[2] == source_id for k in self._sources):
            raise TenantViolation("source belongs to a different tenant")
        raise ValueError(f"unknown source: {source_id}")

    @staticmethod
    def _normalize_snapshot(
        snapshot: Mapping[str, Sequence[Mapping[str, Any]]]
    ) -> dict[str, list[dict[str, Any]]]:
        normalized: dict[str, list[dict[str, Any]]] = {}
        for entity, rows in sorted(snapshot.items()):
            normalized[str(entity)] = [
                json.loads(json.dumps(dict(row), sort_keys=True, default=str))
                for row in rows
            ]
        return normalized

    @staticmethod
    def _digest(snapshot: Mapping[str, Sequence[Mapping[str, Any]]]) -> str:
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _row_hash(row: Mapping[str, Any]) -> str:
        canonical = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def ingest(
        self,
        actor: ActorContext,
        source_id: str,
        snapshot: Mapping[str, Sequence[Mapping[str, Any]]],
        *,
        now: Optional[datetime] = None,
    ) -> IngestionReport:
        ts = self._now(now)
        state = self._state(actor, source_id)
        normalized = self._normalize_snapshot(snapshot)
        digest = self._digest(normalized)
        drift: list[str] = []
        total_read = 0
        upserted = 0
        skipped = 0

        for entity, rows in normalized.items():
            declared = set(state.config.schema.get(entity, ()))
            if entity not in state.config.schema:
                drift.append(f"{entity}.<entity>")
            total_read += len(rows)
            for row in rows:
                if declared:
                    for field in sorted(set(row.keys()) - declared):
                        token = f"{entity}.{field}"
                        if token not in drift:
                            drift.append(token)
        drift_fields = tuple(sorted(drift))

        if digest != state.last_digest:
            state.last_success_at = ts
            state.revision += 1
            state.watermark = f"rev-{state.revision:04d}"
            state.last_digest = digest
            for entity, rows in normalized.items():
                if entity not in state.config.schema:
                    continue
                target = state.rows.setdefault(entity, {})
                for row in rows:
                    row_id = str(row.get("id", ""))
                    if not row_id:
                        continue
                    row_hash = self._row_hash(row)
                    existing = target.get(row_id)
                    if existing is not None and existing["hash"] == row_hash:
                        skipped += 1
                    else:
                        target[row_id] = {"row": dict(row), "hash": row_hash}
                        upserted += 1
        else:
            skipped = total_read
        state.batches.append(
            {
                "revision": state.revision,
                "watermark": state.watermark,
                "digest": digest,
                "ingested_at": ts.isoformat(),
                "rows_read": total_read,
                "rows_upserted": upserted,
                "rows_skipped": skipped,
            }
        )

        age_hours = 0.0
        if state.last_success_at is not None:
            age_hours = max(
                0.0,
                (ts - state.last_success_at).total_seconds() / 3600.0,
            )
        freshness = round(age_hours, 2)
        score = 100
        reasons: list[str] = []
        remediation: list[str] = []
        if drift_fields:
            score -= 40
            reasons.append(
                "schema drift detected for fields: " + ", ".join(drift_fields)
            )
            remediation.append(
                "Review the connector schema change and map or reject the new fields"
            )
        if freshness > self._freshness_max_hours:
            score -= 20
            reasons.append(f"source sync is {freshness} hours old")
            remediation.append("Refresh the connector sync")
        score = max(0, score)
        grade = "healthy" if score >= 85 else "needs_attention" if score >= 60 else "degraded"
        health = DataHealth(
            score=score,
            grade=grade,
            reasons=tuple(reasons),
            remediation=tuple(remediation),
        )
        return IngestionReport(
            source_id=source_id,
            revision=state.revision,
            watermark=state.watermark,
            rows_read=total_read,
            rows_upserted=upserted,
            rows_skipped=skipped,
            drift_fields=drift_fields,
            claims_blocked=bool(drift_fields),
            freshness_hours=freshness,
            data_health=health,
            remediation=health.remediation,
        )

    def batch_count(self, actor: ActorContext, source_id: str) -> int:
        state = self._state(actor, source_id)
        return len(state.batches)

    def current_rows(
        self,
        actor: ActorContext,
        source_id: str,
        entity: str,
    ) -> tuple[dict[str, Any], ...]:
        state = self._state(actor, source_id)
        rows = state.rows.get(entity, {})
        return tuple(dict(rows[key]["row"]) for key in sorted(rows))
