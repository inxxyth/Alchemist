"""Phase 4 P4.4 UAE-local inference routing and residency contracts.

The router keeps the product model API (`complete(prompt, actor=...,
task_id=..., task_class=...)`) unchanged while choosing between a UAE-local
GPU endpoint and the existing OpenRouter gateway.  Restricted task classes
never leave the local node; external calls require both strict PII scrubbing
(the existing gateway behavior) and an explicit ZDR attestation.  Offline mode
(`MSOE_LLM_EXTERNAL=off`) makes zero local or external calls.  The hook to
authorize a caller runs before any transport call, and local inference never
exposes a tool or Gate bypass.
"""

from __future__ import annotations

import hashlib
import json
import math
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext
from agent_core.model_gateway import (
    BudgetLedger,
    BudgetLimits,
    CallRecord,
    GatewayResponse,
    LLMConfigError,
    ModelCallError,
    ModelGatewayError,
    external_enabled,
    validate_model_id,
)
from gate.audit import AuditLog

LOCAL_DEFAULT_MODEL = "qwen/qwen4-35b"
SUPPORTED_RESIDENCY_COUNTRIES = frozenset({"AE", "SA", "QA", "KW", "BH", "OM"})
DEFAULT_LOCAL_ONLY_TASK_CLASSES = ("safeguarding", "clinic", "restricted")
DEFAULT_EXTERNAL_PREFERRED_TASK_CLASSES = ("deep_research", "deep_investigation")


class ResidencyRoutingError(ModelGatewayError):
    """Routing, residency, ACL or availability failure with a traceable code."""

    def __init__(self, message: str, *, code: str = "RESIDENCY_ROUTING_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ResidencyConfig:
    country: str = "AE"
    local_region: str = "azure-uae-north"
    local_model: str = LOCAL_DEFAULT_MODEL
    local_only_task_classes: tuple[str, ...] = DEFAULT_LOCAL_ONLY_TASK_CLASSES
    external_preferred_task_classes: tuple[str, ...] = DEFAULT_EXTERNAL_PREFERRED_TASK_CLASSES
    allow_external_fallback: bool = True
    external_zdr_enabled: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.country, str) or self.country not in SUPPORTED_RESIDENCY_COUNTRIES:
            raise LLMConfigError(
                "residency country must be one of the supported GCC codes"
            )
        if not isinstance(self.local_region, str) or not self.local_region.strip():
            raise LLMConfigError("local_region is required")
        validate_model_id(self.local_model)
        if not isinstance(self.local_only_task_classes, tuple):
            raise LLMConfigError("local_only_task_classes must be a tuple")
        if not isinstance(self.external_preferred_task_classes, tuple):
            raise LLMConfigError("external_preferred_task_classes must be a tuple")
        local_only = set(self.local_only_task_classes)
        external_preferred = set(self.external_preferred_task_classes)
        if local_only & external_preferred:
            raise LLMConfigError(
                "a task class cannot be both local-only and external-preferred"
            )
        for value in self.allow_external_fallback, self.external_zdr_enabled:
            if not isinstance(value, bool):
                raise LLMConfigError("routing flags must be booleans")


