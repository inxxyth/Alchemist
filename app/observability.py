"""Phase 5 P5.7 structured observability, redaction, lineage and metrics.

All helpers are deterministic and offline: no network calls and no external
dependencies. PII scrubbing reuses ``alan_platform.pii``; trace steps, error
budget and dashboard contracts reuse ``alan_platform.observability``; SLA and
support metrics reuse ``alan_platform.resilience``.
"""
from __future__ import annotations

import contextvars
import json
import logging
import math
import re
import sys
import threading
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from psycopg.rows import tuple_row

from alan_platform.observability import (
    CONNECTOR_STATES,
    TRACE_STEPS,
    ConnectorHealth,
    ErrorBudget,
    ObservabilityError,
    ObservabilityService,
    WorkTrace,
)
from alan_platform.pii import D4_KEY_MARKERS, Redaction, scrub_text
from alan_platform.resilience import (
    DESIGN_TARGETS,
    CapacityTargets,
    SlaMonitor,
    SupportMetricsService,
)
from alan_platform.tenancy import ActorContext, TenantViolation
from app.db import tenant_cursor
from gate.audit import AuditLog


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise ObservabilityError("observability clock must be timezone-aware")
    return value


SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

_SECRET_KEY_MARKERS = (
    "secret",
    "password",
    "passwd",
    "pwd",
    "token",
    "api_key",
    "apikey",
    "api-key",
    "x-api-key",
    "authorization",
    "cookie",
    "credential",
    "dsn",
    "database_url",
    "private_key",
    "access_key",
    "signing_key",
    "root_secret",
    "assertion",
)

# Ordered secret patterns applied after PII scrubbing. Replacement strings are
# static; matched secrets are never included in logs or error messages.
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "dsn_password",
        re.compile(r"(?i)\b(postgres(?:ql)?(?:\+[a-z0-9]+)?://)([^/\s@]+)@"),
        r"\1[REDACTED_DSN]@",
    ),
    (
        "bearer_token",
        re.compile(
            r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+"
        ),
        r"\1[TOKEN_REDACTED]",
    ),
    (
        "bearer_token",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
        "[TOKEN_REDACTED]",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[TOKEN_REDACTED]",
    ),
    (
        "api_key",
        re.compile(r"\b(?:sk|pk|rk|ghp|gho|xox[baprs])[-_][A-Za-z0-9_-]{12,}\b"),
        "[SECRET_REDACTED]",
    ),
    (
        "secret_assignment",
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|x-api-key|"
            r"access[_-]?key|client[_-]?secret|session[_-]?token|refresh[_-]?token|"
            r"authorization|cookie|set-cookie|database_url|dsn)\s*[:=]\s*"
            r"(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        ),
        r"\1=[REDACTED]",
    ),
)


@dataclass(frozen=True)
class RedactionResult:
    text: str
    redactions: tuple[Redaction, ...]

    @property
    def redaction_count(self) -> int:
        return sum(item.count for item in self.redactions)

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(item.kind for item in self.redactions)


def redact_text(text: str, *, extra_terms: Iterable[str] = ()) -> RedactionResult:
    """Scrub PII (via alan_platform.pii) and secret/DSN/token patterns."""
    if not isinstance(text, str):
        raise TypeError("redact_text expects a string")
    counts: dict[str, int] = {}
    out = text
    # Secret/DSN patterns run before PII patterns so URL credentials are
    # removed as a whole instead of leaving a partially redacted DSN.
    for kind, pattern, replacement in _SECRET_PATTERNS:
        out, replaced = pattern.subn(replacement, out)
        if replaced:
            counts[kind] = counts.get(kind, 0) + replaced
    scrubbed = scrub_text(out, extra_terms=extra_terms)
    out = scrubbed.text
    for item in scrubbed.redactions:
        counts[item.kind] = counts.get(item.kind, 0) + item.count
    redactions = tuple(Redaction(kind=k, count=counts[k]) for k in sorted(counts))
    return RedactionResult(text=out, redactions=redactions)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SECRET_KEY_MARKERS)


def _is_d4_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in D4_KEY_MARKERS)


def _redact_field(
    key: str,
    value: Any,
    extra_terms: Iterable[str],
    counts: dict[str, int],
) -> Any:
    if _is_sensitive_key(key):
        counts["secret_field"] = counts.get("secret_field", 0) + 1
        return "[REDACTED]"
    if _is_d4_key(key):
        counts["d4_field"] = counts.get("d4_field", 0) + 1
        return "[D4_MASKED]"
    return _redact_value(value, extra_terms, counts)


