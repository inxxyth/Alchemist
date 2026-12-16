"""Deterministic PII scrubbing and D4 masking for external boundaries."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+971|00971|0)5\d(?:[\s-]?\d){7}(?!\d)"
)
EMIRATES_ID_RE = re.compile(r"(?<!\d)784[-\s]?\d{4}[-\s]?\d{7}[-\s]?\d(?!\d)")
LONG_ID_RE = re.compile(r"(?<![A-Za-z0-9])\d{10,19}(?![A-Za-z0-9])")

_REPLACEMENTS = (
    ("emirates_id", EMIRATES_ID_RE, "[EMIRATES_ID_REDACTED]"),
    ("email", EMAIL_RE, "[EMAIL_REDACTED]"),
    ("phone", PHONE_RE, "[PHONE_REDACTED]"),
    ("long_id", LONG_ID_RE, "[ID_REDACTED]"),
)

# Keys whose values are special-category / highly restricted (D4).
D4_KEY_MARKERS = (
    "clinic_note",
    "medication",
    "counseling",
    "counselling",
    "safeguarding",
    "diagnosis",
    "health_record",
    "passport",
    "emirates_id",
    "biometric",
    "sen_diagnosis",
)

D4_MASK = "[D4_MASKED]"


@dataclass(frozen=True)
class Redaction:
    kind: str
    count: int


@dataclass(frozen=True)
class ScrubResult:
    text: str
    redactions: tuple[Redaction, ...]

    @property
    def redaction_count(self) -> int:
        return sum(r.count for r in self.redactions)


def scrub_text(
    text: str,
    *,
    extra_terms: Iterable[str] = (),
    allow_empty: bool = True,
) -> ScrubResult:
    """Replace deterministic PII patterns and optional caller-supplied terms."""
    if not isinstance(text, str):
        raise TypeError("scrub_text expects a string")
    if not allow_empty and not text:
        raise ValueError("text must not be empty")
    out = text
    counts: dict[str, int] = {}
    for kind, pattern, token in _REPLACEMENTS:
        out, n = pattern.subn(token, out)
        if n:
            counts[kind] = counts.get(kind, 0) + n
    for idx, term in enumerate(sorted(set(t for t in extra_terms if t))):
        n = out.count(term)
        if n:
            out = out.replace(term, "[REDACTED]")
            counts[f"term_{idx}"] = counts.get(f"term_{idx}", 0) + n
    redactions = tuple(
        Redaction(kind=k, count=counts[k]) for k in sorted(counts)
    )
    return ScrubResult(text=out, redactions=redactions)


def contains_pii(text: str) -> bool:
    return scrub_text(text).redaction_count > 0


def _is_d4_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in D4_KEY_MARKERS)


def mask_d4(record: Mapping[str, Any]) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Mask D4 fields before any external model call or outbound message."""
    masked_fields: list[str] = []
    out: dict[str, Any] = {}
    for key in sorted(record):
        value = record[key]
        if _is_d4_key(str(key)):
            out[key] = D4_MASK
            masked_fields.append(str(key))
        elif isinstance(value, Mapping):
            nested, nested_fields = mask_d4(value)
            out[key] = nested
            masked_fields.extend(f"{key}.{f}" for f in nested_fields)
        elif isinstance(value, (list, tuple)):
            items = []
            for item in value:
                if isinstance(item, Mapping):
                    nested, nested_fields = mask_d4(item)
                    items.append(nested)
                    masked_fields.extend(f"{key}.{f}" for f in nested_fields)
                else:
                    items.append(item)
            out[key] = items
        else:
            out[key] = value
    return out, tuple(sorted(masked_fields))


def scrub_record(record: Mapping[str, Any]) -> tuple[dict[str, Any], tuple[Redaction, ...]]:
    scrubbed, _ = mask_d4(record)
    counts: dict[str, int] = {}

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            result = scrub_text(value)
            for red in result.redactions:
                counts[red.kind] = counts.get(red.kind, 0) + red.count
            return result.text
        if isinstance(value, Mapping):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, tuple):
            return tuple(walk(v) for v in value)
        return value

    walked = walk(scrubbed)
    redactions = tuple(
        Redaction(kind=k, count=counts[k]) for k in sorted(counts)
    )
    return walked, redactions


def prepare_external_payload(
    payload: str | Mapping[str, Any],
) -> tuple[str | dict[str, Any], tuple[Redaction, ...], tuple[str, ...]]:
    """Return a safe external payload plus redaction/mask telemetry."""
    if isinstance(payload, str):
        result = scrub_text(payload)
        return result.text, result.redactions, ()
    if isinstance(payload, Mapping):
        masked, masked_fields = mask_d4(payload)
        scrubbed, redactions = scrub_record(masked)
        return scrubbed, redactions, masked_fields
    raise TypeError("payload must be a string or mapping")