def _default_request_json(
    url: str,
    headers: Mapping[str, str],
    timeout: float,
    body: Mapping[str, Any],
) -> Optional[Mapping[str, Any]]:
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(body)).encode("utf-8"),
        method="POST",
        headers=dict(headers),
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ModelCallError(f"local inference request failed with HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelCallError("local inference request failed") from exc
    if not isinstance(data, Mapping):
        raise ModelCallError("local inference returned an unexpected payload")
    return data


class LocalInferenceTransport:
    """Minimal stdlib transport for an OpenAI-compatible local GPU endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        token_provider: Optional[Callable[[], str]] = None,
        request_json: Optional[
            Callable[[str, Mapping[str, str], float, Mapping[str, Any]], Optional[Mapping[str, Any]]]
        ] = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.startswith("https://"):
            raise LLMConfigError("local inference base URL must use https")
        if token_provider is not None and not callable(token_provider):
            raise LLMConfigError("token_provider must be callable")
        self._base_url = base_url.rstrip("/")
        self._token_provider = token_provider
        self._request_json = request_json or _default_request_json
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
            raise LLMConfigError("max_tokens must be a positive integer")
        self._max_tokens = max_tokens
        if isinstance(temperature, bool) or not isinstance(temperature, (int, float)):
            raise LLMConfigError("temperature must be numeric")
        self._temperature = float(temperature)

    def __repr__(self) -> str:
        return f"LocalInferenceTransport(base_url={self._base_url!r})"

    def send(
        self,
        *,
        model: str,
        prompt: str,
        timeout: float,
        headers: Mapping[str, str],
    ) -> str:
        validate_model_id(model)
        if timeout <= 0:
            raise LLMConfigError("timeout must be positive")
        request_headers = dict(headers)
        if self._token_provider is not None:
            token = self._token_provider()
            if not isinstance(token, str) or not token.strip():
                raise ModelCallError("local inference authentication is not configured")
            request_headers["Authorization"] = f"Bearer {token.strip()}"
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": self._max_tokens,
            "temperature": self._temperature,
        }
        payload = self._request_json(
            f"{self._base_url}/chat/completions", request_headers, timeout, body
        )
        if not isinstance(payload, Mapping):
            raise ModelCallError("local inference returned an unexpected payload")
        try:
            return str(payload["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelCallError("local inference returned an unexpected payload") from exc


class LocalModelGateway:
    """Local model gateway with PII scrub, budget caps, audit and offline mode."""

    def __init__(
        self,
        *,
        transport: Optional[Any] = None,
        default_model: str = LOCAL_DEFAULT_MODEL,
        fallback_model: Optional[str] = None,
        timeout: float = 30.0,
        limits: Optional[BudgetLimits] = None,
        env: Optional[Mapping[str, str]] = None,
        audit: Optional[AuditLog] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        validate_model_id(default_model)
        if fallback_model is not None:
            validate_model_id(fallback_model)
        if timeout <= 0:
            raise LLMConfigError("timeout must be positive")
        self._transport = transport
        self._default_model = default_model
        self._fallback_model = fallback_model
        self._timeout = float(timeout)
        self._budget = BudgetLedger(limits or BudgetLimits())
        self._env = env
        self._audit = audit
        self._clock = clock or _utcnow
        self._telemetry: list[CallRecord] = []

    @property
    def default_model(self) -> str:
        return self._default_model

    def telemetry(self) -> tuple[CallRecord, ...]:
        return tuple(self._telemetry)

    def _record(
        self,
        *,
        requested: str,
        used: str,
        offline: bool,
        fallback_used: bool,
        redaction_count: int,
        prompt_sha256: str,
        attempts: int,
        errors: int,
    ) -> None:
        self._telemetry.append(
            CallRecord(
                sequence=len(self._telemetry) + 1,
                requested_model=requested,
                used_model=used,
                offline=offline,
                fallback_used=fallback_used,
                redaction_count=redaction_count,
                prompt_sha256=prompt_sha256,
                transport_attempts=attempts,
                error_count=errors,
            )
        )

    def complete(
        self,
        prompt: str,
        *,
        actor: ActorContext,
        task_id: str,
        task_class: str = "chat",
        model: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> GatewayResponse:
        if not isinstance(prompt, str):
            raise TypeError("prompt must be a string")
        if not task_id.strip():
            raise LLMConfigError("task_id is required")
        requested = validate_model_id(model) if model is not None else self._default_model
        scrubbed = scrub_text(prompt)
        prompt_hash = hashlib.sha256(scrubbed.text.encode("utf-8")).hexdigest()
        tenant_key = f"{actor.group_id}:{actor.school_id}"
        if not external_enabled(self._env):
            text = (
                f"[offline deterministic template task_class={task_class}] "
                "Model inference is disabled; use deterministic metrics, templates and checks."
            )
            self._record(
                requested=requested,
                used="offline-template",
                offline=True,
                fallback_used=False,
                redaction_count=scrubbed.redaction_count,
                prompt_sha256=prompt_hash,
                attempts=0,
                errors=0,
            )
            if self._audit is not None:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="model.offline",
                    subject_id=task_id,
                    payload={
                        "route": "local",
                        "task_class": task_class,
                        "redaction_count": scrubbed.redaction_count,
                    },
                )
            return GatewayResponse(
                text=text,
                requested_model=requested,
                used_model="offline-template",
                offline=True,
                fallback_used=False,
                redaction_count=scrubbed.redaction_count,
            )
        if self._transport is None:
            raise LLMConfigError("local inference mode requires a transport")
        self._budget.consume(tenant=tenant_key, user=actor.actor_id, task=task_id)
        if scrubbed.redaction_count and self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="pii.redacted",
                subject_id=task_id,
                payload={
                    "context": "local_model",
                    "redaction_count": scrubbed.redaction_count,
                    "redactions": [
                        {"kind": item.kind, "count": item.count}
                        for item in scrubbed.redactions
                    ],
                },
            )
        headers = {"Content-Type": "application/json"}
        call_timeout = float(timeout) if timeout is not None else self._timeout
        if call_timeout <= 0:
            raise LLMConfigError("timeout must be positive")
        attempts = 0
        errors = 0
        last_error: Optional[BaseException] = None
        candidates: list[tuple[str, bool]] = [(requested, False)]
        if self._fallback_model is not None and self._fallback_model != requested:
            candidates.append((self._fallback_model, True))
        for candidate_model, is_fallback in candidates:
            attempts += 1
            try:
                raw = self._transport.send(
                    model=candidate_model,
                    prompt=scrubbed.text,
                    timeout=call_timeout,
                    headers=headers,
                )
                if not isinstance(raw, str):
                    raise ModelCallError("local transport returned a non-string response")
                self._record(
                    requested=requested,
                    used=candidate_model,
                    offline=False,
                    fallback_used=is_fallback,
                    redaction_count=scrubbed.redaction_count,
                    prompt_sha256=prompt_hash,
                    attempts=attempts,
                    errors=errors,
                )
                if self._audit is not None:
                    self._audit.append(
                        group_id=actor.group_id,
                        school_id=actor.school_id,
                        actor_id=actor.actor_id,
                        event_type="model.local_call",
                        subject_id=task_id,
                        payload={
                            "task_class": task_class,
                            "requested_model": requested,
                            "used_model": candidate_model,
                            "fallback_used": is_fallback,
                            "redaction_count": scrubbed.redaction_count,
                        },
                    )
                return GatewayResponse(
                    text=raw,
                    requested_model=requested,
                    used_model=candidate_model,
                    offline=False,
                    fallback_used=is_fallback,
                    redaction_count=scrubbed.redaction_count,
                )
            except Exception as exc:  # boundary collects attempt failure for fallback
                errors += 1
                last_error = exc
                continue
        self._record(
            requested=requested,
            used="",
            offline=False,
            fallback_used=False,
            redaction_count=scrubbed.redaction_count,
            prompt_sha256=prompt_hash,
            attempts=attempts,
            errors=errors,
        )
        raise ModelCallError(
            f"all local model attempts failed after {attempts} attempt(s)"
        ) from last_error


class ResidencyModelGateway:
    """Product-compatible router between local UAE inference and OpenRouter."""

    def __init__(
        self,
        *,
        local: LocalModelGateway,
        external: Any,
        config: ResidencyConfig,
        audit: Optional[AuditLog] = None,
        clock: Optional[Callable[[], datetime]] = None,
        authorize: Optional[Callable[[ActorContext, str], bool]] = None,
    ) -> None:
        if not isinstance(config, ResidencyConfig):
            raise LLMConfigError("config must be a ResidencyConfig")
        if authorize is not None and not callable(authorize):
            raise LLMConfigError("authorize must be callable")
        self._local = local
        self._external = external
        self._config = config
        self._audit = audit
        self._clock = clock or _utcnow
        self._authorize = authorize

    @property
    def config(self) -> ResidencyConfig:
        return self._config

    def route_for(self, task_class: str) -> dict[str, Any]:
        if task_class in self._config.local_only_task_classes:
            return {
                "task_class": task_class,
                "primary": "local",
                "fallback": None,
                "reason": "local_only_data_class",
            }
        if task_class in self._config.external_preferred_task_classes:
            return {
                "task_class": task_class,
                "primary": "external",
                "fallback": "local",
                "reason": "external_preferred_task_class",
            }
        fallback = (
            "external"
            if self._config.allow_external_fallback and self._config.external_zdr_enabled
            else None
        )
        return {
            "task_class": task_class,
            "primary": "local",
            "fallback": fallback,
            "reason": "local_first_default",
        }

    def complete(
        self,
        prompt: str,
        *,
        actor: ActorContext,
        task_id: str,
        task_class: str = "chat",
        model: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> GatewayResponse:
        if self._authorize is not None and not self._authorize(actor, task_class):
            if self._audit is not None:
                self._audit.append(
                    group_id=actor.group_id,
                    school_id=actor.school_id,
                    actor_id=actor.actor_id,
                    event_type="inference.route_denied",
                    subject_id=task_id,
                    payload={"task_class": task_class, "code": "ACL_DENIED"},
                    occurred_at=self._clock(),
                )
            raise ResidencyRoutingError(
                "Model inference is not permitted for this role or task.",
                code="ACL_DENIED",
            )
        local_only = task_class in self._config.local_only_task_classes
        external_preferred = task_class in self._config.external_preferred_task_classes
        external_usable = self._config.external_zdr_enabled

        def call_local() -> GatewayResponse:
            return self._local.complete(
                prompt,
                actor=actor,
                task_id=task_id,
                task_class=task_class,
                model=model if model is not None and not local_only else None,
                timeout=timeout,
            )

        def call_external() -> GatewayResponse:
            return self._external.complete(
                prompt,
                actor=actor,
                task_id=task_id,
                task_class=task_class,
                model=model,
                timeout=timeout,
            )

        if external_preferred and external_usable:
            try:
                response = call_external()
                self._record_route(actor, task_id, task_class, "external", False)
                return response
            except (ModelGatewayError, LLMConfigError) as external_exc:
                try:
                    response = call_local()
                except (ModelGatewayError, LLMConfigError) as local_exc:
                    raise ResidencyRoutingError(
                        "Both the external and local model routes are unavailable.",
                        code="ALL_ROUTES_FAILED",
                    ) from local_exc
                self._record_route(actor, task_id, task_class, "local", True)
                return response

        try:
            response = call_local()
            self._record_route(actor, task_id, task_class, "local", False)
            return response
        except (ModelGatewayError, LLMConfigError) as local_exc:
            if local_only:
                self._record_route(actor, task_id, task_class, "none", False, failed=True)
                raise ResidencyRoutingError(
                    "Local UAE inference is unavailable, so this restricted task "
                    "was not sent to an external provider.",
                    code="LOCAL_ONLY_UNAVAILABLE",
                ) from local_exc
            if not self._config.allow_external_fallback:
                self._record_route(actor, task_id, task_class, "none", False, failed=True)
                raise ResidencyRoutingError(
                    "Local inference is unavailable and external fallback is disabled.",
                    code="LOCAL_UNAVAILABLE",
                ) from local_exc
            if not external_usable:
                self._record_route(actor, task_id, task_class, "none", False, failed=True)
                raise ResidencyRoutingError(
                    "Local inference is unavailable and the external route requires "
                    "ZDR, which is not enabled.",
                    code="EXTERNAL_ZDR_REQUIRED",
                ) from local_exc
            try:
                response = call_external()
            except (ModelGatewayError, LLMConfigError) as external_exc:
                self._record_route(actor, task_id, task_class, "none", False, failed=True)
                raise ResidencyRoutingError(
                    "Both local and external model routes are unavailable.",
                    code="ALL_ROUTES_FAILED",
                ) from external_exc
            self._record_route(actor, task_id, task_class, "external", True)
            return response

    def _record_route(
        self,
        actor: ActorContext,
        task_id: str,
        task_class: str,
        route: str,
        fallback_used: bool,
        *,
        failed: bool = False,
    ) -> None:
        if self._audit is None:
            return
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="inference.route_selected",
            subject_id=task_id,
            payload={
                "task_class": task_class,
                "route": route,
                "fallback_used": fallback_used,
                "failed": failed,
                "country": self._config.country,
                "local_region": self._config.local_region,
            },
            occurred_at=self._clock(),
        )


@dataclass(frozen=True)
class InferenceSample:
    route: str
    task_class: str
    latency_ms: float
    cost_usd: float
    quality_score: float
    residency_ok: bool


def _p95(values: Sequence[float]) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return round(ordered[index], 2)


def evaluate_inference_routes(
    samples: Sequence[InferenceSample],
    *,
    latency_target_ms: float = 15_000.0,
    quality_target: float = 0.7,
) -> dict[str, Any]:
    """Synthetic route comparison for latency, cost, quality and residency."""
    if not samples:
        raise ResidencyRoutingError("at least one sample is required", code="INVALID_INPUT")
    grouped: dict[str, list[InferenceSample]] = {}
    for sample in samples:
        if not isinstance(sample, InferenceSample):
            raise ResidencyRoutingError("samples must be InferenceSample values", code="INVALID_INPUT")
        if sample.route not in ("local", "openrouter"):
            raise ResidencyRoutingError("unknown inference route", code="INVALID_INPUT")
        if sample.latency_ms <= 0 or not math.isfinite(sample.latency_ms):
            raise ResidencyRoutingError("latency_ms must be positive", code="INVALID_INPUT")
        if sample.cost_usd < 0 or not math.isfinite(sample.cost_usd):
            raise ResidencyRoutingError("cost_usd must be non-negative", code="INVALID_INPUT")
        if not 0.0 <= sample.quality_score <= 1.0:
            raise ResidencyRoutingError("quality_score must be between 0 and 1", code="INVALID_INPUT")
        if not isinstance(sample.residency_ok, bool):
            raise ResidencyRoutingError("residency_ok must be boolean", code="INVALID_INPUT")
        grouped.setdefault(sample.route, []).append(sample)
    routes: dict[str, dict[str, Any]] = {}
    blockers: list[str] = []
    for route in sorted(grouped):
        rows = grouped[route]
        latencies = [row.latency_ms for row in rows]
        quality = sum(row.quality_score for row in rows) / len(rows)
        mean_latency = sum(latencies) / len(latencies)
        p95_latency = _p95(latencies)
        mean_cost = sum(row.cost_usd for row in rows) / len(rows)
        residency_ok = all(row.residency_ok for row in rows)
        routes[route] = {
            "count": len(rows),
            "mean_latency_ms": round(mean_latency, 2),
            "p95_latency_ms": p95_latency,
            "mean_cost_usd": round(mean_cost, 6),
            "mean_quality_score": round(quality, 4),
            "residency_ok": residency_ok,
        }
        if p95_latency > latency_target_ms:
            blockers.append(
                f"{route} p95 latency {p95_latency} ms exceeds target {latency_target_ms} ms"
            )
        if quality < quality_target:
            blockers.append(
                f"{route} mean quality {round(quality, 4)} is below target {quality_target}"
            )
        if not residency_ok:
            blockers.append(f"{route} residency check failed")
    return {
        "status": "synthetic-evaluation",
        "synthetic_only": True,
        "passed": not blockers,
        "blockers": blockers,
        "routes": routes,
        "sample_count": len(samples),
        "latency_target_ms": float(latency_target_ms),
        "quality_target": float(quality_target),
        "caveat": (
            "Synthetic evaluation only, not a production benchmark; local GPU "
            "provisioning and DPA updates remain external gates."
        ),
    }


def residency_profile(config: ResidencyConfig) -> dict[str, Any]:
    if not isinstance(config, ResidencyConfig):
        raise LLMConfigError("config must be a ResidencyConfig")
    return {
        "status": "synthetic-not-provisioned",
        "country": config.country,
        "local_region": config.local_region,
        "local_model": config.local_model,
        "local_only_task_classes": list(config.local_only_task_classes),
        "external_preferred_task_classes": list(config.external_preferred_task_classes),
        "allow_external_fallback": config.allow_external_fallback,
        "external_zdr_enabled": config.external_zdr_enabled,
        "external_requires_pii_scrub": True,
        "external_requires_zdr": True,
        "local_never_bypasses_gate": True,
        "offline_mode": "MSOE_LLM_EXTERNAL=off makes zero calls",
        "dpa_update_required": True,
        "residency_attestation": "external-dpa-pending",
    }
