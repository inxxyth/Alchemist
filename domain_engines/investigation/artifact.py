"""Typed investigation artifact schema and verifier.

The artifact is topic-agnostic: one schema (KPI tiles, driver bars,
trend-vs-control, ranked hypotheses, caveats, evidence ledger, actions,
follow-up) rendered by one generic Canvas renderer.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from gate.evidence import EvidenceItem

VALID_EVIDENCE_GRADES = ("A", "B", "C")
VALID_ACTION_CLASSES = (
    "READ",
    "ANALYZE",
    "DRAFT_INTERNAL",
    "INTERNAL_WRITE",
    "EXTERNAL_SEND",
    "RECORD_WRITE",
    "HIGH_STAKES",
    "ADMIN",
)
VALID_AUTONOMY_LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")
DECOMPOSITION_KINDS = (
    "kpi_tiles",
    "driver_bars",
    "trend_vs_control",
)

_DIGIT_RE = re.compile(r"[0-9]")


class ArtifactVerificationError(ValueError):
    def __init__(self, issues: tuple[str, ...]) -> None:
        super().__init__("; ".join(issues))
        self.issues = issues


@dataclass(frozen=True)
class Finding:
    id: str
    text: str
    evidence_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "evidence_ids": list(self.evidence_ids),
        }


@dataclass(frozen=True)
class Decomposition:
    id: str
    kind: str
    title: str
    data: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "data": _plain(self.data),
        }


@dataclass(frozen=True)
class Hypothesis:
    rank: int
    statement: str
    evidence_grade: str
    confidence: str
    rationale: str
    evidence_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "statement": self.statement,
            "evidence_grade": self.evidence_grade,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "evidence_ids": list(self.evidence_ids),
        }


@dataclass(frozen=True)
class ActionProposal:
    action_id: str
    action_type: str
    action_class: str
    autonomy_level: str
    title: str
    destination: str
    owner_role: str
    effort: str
    expected_effect: str
    rationale: str
    evidence_ids: tuple[str, ...] = ()
    recipients: tuple[str, ...] = ()
    payload: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.payload is None:
            object.__setattr__(self, "payload", {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "action_class": self.action_class,
            "autonomy_level": self.autonomy_level,
            "title": self.title,
            "destination": self.destination,
            "owner_role": self.owner_role,
            "effort": self.effort,
            "expected_effect": self.expected_effect,
            "rationale": self.rationale,
            "evidence_ids": list(self.evidence_ids),
            "recipients": list(self.recipients),
            "payload": _plain(self.payload),
        }


@dataclass(frozen=True)
class InvestigationArtifact:
    artifact_id: str
    version: str
    topic: str
    title: str
    status: str
    trigger_source: str
    created_at: str
    as_of: str
    scope: Mapping[str, Any]
    assumptions: tuple[str, ...]
    metric_definitions: tuple[Mapping[str, Any], ...]
    data_quality: tuple[Mapping[str, Any], ...]
    decompositions: tuple[Decomposition, ...]
    hypotheses: tuple[Hypothesis, ...]
    findings: tuple[Finding, ...]
    caveats: tuple[str, ...]
    evidence_ledger: tuple[EvidenceItem, ...]
    actions: tuple[ActionProposal, ...]
    follow_up: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "version": self.version,
            "topic": self.topic,
            "title": self.title,
            "status": self.status,
            "trigger_source": self.trigger_source,
            "created_at": self.created_at,
            "as_of": self.as_of,
            "scope": _plain(self.scope),
            "assumptions": list(self.assumptions),
            "metric_definitions": _plain(self.metric_definitions),
            "data_quality": _plain(self.data_quality),
            "decompositions": [d.to_dict() for d in self.decompositions],
            "hypotheses": [h.to_dict() for h in self.hypotheses],
            "findings": [f.to_dict() for f in self.findings],
            "caveats": list(self.caveats),
            "evidence_ledger": [item.to_dict() for item in self.evidence_ledger],
            "actions": [a.to_dict() for a in self.actions],
            "follow_up": _plain(self.follow_up),
        }


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def verify_artifact(artifact: InvestigationArtifact) -> tuple[str, ...]:
    issues: list[str] = []
    items: dict[str, EvidenceItem] = {}
    for idx, item in enumerate(artifact.evidence_ledger, start=1):
        if item.evidence_id in items:
            issues.append(f"duplicate evidence id {item.evidence_id}")
            continue
        if item.evidence_id != f"ev_{idx:06d}":
            issues.append(f"evidence id {item.evidence_id} is not sequential")
        items[item.evidence_id] = item
        if not item.query_plan_hash or not item.row_range_or_aggregate_hash:
            issues.append(f"{item.evidence_id} missing query/aggregate hash")
        if item.value is None:
            issues.append(f"{item.evidence_id} has no value")
        elif isinstance(item.value, float) and not math.isfinite(item.value):
            issues.append(f"{item.evidence_id} has non-finite value")
    metric_defs = {
        (str(m.get("metric_id")), str(m.get("version")))
        for m in artifact.metric_definitions
        if isinstance(m, Mapping)
    }
    for item in items.values():
        if (item.metric_id, item.metric_version) not in metric_defs:
            issues.append(
                f"{item.evidence_id} metric definition "
                f"{item.metric_id}@{item.metric_version} not declared"
            )

    def check_ref(evidence_id: Optional[str], where: str) -> Optional[EvidenceItem]:
        if not evidence_id or evidence_id not in items:
            issues.append(f"{where} references unknown evidence {evidence_id!r}")
            return None
        return items[evidence_id]

    def check_value(
        evidence_id: Optional[str], value: Any, where: str
    ) -> None:
        item = check_ref(evidence_id, where)
        if item is None:
            return
        if isinstance(value, (int, float)) and isinstance(
            item.value, (int, float)
        ):
            if not math.isclose(float(value), float(item.value), rel_tol=0.0, abs_tol=1e-9):
                issues.append(
                    f"{where} claims {value} but {evidence_id} records {item.value}"
                )
        elif value != item.value:
            issues.append(
                f"{where} claims {value!r} but {evidence_id} records {item.value!r}"
            )

    for decomp in artifact.decompositions:
        if decomp.kind not in DECOMPOSITION_KINDS:
            issues.append(f"unknown decomposition kind {decomp.kind!r}")
            continue
        data = decomp.data
        if decomp.kind == "kpi_tiles":
            tiles = data.get("tiles", [])
            if not isinstance(tiles, (list, tuple)):
                issues.append(f"{decomp.id} tiles must be a list")
                continue
            for idx, tile in enumerate(tiles):
                where = f"{decomp.id}.tile[{idx}]"
                if not isinstance(tile, Mapping):
                    issues.append(f"{where} must be a mapping")
                    continue
                if not tile.get("label"):
                    issues.append(f"{where} missing label")
                if isinstance(tile.get("value"), (int, float)):
                    check_value(tile.get("evidence_id"), tile["value"], where)
                elif not tile.get("evidence_id"):
                    issues.append(f"{where} missing evidence_id")
        elif decomp.kind == "driver_bars":
            bars = data.get("bars", [])
            if not isinstance(bars, (list, tuple)):
                issues.append(f"{decomp.id} bars must be a list")
                continue
            for idx, bar in enumerate(bars):
                where = f"{decomp.id}.bar[{idx}]"
                if not isinstance(bar, Mapping):
                    issues.append(f"{where} must be a mapping")
                    continue
                if bar.get("suppressed"):
                    if bar.get("value") is not None or bar.get("evidence_id") is not None:
                        issues.append(
                            f"{where} suppressed cell must not expose value or evidence"
                        )
                    continue
                if bar.get("value") is None:
                    issues.append(f"{where} missing value")
                else:
                    check_value(bar.get("evidence_id"), bar["value"], where)
        elif decomp.kind == "trend_vs_control":
            points = data.get("points", [])
            if not isinstance(points, (list, tuple)):
                issues.append(f"{decomp.id} points must be a list")
                continue
            for idx, point in enumerate(points):
                where = f"{decomp.id}.point[{idx}]"
                if not isinstance(point, Mapping):
                    issues.append(f"{where} must be a mapping")
                    continue
                if point.get("suppressed"):
                    if (
                        point.get("value") is not None
                        or point.get("control_value") is not None
                    ):
                        issues.append(f"{where} suppressed point exposes values")
                    continue
                if point.get("value") is not None:
                    check_value(point.get("evidence_id"), point["value"], where)
                if point.get("control_value") is not None:
                    check_value(
                        point.get("control_evidence_id"),
                        point["control_value"],
                        f"{where}.control",
                    )

    for idx, finding in enumerate(artifact.findings):
        where = f"finding[{idx}]"
        if _DIGIT_RE.search(finding.text) and not finding.evidence_ids:
            issues.append(f"{where} has numeric text without evidence")
        for eid in finding.evidence_ids:
            check_ref(eid, where)

    for idx, hypothesis in enumerate(artifact.hypotheses):
        where = f"hypothesis[{idx}]"
        if hypothesis.rank != idx + 1:
            issues.append(f"{where} rank is not sequential")
        if hypothesis.evidence_grade not in VALID_EVIDENCE_GRADES:
            issues.append(f"{where} has invalid evidence grade")
        if _DIGIT_RE.search(hypothesis.statement) and not hypothesis.evidence_ids:
            issues.append(f"{where} has numeric text without evidence")
        for eid in hypothesis.evidence_ids:
            check_ref(eid, where)

    for idx, action in enumerate(artifact.actions):
        where = f"action[{idx}]"
        if action.action_class not in VALID_ACTION_CLASSES:
            issues.append(f"{where} has invalid action class")
        if action.autonomy_level not in VALID_AUTONOMY_LEVELS:
            issues.append(f"{where} has invalid autonomy level")
        if _DIGIT_RE.search(action.expected_effect) and not action.evidence_ids:
            issues.append(f"{where} has numeric expected effect without evidence")
        for eid in action.evidence_ids:
            check_ref(eid, where)
        if action.autonomy_level == "L4" and action.action_class in (
            "EXTERNAL_SEND",
            "RECORD_WRITE",
            "HIGH_STAKES",
            "ADMIN",
        ):
            issues.append(f"{where} uses L4 for a non-internal action")
        if action.action_class == "HIGH_STAKES" and action.autonomy_level != "L5":
            issues.append(f"{where} high-stakes action must be L5")
    return tuple(issues)


def assert_artifact_valid(artifact: InvestigationArtifact) -> None:
    issues = verify_artifact(artifact)
    if issues:
        raise ArtifactVerificationError(issues)
