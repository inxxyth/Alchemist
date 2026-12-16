"""Semantic-layer safeguards: small-cell suppression and field masks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

SMALL_CELL_THRESHOLD = 5


@dataclass(frozen=True)
class Cell:
    value: Optional[Any]
    suppressed: bool
    reason: Optional[str]
    unit: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value if not self.suppressed else None,
            "suppressed": self.suppressed,
            "reason": self.reason,
            "unit": self.unit,
        }


def is_small_cell(n: int, *, threshold: int = SMALL_CELL_THRESHOLD) -> bool:
    if n < 0:
        raise ValueError("cell count must be non-negative")
    return n < threshold


def suppress_cell(
    value: Any,
    n: int,
    *,
    threshold: int = SMALL_CELL_THRESHOLD,
    unit: Optional[str] = None,
) -> Cell:
    """Return a cell only when its supporting cell size meets the threshold."""
    if n < 0:
        raise ValueError("cell count must be non-negative")
    if n < threshold:
        reason = "no_data" if n == 0 else "small_cell_suppression"
        return Cell(value=None, suppressed=True, reason=reason, unit=unit)
    return Cell(value=value, suppressed=False, reason=None, unit=unit)


def mask_fields(
    record: Mapping[str, Any],
    *,
    data_class: str,
    allowed_fields: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Return an allow-listed projection; never widen a restricted record."""
    if data_class in ("D3", "D4") and allowed_fields is None:
        return {}
    allowed = set(allowed_fields or record.keys())
    return {k: v for k, v in record.items() if k in allowed}
