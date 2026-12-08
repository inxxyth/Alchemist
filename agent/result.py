"""Structured result contract for the agentic planner.

The model may synthesise and recommend, but the final result keeps facts,
interpretations, recommendations, assumptions and gaps separate.  This module
only normalises shape; evidence and numeric grounding are still verified by
``agent.policy``/``agent.trace`` before a run can succeed.
"""

from __future__ import annotations

from typing import Any

import pii_guard


class ResultError(ValueError):
    """The model's final result does not satisfy the response contract."""


def _text(value: Any, limit: int = 4000) -> str:
    if value is None:
        return ""
    safe, _ = pii_guard.redact_free_text(str(value))
    return safe.strip()[:limit]


def _text_list(value: Any, limit: int = 20) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = _text(item, 800)
        if text:
            items.append(text)
        if len(items) >= limit:
            break
    return items


def _findings(value: Any) -> list[dict[str, Any]]:
    """Findings carry their supporting evidence identifiers."""
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for item in value[:30]:
        if isinstance(item, str):
            text = _text(item, 1000)
            evidence_ids: list[str] = []
        elif isinstance(item, dict):
            text = _text(item.get("text") or item.get("finding"), 1000)
            raw_ids = item.get("evidence_ids") or []
            evidence_ids = [
                _text(evidence_id, 200)
                for evidence_id in raw_ids
                if isinstance(evidence_id, (str, int))
            ] if isinstance(raw_ids, list) else []
            evidence_ids = [identifier for identifier in evidence_ids if identifier]
        else:
            continue
        if text:
            result.append({"text": text, "evidence_ids": evidence_ids})
    return result


def _id_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [
        _text(item, 128)
        for item in value[:50]
        if isinstance(item, (str, int)) and _text(item, 128)
    ]


def normalize_final_result(raw: Any) -> dict[str, Any]:
    """Return a bounded, PII-scrubbed final result.

    ``answer`` is required because the chat surface always needs a readable
    response.  Structured fields are additive metadata, never a substitute for
    the answer the runtime verifies.
    """
    if not isinstance(raw, dict):
        raise ResultError("final result must be a JSON object")

    answer = _text(raw.get("answer"), 8000)
    if not answer:
        raise ResultError("final result is missing a non-empty answer")

    completion = str(raw.get("completion") or "complete").strip().lower()
    if completion not in {"complete", "partial"}:
        completion = "complete"

    return {
        "completion": completion,
        "answer": answer,
        "findings": _findings(raw.get("findings")),
        "interpretations": _text_list(raw.get("interpretations")),
        "recommendations": _text_list(raw.get("recommendations")),
        "assumptions": _text_list(raw.get("assumptions")),
        "gaps": _text_list(raw.get("gaps")),
        "artifact_ids": _id_list(raw.get("artifact_ids")),
        "proposal_ids": _id_list(raw.get("proposal_ids")),
        "follow_ups": _text_list(raw.get("follow_ups"), limit=8),
    }


__all__ = ["ResultError", "normalize_final_result"]
