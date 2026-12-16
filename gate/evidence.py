"""Evidence ledger record and append-only ledger."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional, Sequence


class EvidenceError(ValueError):
    """Malformed evidence item or ledger."""


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvidenceItem:
    evidence_id: str
    metric_id: str
    metric_version: str
    query_id: str
    query_plan_hash: str
    source_system: str
    source_scope: Mapping[str, Any]
    as_of: str
    row_range_or_aggregate_hash: str
    access_check: Mapping[str, Any]
    calculation: str
    value: Any
    unit: str
    caveats: tuple[str, ...] = ()
    citations: tuple[Mapping[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "metric_id": self.metric_id,
            "metric_version": self.metric_version,
            "query_id": self.query_id,
            "query_plan_hash": self.query_plan_hash,
            "source_system": self.source_system,
            "source_scope": dict(self.source_scope),
            "as_of": self.as_of,
            "row_range_or_aggregate_hash": self.row_range_or_aggregate_hash,
            "access_check": dict(self.access_check),
            "calculation": self.calculation,
            "value": self.value,
            "unit": self.unit,
            "caveats": list(self.caveats),
            "citations": [dict(c) for c in self.citations],
        }


class EvidenceLedger:
    """Append-only collection of deterministic evidence records."""

    def __init__(self) -> None:
        self._items: list[EvidenceItem] = []
        self._by_id: dict[str, EvidenceItem] = {}
        self._query_counter = 0

    def add(
        self,
        *,
        metric_id: str,
        metric_version: str,
        source_system: str,
        source_scope: Mapping[str, Any],
        as_of: str | datetime,
        access_check: Mapping[str, Any],
        calculation: str,
        value: Any,
        unit: str,
        query_plan: Mapping[str, Any],
        aggregate_descriptor: Any,
        caveats: Sequence[str] = (),
        citations: Sequence[Mapping[str, Any]] = (),
        query_id: Optional[str] = None,
    ) -> EvidenceItem:
        for name, val in (
            ("metric_id", metric_id),
            ("metric_version", metric_version),
            ("source_system", source_system),
            ("calculation", calculation),
            ("unit", unit),
        ):
            if not isinstance(val, str) or not val.strip():
                raise EvidenceError(f"evidence field {name} must be non-empty")
        if not isinstance(query_plan, Mapping) or not query_plan:
            raise EvidenceError("query_plan must be a non-empty mapping")
        if value is None:
            raise EvidenceError("evidence value must not be None")
        if isinstance(value, float) and not math.isfinite(value):
            raise EvidenceError("evidence numeric value must be finite")
        as_of_text = as_of.isoformat() if isinstance(as_of, datetime) else str(as_of)
        if not as_of_text.strip():
            raise EvidenceError("evidence as_of must be non-empty")
        self._query_counter += 1
        qid = query_id or f"qry_{self._query_counter:06d}"
        seq = len(self._items) + 1
        evidence_id = f"ev_{seq:06d}"
        item = EvidenceItem(
            evidence_id=evidence_id,
            metric_id=metric_id,
            metric_version=metric_version,
            query_id=qid,
            query_plan_hash=_sha256(_canonical(dict(query_plan))),
            source_system=source_system,
            source_scope=dict(source_scope),
            as_of=as_of_text,
            row_range_or_aggregate_hash=_sha256(_canonical(aggregate_descriptor)),
            access_check=dict(access_check),
            calculation=calculation,
            value=value,
            unit=unit,
            caveats=tuple(str(c) for c in caveats),
            citations=tuple(dict(c) for c in citations),
        )
        if evidence_id in self._by_id:
            raise EvidenceError("duplicate evidence id")
        self._items.append(item)
        self._by_id[evidence_id] = item
        return item

    def get(self, evidence_id: str) -> EvidenceItem:
        try:
            return self._by_id[evidence_id]
        except KeyError as exc:
            raise EvidenceError(f"unknown evidence id: {evidence_id}") from exc

    def items(self) -> tuple[EvidenceItem, ...]:
        return tuple(self._items)

    def verify(self) -> bool:
        seen: set[str] = set()
        for idx, item in enumerate(self._items, start=1):
            if item.evidence_id != f"ev_{idx:06d}" or item.evidence_id in seen:
                return False
            seen.add(item.evidence_id)
            if item.value is None:
                return False
            if isinstance(item.value, float) and not math.isfinite(item.value):
                return False
            if not item.query_plan_hash or not item.row_range_or_aggregate_hash:
                return False
        return True