def _redact_value(
    value: Any,
    extra_terms: Iterable[str],
    counts: dict[str, int],
) -> Any:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else "[NON_FINITE]"
    if isinstance(value, str):
        result = redact_text(value, extra_terms=extra_terms)
        for item in result.redactions:
            counts[item.kind] = counts.get(item.kind, 0) + item.count
        return result.text
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, BaseException):
        return safe_exception_info(value, extra_terms=extra_terms)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[BYTES_REDACTED]"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key in sorted(value, key=str):
            name = str(key)
            out[name] = _redact_field(name, value[key], extra_terms, counts)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [_redact_value(item, extra_terms, counts) for item in items]
    return _redact_value(str(value), extra_terms, counts)


def redact_value(value: Any, *, extra_terms: Iterable[str] = ()) -> Any:
    """Return a recursively redacted JSON-safe representation."""
    return _redact_value(value, extra_terms, {})


def redact_mapping(
    mapping: Mapping[str, Any], *, extra_terms: Iterable[str] = ()
) -> dict[str, Any]:
    result = redact_value(mapping, extra_terms=extra_terms)
    if not isinstance(result, dict):
        return {}
    return result


def safe_exception_info(
    exc: BaseException, *, extra_terms: Iterable[str] = ()
) -> dict[str, Any]:
    """Safe exception summary: no traceback, args, repr or raw secrets."""
    message = redact_text(str(exc), extra_terms=extra_terms).text
    if len(message) > 500:
        message = message[:497] + "..."
    info: dict[str, Any] = {
        "error_type": type(exc).__name__,
        "message": message,
    }
    code = getattr(exc, "code", None)
    if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_.-]{0,63}", code):
        info["code"] = code
    return info


_REQUEST_ID_VAR: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "alan_request_id", default=None
)
_TRACE_ID_VAR: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "alan_trace_id", default=None
)


@contextmanager
def log_context(
    *,
    request_id: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> Iterator[None]:
    """Bind request/trace IDs to the current async/task context for logs."""
    tokens: list[tuple[contextvars.ContextVar[Optional[str]], contextvars.Token[Optional[str]]]] = []
    if request_id is not None:
        tokens.append((_REQUEST_ID_VAR, _REQUEST_ID_VAR.set(request_id)))
    if trace_id is not None:
        tokens.append((_TRACE_ID_VAR, _TRACE_ID_VAR.set(trace_id)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def get_request_id() -> Optional[str]:
    return _REQUEST_ID_VAR.get()


def get_trace_id() -> Optional[str]:
    return _TRACE_ID_VAR.get()


_STANDARD_LOG_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class RedactionFilter(logging.Filter):
    """Logging filter that redacts messages, extras and exceptions in place."""

    def __init__(self, *, extra_terms: Iterable[str] = ()) -> None:
        super().__init__()
        self._extra_terms = tuple(extra_terms)

    def filter(self, record: logging.LogRecord) -> bool:
        counts: dict[str, int] = {}
        try:
            raw_message = record.getMessage()
        except Exception:
            raw_message = str(record.msg)
        record.msg = _redact_value(raw_message, self._extra_terms, counts)
        record.args = ()
        for key in list(record.__dict__):
            if key in _STANDARD_LOG_ATTRS or key.startswith("_"):
                continue
            record.__dict__[key] = _redact_field(
                key, record.__dict__[key], self._extra_terms, counts
            )
        if record.exc_info and len(record.exc_info) >= 2 and record.exc_info[1] is not None:
            record.safe_exception = safe_exception_info(
                record.exc_info[1], extra_terms=self._extra_terms
            )
            record.exc_info = None
            record.exc_text = None
        record.redaction_count = sum(counts.values())
        return True


class JsonLogFormatter(logging.Formatter):
    """Structured JSON log formatter with deterministic keys and redaction."""

    def __init__(
        self,
        *,
        service: str = "alan-enterprise",
        extra_terms: Iterable[str] = (),
    ) -> None:
        super().__init__()
        self._service = service
        self._extra_terms = tuple(extra_terms)

    def format(self, record: logging.LogRecord) -> str:
        counts: dict[str, int] = {}
        try:
            raw_message = record.getMessage()
        except Exception:
            raw_message = str(record.msg)
        message = _redact_value(raw_message, self._extra_terms, counts)
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "service": self._service,
            "message": message,
        }
        request_id = getattr(record, "request_id", None) or get_request_id()
        trace_id = getattr(record, "trace_id", None) or get_trace_id()
        if request_id is not None:
            payload["request_id"] = _redact_value(
                str(request_id), self._extra_terms, counts
            )
        if trace_id is not None:
            payload["trace_id"] = _redact_value(
                str(trace_id), self._extra_terms, counts
            )
        fields: dict[str, Any] = {}
        for key in sorted(record.__dict__):
            if key in _STANDARD_LOG_ATTRS or key.startswith("_"):
                continue
            if key in {"request_id", "trace_id", "safe_exception", "redaction_count"}:
                continue
            fields[key] = _redact_field(
                key, record.__dict__[key], self._extra_terms, counts
            )
        if fields:
            payload["fields"] = fields
        error_info = getattr(record, "safe_exception", None)
        if (
            error_info is None
            and record.exc_info
            and len(record.exc_info) >= 2
            and record.exc_info[1] is not None
        ):
            error_info = safe_exception_info(
                record.exc_info[1], extra_terms=self._extra_terms
            )
        if error_info is not None:
            payload["error"] = error_info
        if counts:
            payload["redactions"] = {k: counts[k] for k in sorted(counts)}
            payload["redaction_count"] = sum(counts.values())
        return json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )


def build_json_log_handler(
    *,
    stream: Any = None,
    service: str = "alan-enterprise",
    extra_terms: Iterable[str] = (),
    level: int = logging.INFO,
) -> logging.Handler:
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setLevel(level)
    handler.addFilter(RedactionFilter(extra_terms=extra_terms))
    handler.setFormatter(JsonLogFormatter(service=service, extra_terms=extra_terms))
    return handler


def configure_json_logging(
    logger: Optional[logging.Logger] = None,
    *,
    level: int = logging.INFO,
    service: str = "alan-enterprise",
    extra_terms: Iterable[str] = (),
    stream: Any = None,
) -> logging.Logger:
    target = logger if logger is not None else logging.getLogger("alan")
    target.setLevel(level)
    target.propagate = False
    for existing in list(target.handlers):
        target.removeHandler(existing)
    target.addHandler(
        build_json_log_handler(
            stream=stream, service=service, extra_terms=extra_terms, level=level
        )
    )
    return target


# ---------------------------------------------------------------------------
# Trace lineage: plan -> tool -> evidence -> approval -> outbox -> outcome
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LineageSpan:
    step: str
    name: str
    occurred_at: str
    duration_ms: float
    cost_usd: float
    status: str
    request_id: str
    trace_id: str
    refs: Mapping[str, Any] = field(default_factory=dict)
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "name": self.name,
            "occurred_at": self.occurred_at,
            "duration_ms": self.duration_ms,
            "cost_usd": self.cost_usd,
            "status": self.status,
            "request_id": self.request_id,
            "trace_id": self.trace_id,
            "refs": dict(self.refs),
            "attributes": dict(self.attributes),
        }


