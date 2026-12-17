"""Connector SDK mapping DSL, PII classes and data-quality checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from connectors.sdk.manifest import VALID_DATA_CLASSES

ALLOWED_TRANSFORMS = ("none", "strip", "lower", "upper", "int", "bool", "date_iso", "mask_last4")
_IDENTIFIER_RE = __import__("re").compile(r"^[a-z][a-z0-9_]*$")


class MappingError(ValueError):
    """Invalid mapping specification or row shape."""

    def __init__(self, message: str, *, code: str = "MAPPING_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _transform_none(value: Any) -> Any:
    return value


def _transform_int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("boolean is not an int")
    return int(value)


def _transform_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y"):
        return True
    if text in ("0", "false", "no", "n", ""):
        return False
    raise ValueError("unrecognised boolean")


_TRANSFORMS: dict[str, Callable[[Any], Any]] = {
    "none": _transform_none,
    "strip": lambda v: v.strip() if isinstance(v, str) else v,
    "lower": lambda v: v.lower() if isinstance(v, str) else v,
    "upper": lambda v: v.upper() if isinstance(v, str) else v,
    "int": _transform_int,
    "bool": _transform_bool,
    "date_iso": lambda v: str(v)[:10],
    "mask_last4": lambda v: "***" + str(v)[-4:] if len(str(v)) > 4 else "***",
}


@dataclass(frozen=True)
class FieldMapping:
    source: str
    target: str
    transform: str = "none"
    data_class: str = "D1"
    required: bool = False

    def __post_init__(self) -> None:
        if not _IDENTIFIER_RE.match(self.source) or not _IDENTIFIER_RE.match(self.target):
            raise MappingError("mapping fields must be snake_case identifiers", code="INVALID_INPUT")
        if self.transform not in ALLOWED_TRANSFORMS:
            raise MappingError(f"unsupported transform: {self.transform}", code="INVALID_INPUT")
        if self.data_class not in VALID_DATA_CLASSES:
            raise MappingError(f"invalid data class: {self.data_class}", code="INVALID_INPUT")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "transform": self.transform,
            "data_class": self.data_class,
            "required": self.required,
        }


@dataclass(frozen=True)
class MappingSpec:
    connector_id: str
    entity: str
    fields: tuple[FieldMapping, ...]
    dq_checks: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.connector_id.strip() or not _IDENTIFIER_RE.match(self.entity):
            raise MappingError("connector_id and entity are required", code="INVALID_INPUT")
        if not self.fields:
            raise MappingError("at least one field mapping is required", code="INVALID_INPUT")
        sources = {f.source for f in self.fields}
        targets = {f.target for f in self.fields}
        if len(sources) != len(self.fields) or len(targets) != len(self.fields):
            raise MappingError("duplicate source or target fields", code="INVALID_INPUT")
        for check in self.dq_checks:
            kind, _, target = check.partition(":")
            if kind not in ("required", "unique", "non_negative") or target not in targets:
                raise MappingError(f"invalid data-quality check: {check}", code="INVALID_INPUT")

    def apply_row(self, row: Mapping[str, Any], *, mask_pii: bool = False) -> dict[str, Any]:
        output: dict[str, Any] = {}
        for field in self.fields:
            if field.source not in row or row[field.source] is None:
                if field.required:
                    raise MappingError(
                        f"required source field missing: {field.source}",
                        code="MISSING_REQUIRED_FIELD",
                    )
                output[field.target] = None
                continue
            try:
                value = _TRANSFORMS[field.transform](row[field.source])
            except (TypeError, ValueError) as exc:
                raise MappingError(
                    f"transform failed for {field.target}", code="TRANSFORM_FAILED"
                ) from exc
            if mask_pii and field.data_class in ("D3", "D4"):
                value = "***" if value is not None else None
            output[field.target] = value
        return output

    def dq_report(self, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        findings: list[dict[str, Any]] = []
        mapped: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            try:
                mapped.append(self.apply_row(row))
            except MappingError as exc:
                findings.append({"row_index": index, "check": "mapping", "code": exc.code})
                continue
        for check in self.dq_checks:
            kind, _, target = check.partition(":")
            if kind == "required":
                for index, row in enumerate(mapped):
                    if row.get(target) in (None, ""):
                        findings.append(
                            {"row_index": index, "check": check, "code": "REQUIRED_MISSING"}
                        )
            elif kind == "unique":
                seen: set[Any] = set()
                for index, row in enumerate(mapped):
                    value = row.get(target)
                    if value is None:
                        continue
                    if value in seen:
                        findings.append(
                            {"row_index": index, "check": check, "code": "DUPLICATE"}
                        )
                    seen.add(value)
            elif kind == "non_negative":
                for index, row in enumerate(mapped):
                    value = row.get(target)
                    if isinstance(value, (int, float)) and value < 0:
                        findings.append(
                            {"row_index": index, "check": check, "code": "NEGATIVE"}
                        )
        return {
            "ok": not findings,
            "row_count": len(rows),
            "mapped_count": len(mapped),
            "findings": findings,
        }

    def canonical_view(self) -> dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "entity": self.entity,
            "read_only": True,
            "columns": [
                {
                    "name": f.target,
                    "data_class": f.data_class,
                    "required": f.required,
                }
                for f in self.fields
            ],
            "dq_checks": list(self.dq_checks),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "entity": self.entity,
            "fields": [f.to_dict() for f in self.fields],
            "dq_checks": list(self.dq_checks),
        }
