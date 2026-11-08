"""Pure admissibility and guardrail checks for the AgentRun loop.

Nothing in this module talks to PostgreSQL. Callers pass plain dicts and
receive a verdict; persistence lives in :mod:`agent.trace`.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

import pii_guard

REDACTED = "[REDACTED]"


class AgentGuardrailError(RuntimeError):
    """A structural violation the caller must not recover from silently."""


# Closed refusal vocabulary persisted on agent_runs.refusal_code.
REFUSAL_NO_EVIDENCE = "NO_EVIDENCE"
REFUSAL_TOOL_UNKNOWN = "TOOL_UNKNOWN"
REFUSAL_TOOL_NOT_PERMITTED = "TOOL_NOT_PERMITTED"
REFUSAL_ARGS_INVALID = "ARGS_INVALID"
REFUSAL_LOOP_DETECTED = "LOOP_DETECTED"
REFUSAL_TOOL_FAILURE_BUDGET = "TOOL_FAILURE_BUDGET"
REFUSAL_CROSS_SCHOOL_DENIED = "CROSS_SCHOOL_DENIED"
REFUSAL_EVIDENCE_CONTRADICTED = "EVIDENCE_CONTRADICTED"
REFUSAL_CODES = frozenset({
    REFUSAL_NO_EVIDENCE,
    REFUSAL_TOOL_UNKNOWN,
    REFUSAL_TOOL_NOT_PERMITTED,
    REFUSAL_ARGS_INVALID,
    REFUSAL_LOOP_DETECTED,
    REFUSAL_TOOL_FAILURE_BUDGET,
    REFUSAL_CROSS_SCHOOL_DENIED,
    REFUSAL_EVIDENCE_CONTRADICTED,
})

# Identifier fields that make an evidence item citable.
EVIDENCE_ID_KEYS = (
    "id",
    "student_id",
    "clause_id",
    "clause_number",
    "node_id",
    "submission_id",
    "staff_id",
    "family_id",
    "portal_target",
    "service",
)

_MULTI_DIGIT_RE = re.compile(r"\b\d{2,}(?:\.\d+)?\b")
_DECIMAL_RE = re.compile(r"\b\d+\.\d+\b")


def canonical_args_digest(args: dict[str, Any]) -> str:
    """Stable short digest for loop detection and replay."""
    payload = json.dumps(args or {}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _redact_text(text: str) -> str:
    return pii_guard.redact_free_text(text)[0]


def _scrub_value(value: Any, redact_keys: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        return {
            key: REDACTED if key in redact_keys else _scrub_value(item, redact_keys)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item, redact_keys) for item in value]
    return value


def scrub_args(args: dict[str, Any],
               redact_keys: tuple[str, ...] = ()) -> dict[str, Any]:
    """Return a copy of ``args`` with free text redacted and secrets masked."""
    scrubbed = _scrub_value(args or {}, redact_keys)
    return scrubbed if isinstance(scrubbed, dict) else {}


def cap_observation(obs: dict[str, Any], max_bytes: int = 4096) -> dict[str, Any]:
    """Scrub free text and keep the serialized observation bounded."""
    scrubbed = _scrub_value(obs or {}, ())
    if not isinstance(scrubbed, dict):
        scrubbed = {"value": scrubbed}
    payload = json.dumps(scrubbed, sort_keys=True, default=str)
    if len(payload.encode("utf-8")) <= max_bytes:
        return scrubbed
    marker = json.dumps({"truncated": True, "preview": ""}, sort_keys=True)
    keep = max(0, max_bytes - len(marker.encode("utf-8")))
    return {"truncated": True, "preview": payload[:keep]}


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    # Unknown JSON-schema type: do not pretend to validate it.
    return False


def validate_args_schema(args: Any,
                         schema: dict[str, Any]) -> tuple[bool, str]:
    """Check required keys, declared types and enum membership."""
    if not isinstance(args, dict):
        return False, "Arguments must be a JSON object"

    schema = schema or {}
    required = schema.get("required") or []
    for key in required:
        if key not in args:
            return False, f"Missing required argument '{key}'"

    properties = schema.get("properties") or {}
    for key, spec in properties.items():
        if key not in args:
            continue
        value = args[key]
        expected = (spec or {}).get("type")
        if expected is not None:
            allowed = expected if isinstance(expected, list) else [expected]
            if not any(_matches_type(value, item) for item in allowed):
                rendered = "|".join(str(item) for item in allowed)
                return False, (
                    f"Argument '{key}' must be of type {rendered}, "
                    f"got {type(value).__name__}"
                )
        enum = (spec or {}).get("enum")
        if enum is not None and value not in enum:
            return False, f"Argument '{key}' must be one of {enum!r}"
    return True, ""


def validate_step_proposal(
    tool_name: str,
    args: Any,
    tools_registry: dict[str, Any],
    permissions: frozenset[str],
    seen_calls: set[tuple[str, str]],
) -> tuple[bool, Optional[str], Optional[str]]:
    """Admit or refuse one proposed tool call, in the mandated order."""
    if tool_name not in tools_registry:
        return False, REFUSAL_TOOL_UNKNOWN, f"Unknown tool '{tool_name}'"

    spec = tools_registry[tool_name]
    if spec.effect == "write":
        raise AgentGuardrailError(
            f"Tool '{tool_name}' has effect='write' which violates the "
            "read/propose-only invariant"
        )
    if spec.permission not in permissions:
        return (
            False,
            REFUSAL_TOOL_NOT_PERMITTED,
            f"Role lacks permission '{spec.permission}' for tool '{tool_name}'",
        )

    valid, reason = validate_args_schema(args, spec.params)
    if not valid:
        return False, REFUSAL_ARGS_INVALID, reason

    digest = canonical_args_digest(args)
    if (tool_name, digest) in seen_calls:
        return (
            False,
            REFUSAL_LOOP_DETECTED,
            f"Repeated call to '{tool_name}' with identical args_digest '{digest}'",
        )
    return True, None, None


def _has_citable_evidence(steps: list[dict[str, Any]]) -> bool:
    for step in steps:
        if step.get("status") != "EXECUTED":
            continue
        for item in step.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            if not item.get("kind"):
                continue
            if any(item.get(key) for key in EVIDENCE_ID_KEYS):
                return True
    return False


def _number_tokens(text: str) -> list[str]:
    found = _MULTI_DIGIT_RE.findall(text or "")
    found.extend(_DECIMAL_RE.findall(text or ""))
    return list(dict.fromkeys(found))


def _numeric(value: str) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def verify_evidence_and_numbers(
    answer: str, steps: list[dict[str, Any]],
) -> tuple[bool, str]:
    """Require citable evidence and that every answer number is traceable."""
    if not _has_citable_evidence(steps):
        return False, "No executed step produced citable evidence"

    combined = json.dumps(
        [
            {"observation": step.get("observation"), "evidence": step.get("evidence")}
            for step in steps
        ],
        sort_keys=True,
        default=str,
    )
    supported_values = {
        value
        for token in _number_tokens(combined)
        if (value := _numeric(token)) is not None
    }
    evidence_count = sum(len(step.get("evidence") or []) for step in steps)
    counts = {float(len(steps)), float(evidence_count)}

    for token in _number_tokens(answer):
        if token in combined:
            continue
        value = _numeric(token)
        if value is not None and (value in supported_values or value in counts):
            continue
        return False, f"Number '{token}' in answer has no supporting evidence"

    return True, "verified"