@dataclass(frozen=True)
class LineageTrace:
    trace_id: str
    request_id: str
    group_id: str
    school_id: str
    actor_id: str
    workflow_id: str
    intent: str
    created_at: str
    spans: tuple[LineageSpan, ...] = ()
    outcome: str = ""
    outcome_verified: bool = False

    @property
    def step_sequence(self) -> tuple[str, ...]:
        return tuple(span.step for span in self.spans)

    @property
    def total_duration_ms(self) -> float:
        return round(sum(span.duration_ms for span in self.spans), 4)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(span.cost_usd for span in self.spans), 6)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "request_id": self.request_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "actor_id": self.actor_id,
            "workflow_id": self.workflow_id,
            "intent": self.intent,
            "created_at": self.created_at,
            "spans": [span.to_dict() for span in self.spans],
            "step_sequence": list(self.step_sequence),
            "outcome": self.outcome,
            "outcome_verified": self.outcome_verified,
            "total_duration_ms": self.total_duration_ms,
            "total_cost_usd": self.total_cost_usd,
        }


class TraceLineageRecorder:
    """In-process deterministic lineage recorder propagating request/trace IDs."""

    def __init__(self, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._clock = clock
        self._traces: dict[str, LineageTrace] = {}
        self._counter = 0
        self._lock = threading.Lock()

    @staticmethod
    def _validate_id(value: str, name: str) -> str:
        if not isinstance(value, str) or not SAFE_ID_RE.fullmatch(value):
            raise ObservabilityError(f"{name} must be a safe bounded identifier")
        return value

    def start_trace(
        self,
        *,
        request_id: str,
        group_id: str,
        school_id: str,
        actor_id: str,
        workflow_id: str,
        intent: str,
        trace_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> LineageTrace:
        ts = _aware(now, self._clock)
        request_id = self._validate_id(request_id, "request_id")
        for name, value in (
            ("group_id", group_id),
            ("school_id", school_id),
            ("actor_id", actor_id),
            ("workflow_id", workflow_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ObservabilityError(f"{name} is required")
        if not isinstance(intent, str) or not intent.strip():
            raise ObservabilityError("intent is required")
        with self._lock:
            if trace_id is None:
                self._counter += 1
                trace_id = f"trc_{self._counter:06d}"
            else:
                trace_id = self._validate_id(trace_id, "trace_id")
            if trace_id in self._traces:
                raise ObservabilityError("trace_id already exists")
            safe_intent = redact_text(intent.strip()).text
            trace = LineageTrace(
                trace_id=trace_id,
                request_id=request_id,
                group_id=group_id,
                school_id=school_id,
                actor_id=actor_id,
                workflow_id=workflow_id.strip(),
                intent=safe_intent,
                created_at=ts.isoformat(),
            )
            self._traces[trace_id] = trace
            return trace

    def get_trace(
        self,
        trace_id: str,
        *,
        group_id: Optional[str] = None,
        school_id: Optional[str] = None,
    ) -> LineageTrace:
        trace = self._traces.get(trace_id)
        if trace is None:
            raise KeyError("unknown work trace")
        if (group_id is not None and trace.group_id != group_id) or (
            school_id is not None and trace.school_id != school_id
        ):
            raise TenantViolation("work trace belongs to another tenant")
        return trace

    def record_step(
        self,
        trace_id: str,
        *,
        step: str,
        name: str,
        request_id: Optional[str] = None,
        refs: Optional[Mapping[str, Any]] = None,
        attributes: Optional[Mapping[str, Any]] = None,
        duration_ms: float = 0.0,
        cost_usd: float = 0.0,
        status: str = "completed",
        now: Optional[datetime] = None,
    ) -> LineageTrace:
        ts = _aware(now, self._clock)
        trace = self._traces.get(trace_id)
        if trace is None:
            raise KeyError("unknown work trace")
        if step not in TRACE_STEPS:
            raise ObservabilityError(f"unknown trace step: {step!r}")
        if not isinstance(name, str) or not name.strip():
            raise ObservabilityError("span name is required")
        if request_id is not None:
            request_id = self._validate_id(request_id, "request_id")
            if request_id != trace.request_id:
                raise ObservabilityError("request_id does not match the trace")
        if not math.isfinite(float(duration_ms)) or float(duration_ms) < 0:
            raise ObservabilityError("duration_ms must be finite and >= 0")
        if not math.isfinite(float(cost_usd)) or float(cost_usd) < 0:
            raise ObservabilityError("cost_usd must be finite and >= 0")
        span = LineageSpan(
            step=step,
            name=redact_text(name.strip()).text,
            occurred_at=ts.isoformat(),
            duration_ms=round(float(duration_ms), 4),
            cost_usd=round(float(cost_usd), 6),
            status=redact_text(status.strip() or "completed").text,
            request_id=trace.request_id,
            trace_id=trace.trace_id,
            refs=redact_mapping(refs or {}),
            attributes=redact_mapping(attributes or {}),
        )
        with self._lock:
            current = self._traces.get(trace_id)
            if current is None:
                raise KeyError("unknown work trace")
            updated = LineageTrace(
                trace_id=current.trace_id,
                request_id=current.request_id,
                group_id=current.group_id,
                school_id=current.school_id,
                actor_id=current.actor_id,
                workflow_id=current.workflow_id,
                intent=current.intent,
                created_at=current.created_at,
                spans=current.spans + (span,),
                outcome=current.outcome,
                outcome_verified=current.outcome_verified,
            )
            self._traces[trace_id] = updated
            return updated

    def complete_trace(
        self,
        trace_id: str,
        *,
        outcome: str,
        verified: bool = False,
        now: Optional[datetime] = None,
    ) -> LineageTrace:
        _aware(now, self._clock)
        if not isinstance(outcome, str) or not outcome.strip():
            raise ObservabilityError("trace outcome is required")
        with self._lock:
            trace = self._traces.get(trace_id)
            if trace is None:
                raise KeyError("unknown work trace")
            updated = LineageTrace(
                trace_id=trace.trace_id,
                request_id=trace.request_id,
                group_id=trace.group_id,
                school_id=trace.school_id,
                actor_id=trace.actor_id,
                workflow_id=trace.workflow_id,
                intent=trace.intent,
                created_at=trace.created_at,
                spans=trace.spans,
                outcome=redact_text(outcome.strip()).text,
                outcome_verified=bool(verified),
            )
            self._traces[trace_id] = updated
            return updated

    def snapshot(
        self, *, group_id: Optional[str] = None, school_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        traces = [
            trace
            for trace in self._traces.values()
            if (group_id is None or trace.group_id == group_id)
            and (school_id is None or trace.school_id == school_id)
        ]
        traces.sort(key=lambda trace: trace.trace_id)
        return [trace.to_dict() for trace in traces]


# ---------------------------------------------------------------------------
# In-process deterministic metrics registry
# ---------------------------------------------------------------------------


def _canonical_labels(labels: Optional[Mapping[str, Any]]) -> tuple[tuple[str, str], ...]:
    if not labels:
        return ()
    normalized: dict[str, str] = {}
    for key, value in labels.items():
        name = str(key)
        safe_value = redact_text(str(value)).text
        normalized[name] = safe_value
    return tuple(sorted(normalized.items()))


def _labels_key(labels: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
    return labels


class MetricsRegistry:
    """Thread-safe in-process counters/gauges/latency histograms."""

    def __init__(self, *, max_samples: int = 2048) -> None:
        if max_samples < 1:
            raise ValueError("max_samples must be positive")
        self._max_samples = max_samples
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._histograms: dict[
            tuple[str, tuple[tuple[str, str], ...]], deque[float]
        ] = {}

    def _validate_name(self, name: str) -> str:
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", name):
            raise ObservabilityError("metric name must be lowercase and bounded")
        return name

    def incr(
        self,
        name: str,
        amount: float = 1.0,
        *,
        labels: Optional[Mapping[str, Any]] = None,
    ) -> float:
        metric = self._validate_name(name)
        value = float(amount)
        if not math.isfinite(value):
            raise ObservabilityError("counter increment must be finite")
        key = (metric, _canonical_labels(labels))
        with self._lock:
            updated = self._counters.get(key, 0.0) + value
            self._counters[key] = updated
        return updated

    def set_gauge(
        self,
        name: str,
        value: float,
        *,
        labels: Optional[Mapping[str, Any]] = None,
    ) -> float:
        metric = self._validate_name(name)
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ObservabilityError("gauge value must be finite")
        key = (metric, _canonical_labels(labels))
        with self._lock:
            self._gauges[key] = numeric
        return numeric

    def observe(
        self,
        name: str,
        value_ms: float,
        *,
        labels: Optional[Mapping[str, Any]] = None,
    ) -> float:
        metric = self._validate_name(name)
        numeric = float(value_ms)
        if not math.isfinite(numeric) or numeric < 0:
            raise ObservabilityError("latency sample must be finite and >= 0")
        key = (metric, _canonical_labels(labels))
        with self._lock:
            samples = self._histograms.get(key)
            if samples is None:
                samples = deque(maxlen=self._max_samples)
                self._histograms[key] = samples
            samples.append(numeric)
        return numeric

    def _visible(
        self,
        labels: tuple[tuple[str, str], ...],
        tenant: Optional[tuple[str, str]],
    ) -> bool:
        if tenant is None:
            return True
        mapping = dict(labels)
        group_id = mapping.get("group_id")
        school_id = mapping.get("school_id")
        if group_id is not None and group_id != tenant[0]:
            return False
        if school_id is not None and school_id != tenant[1]:
            return False
        return True

    def snapshot(
        self, *, tenant: Optional[tuple[str, str]] = None
    ) -> dict[str, Any]:
        """Return a deterministic, sorted snapshot (independent of insertion order)."""
        with self._lock:
            counters = sorted(self._counters.items())
            gauges = sorted(self._gauges.items())
            histograms = sorted(self._histograms.items())
        counter_rows = []
        for (name, labels), value in counters:
            if not self._visible(labels, tenant):
                continue
            counter_rows.append(
                {
                    "name": name,
                    "labels": dict(labels),
                    "value": round(value, 6) if not value.is_integer() else int(value),
                }
            )
        gauge_rows = []
        for (name, labels), value in gauges:
            if not self._visible(labels, tenant):
                continue
            gauge_rows.append(
                {
                    "name": name,
                    "labels": dict(labels),
                    "value": round(value, 6) if not value.is_integer() else int(value),
                }
            )
        histogram_rows = []
        for (name, labels), samples in histograms:
            if not self._visible(labels, tenant):
                continue
            ordered = sorted(float(sample) for sample in samples)
            count = len(ordered)
            histogram_rows.append(
                {
                    "name": name,
                    "labels": dict(labels),
                    "count": count,
                    "sum": round(sum(ordered), 6),
                    "min": round(ordered[0], 6),
                    "max": round(ordered[-1], 6),
                    "p50": round(ordered[min(count - 1, math.ceil(0.5 * count) - 1)], 6),
                    "p95": round(ordered[min(count - 1, math.ceil(0.95 * count) - 1)], 6),
                }
            )
        return {
            "counters": counter_rows,
            "gauges": gauge_rows,
            "histograms": histogram_rows,
        }


# ---------------------------------------------------------------------------
# Platform observability service wiring domain contracts + SLA/support metrics
# ---------------------------------------------------------------------------


class PlatformObservability:
    """Composition of domain observability, trace lineage, metrics and SLA tools."""

    def __init__(
        self,
        *,
        audit: Optional[AuditLog] = None,
        observability: Optional[ObservabilityService] = None,
        registry: Optional[MetricsRegistry] = None,
        traces: Optional[TraceLineageRecorder] = None,
        sla: Optional[SlaMonitor] = None,
        support: Optional[SupportMetricsService] = None,
        targets: Optional[CapacityTargets] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._clock = clock
        self.audit = audit if audit is not None else AuditLog(clock=clock)
        self.service = (
            observability
            if observability is not None
            else ObservabilityService(audit=self.audit, clock=clock)
        )
        self.registry = registry if registry is not None else MetricsRegistry()
        self.traces = traces if traces is not None else TraceLineageRecorder(clock=clock)
        self._targets = targets if targets is not None else DESIGN_TARGETS
        self.sla = sla if sla is not None else SlaMonitor(targets=self._targets, clock=clock)
        self.support = support if support is not None else SupportMetricsService()

    def __repr__(self) -> str:
        return "<PlatformObservability synthetic in-process>"

    def _now(self, now: Optional[datetime] = None) -> datetime:
        return _aware(now, self._clock)

    @staticmethod
    def _tenant_labels(actor: ActorContext) -> dict[str, str]:
        return {"group_id": actor.group_id, "school_id": actor.school_id}

    def record_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        actor: Optional[ActorContext] = None,
        kind: str = "simple",
        success: Optional[bool] = None,
    ) -> None:
        labels: dict[str, Any] = {
            "method": method.upper(),
            "path": path,
            "status": int(status_code),
        }
        if actor is not None:
            labels.update(self._tenant_labels(actor))
        ok = bool(success) if success is not None else int(status_code) < 500
        self.registry.incr("http.requests.total", 1, labels=labels)
        if not ok:
            self.registry.incr("http.errors.total", 1, labels=labels)
        self.registry.observe("http.request.latency_ms", duration_ms, labels=labels)
        if kind in ("simple", "deep"):
            self.sla.record_request(kind, seconds=float(duration_ms) / 1000.0, success=ok)

    def observe_step(
        self,
        trace_id: str,
        *,
        step: str,
        name: str,
        request_id: Optional[str] = None,
        refs: Optional[Mapping[str, Any]] = None,
        attributes: Optional[Mapping[str, Any]] = None,
        duration_ms: float = 0.0,
        cost_usd: float = 0.0,
        status: str = "completed",
        now: Optional[datetime] = None,
    ) -> LineageTrace:
        trace = self.traces.record_step(
            trace_id,
            step=step,
            name=name,
            request_id=request_id,
            refs=refs,
            attributes=attributes,
            duration_ms=duration_ms,
            cost_usd=cost_usd,
            status=status,
            now=now,
        )
        labels = {"step": step, "status": status}
        self.registry.observe(f"trace.step.latency_ms", duration_ms, labels=labels)
        self.registry.incr("trace.steps.total", 1, labels=labels)
        return trace

    def record_approval_latency(
        self,
        actor: ActorContext,
        approval_id: str,
        *,
        staged_at: datetime,
        decided_at: datetime,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        item = self.service.record_approval_latency(
            actor,
            approval_id,
            staged_at=staged_at,
            decided_at=decided_at,
            now=now,
        )
        self.registry.observe(
            "approval.latency_hours",
            item["latency_hours"],
            labels=self._tenant_labels(actor),
        )
        return item

    def record_connector_health(
        self,
        actor: ActorContext,
        connector_id: str,
        *,
        status: str,
        freshness_minutes: float,
        error_rate: float = 0.0,
        now: Optional[datetime] = None,
    ) -> ConnectorHealth:
        health = self.service.record_connector_health(
            actor,
            connector_id,
            status=status,
            freshness_minutes=freshness_minutes,
            error_rate=error_rate,
            now=now,
        )
        labels = {"connector_id": connector_id, **self._tenant_labels(actor)}
        self.registry.set_gauge(
            "connector.freshness_minutes", health.freshness_minutes, labels=labels
        )
        self.registry.set_gauge(
            "connector.error_rate", health.error_rate, labels=labels
        )
        self.registry.set_gauge(
            "connector.healthy",
            1 if health.status == "healthy" else 0,
            labels=labels,
        )
        return health

    def set_error_budget(
        self,
        actor: ActorContext,
        slo_name: str,
        *,
        allowed_failures: int,
        observed_failures: int,
        now: Optional[datetime] = None,
    ) -> ErrorBudget:
        budget = self.service.set_error_budget(
            actor,
            slo_name,
            allowed_failures=allowed_failures,
            observed_failures=observed_failures,
            now=now,
        )
        labels = {"slo_name": slo_name, **self._tenant_labels(actor)}
        self.registry.set_gauge(
            "error_budget.remaining_ratio", budget.remaining_ratio, labels=labels
        )
        self.registry.set_gauge(
            "error_budget.observed_failures",
            budget.observed_failures,
            labels=labels,
        )
        return budget

    def record_sentinel_precision(
        self,
        actor: ActorContext,
        sentinel_id: str,
        *,
        precision: float,
        recall: float,
        noise_budget: float = 0.2,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        payload = self.service.record_sentinel_precision(
            actor,
            sentinel_id,
            precision=precision,
            recall=recall,
            noise_budget=noise_budget,
            now=now,
        )
        labels = {"sentinel_id": sentinel_id, **self._tenant_labels(actor)}
        self.registry.set_gauge(
            "sentinel.precision", float(precision), labels=labels
        )
        self.registry.set_gauge("sentinel.recall", float(recall), labels=labels)
        return payload

    def record_change(
        self,
        actor: ActorContext,
        *,
        memory: int = 0,
        skill: int = 0,
        security: int = 0,
    ) -> None:
        labels = self._tenant_labels(actor)
        if memory:
            self.registry.incr("memory.changes.total", memory, labels=labels)
        if skill:
            self.registry.incr("skill.changes.total", skill, labels=labels)
        if security:
            self.registry.incr("security.events.total", security, labels=labels)

    def record_support_incident(
        self, *, severity: str, minutes: float, resolved: bool
    ) -> None:
        self.support.record_incident(
            severity=severity, minutes=minutes, resolved=resolved
        )
        summary = self.support.summary()
        self.registry.incr("support.incidents.total", 1)
        self.registry.set_gauge(
            "support.incidents.open", summary["incidents_open"] or 0
        )
        if resolved:
            self.registry.incr("support.incidents.resolved.total", 1)

    def record_support_ticket(
        self, *, response_minutes: float, resolved: bool
    ) -> None:
        self.support.record_ticket(response_minutes=response_minutes, resolved=resolved)
        summary = self.support.summary()
        self.registry.incr("support.tickets.total", 1)
        self.registry.set_gauge("support.tickets.open", summary["tickets_open"] or 0)
        if resolved:
            self.registry.incr("support.tickets.resolved.total", 1)

    def sla_summary(self) -> dict[str, Any]:
        return self.sla.summary()

    def support_summary(self) -> dict[str, Any]:
        return self.support.summary()

    def metrics_response(
        self,
        actor: ActorContext,
        *,
        db_metrics: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        snapshot = self.registry.snapshot(
            tenant=(actor.group_id, actor.school_id)
        )
        traces = self.traces.snapshot(
            group_id=actor.group_id, school_id=actor.school_id
        )
        response: dict[str, Any] = {
            "generated_at": ts.isoformat(),
            "tenant": {
                "group_id": actor.group_id,
                "school_id": actor.school_id,
            },
            "metrics": snapshot,
            "lineage_trace_count": len(traces),
            "sla": self.sla_summary(),
            "support_metrics": self.support_summary(),
        }
        if db_metrics is not None:
            response["db"] = dict(db_metrics)
        return response

    def dashboard(
        self,
        actor: ActorContext,
        *,
        db_metrics: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        dashboard = self.service.admin_dashboard(actor)
        ts = self._now(now)
        snapshot = self.registry.snapshot(
            tenant=(actor.group_id, actor.school_id)
        )
        traces = self.traces.snapshot(
            group_id=actor.group_id, school_id=actor.school_id
        )
        dashboard = dict(dashboard)
        dashboard["generated_at"] = dashboard.get("generated_at", ts.isoformat())
        dashboard["tenant"] = {
            "group_id": actor.group_id,
            "school_id": actor.school_id,
        }
        dashboard["metrics"] = snapshot
        dashboard["lineage_trace_count"] = len(traces)
        dashboard["sla"] = self.sla_summary()
        dashboard["support_metrics"] = self.support_summary()
        if db_metrics is not None:
            dashboard["db"] = dict(db_metrics)
        return dashboard

    def support_dashboard(
        self,
        actor: ActorContext,
        *,
        db_metrics: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if actor.actor_type != "staff":
            raise PermissionError("support metrics are only available to staff")
        if not actor.has_role(
            "principal", "deputy", "it_admin", "dpo", "group_director", "auditor"
        ):
            raise PermissionError(
                "support metrics require leadership, IT admin, DPO or auditor role"
            )
        ts = self._now(now)
        response: dict[str, Any] = {
            "generated_at": ts.isoformat(),
            "tenant": {
                "group_id": actor.group_id,
                "school_id": actor.school_id,
            },
            "sla": self.sla_summary(),
            "support_metrics": self.support_summary(),
            "metrics": self.registry.snapshot(
                tenant=(actor.group_id, actor.school_id)
            ),
        }
        if db_metrics is not None:
            response["db"] = dict(db_metrics)
        return response


# ---------------------------------------------------------------------------
# Tenant-scoped DB metric derivation from existing additive tables
# ---------------------------------------------------------------------------

_SECURITY_EVENT_PREFIXES = (
    "tenant.cross_denied",
    "action.classifier_denied",
    "approval.tampered",
    "memory.write_quarantined",
    "model.budget",
    "security.",
)


def _iso_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def collect_db_metrics(
    conn: Any,
    actor: ActorContext,
    *,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Derive safe tenant-scoped counters from existing P5.2/P5.5 tables."""
    generated = _aware(now, _utcnow)
    with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
        cur.row_factory = tuple_row
        job_counts: dict[str, int] = {}
        rows = cur.execute(
            "SELECT status, count(*) FROM ent_worker_job "
            "WHERE group_id = %s AND school_id = %s GROUP BY status ORDER BY status",
            (actor.group_id, actor.school_id),
        ).fetchall()
        for status, count in rows:
            job_counts[str(status)] = int(count)
        queue = {
            "counts": dict(sorted(job_counts.items())),
            "total": sum(job_counts.values()),
            "dead_letter": int(job_counts.get("DEAD_LETTER", 0)),
        }

        outbox_counts: dict[str, int] = {}
        outbox_dead = 0
        rows = cur.execute(
            "SELECT status, dead_letter, count(*) FROM ent_action_outbox "
            "WHERE group_id = %s AND school_id = %s "
            "GROUP BY status, dead_letter ORDER BY status, dead_letter",
            (actor.group_id, actor.school_id),
        ).fetchall()
        for status, dead_letter, count in rows:
            key = str(status)
            outbox_counts[key] = outbox_counts.get(key, 0) + int(count)
            if dead_letter:
                outbox_dead += int(count)
        outbox = {
            "counts": dict(sorted(outbox_counts.items())),
            "total": sum(outbox_counts.values()),
            "dead_letter": outbox_dead,
            "pending": int(outbox_counts.get("PENDING", 0)),
        }

        freshness_rows = cur.execute(
            "SELECT DISTINCT ON (dataset) dataset, freshness_minutes, checked_at "
            "FROM ent_data_health WHERE group_id = %s AND school_id = %s "
            "ORDER BY dataset, checked_at DESC",
            (actor.group_id, actor.school_id),
        ).fetchall()
        data_freshness = [
            {
                "dataset": str(dataset),
                "freshness_minutes": (
                    round(float(freshness), 4) if freshness is not None else None
                ),
                "checked_at": _iso_value(checked_at),
            }
            for dataset, freshness, checked_at in freshness_rows
        ]

        pending_row = cur.execute(
            "SELECT count(*) FROM ent_approval_action "
            "WHERE group_id = %s AND school_id = %s "
            "AND status = 'PENDING_HUMAN_APPROVAL'",
            (actor.group_id, actor.school_id),
        ).fetchone()
        pending_approvals = int(pending_row[0]) if pending_row else 0
        decided_rows = cur.execute(
            "SELECT created_at, decision_at FROM ent_approval_action "
            "WHERE group_id = %s AND school_id = %s AND decision_at IS NOT NULL "
            "ORDER BY decision_at, approval_id",
            (actor.group_id, actor.school_id),
        ).fetchall()
        latencies: list[float] = []
        for created_at, decision_at in decided_rows:
            if isinstance(created_at, datetime) and isinstance(decision_at, datetime):
                delta = (decision_at - created_at).total_seconds() / 3600.0
                latencies.append(round(max(0.0, delta), 4))
        latencies.sort()
        approval_latency: dict[str, Any] = {
            "count": len(latencies),
            "avg_hours": round(sum(latencies) / len(latencies), 4) if latencies else 0.0,
            "p95_hours": (
                round(latencies[min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)], 4)
                if latencies
                else 0.0
            ),
        }

        event_rows = cur.execute(
            "SELECT event_type, count(*) FROM ent_audit_log "
            "WHERE group_id = %s AND school_id = %s GROUP BY event_type ORDER BY event_type",
            (actor.group_id, actor.school_id),
        ).fetchall()
        memory_changes = 0
        skill_changes = 0
        security_events = 0
        for event_type, count in event_rows:
            name = str(event_type)
            amount = int(count)
            if name.startswith("memory."):
                memory_changes += amount
            if name.startswith("skill."):
                skill_changes += amount
            if name.startswith(_SECURITY_EVENT_PREFIXES):
                security_events += amount

    return {
        "generated_at": generated.isoformat(),
        "tenant": {"group_id": actor.group_id, "school_id": actor.school_id},
        "queue": queue,
        "outbox": outbox,
        "data_freshness": data_freshness,
        "approvals": {
            "pending": pending_approvals,
            "decided": len(latencies),
            "latency": approval_latency,
        },
        "changes": {
            "memory_change_count": memory_changes,
            "skill_change_count": skill_changes,
            "security_event_count": security_events,
        },
    }
