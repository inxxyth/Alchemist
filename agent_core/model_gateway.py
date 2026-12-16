"""Provider-agnostic model gateway with PII scrub, budgets and offline mode.

Current provider is OpenRouter (whole catalogue selectable; free defaults and
fallback).  Every external call is strictly PII-scrubbed; malformed model IDs
fail before any network call; `MSOE_LLM_EXTERNAL=off` returns deterministic
templates and makes zero calls.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Protocol, runtime_checkable

from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext
from gate.audit import AuditLog

DEFAULT_FREE_MODEL = "nvidia/nemotron-3.5-lightning:free"
DEFAULT_FREE_FALLBACK = "nvidia/nemotron-3.5-super-vl:free"

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")


class LLMConfigError(ValueError):
    """Malformed model id or invalid gateway configuration (pre-network)."""


class ModelGatewayError(Exception):
    """Typed gateway runtime failure."""


class BudgetExceededError(ModelGatewayError):
    def __init__(self, scope: str, limit: int) -> None:
        super().__init__(f"{scope} budget exceeded (limit={limit})")
        self.scope = scope
        self.limit = limit


class ModelCallError(ModelGatewayError):
    """All configured model attempts failed."""


def validate_model_id(model_id: Any) -> str:
    """Reject only malformed model IDs; the whole catalogue stays selectable."""
    if not isinstance(model_id, str):
        raise LLMConfigError("model id must be a string")
    if not model_id or len(model_id) > 200:
        raise LLMConfigError("model id length is invalid")
    if any(ch.isspace() or ord(ch) < 32 for ch in model_id):
        raise LLMConfigError("model id must not contain whitespace or control chars")
    if model_id.startswith("/") or model_id.endswith("/") or "//" in model_id:
        raise LLMConfigError("model id has an invalid slash placement")
    if ".." in model_id or not _MODEL_ID_RE.match(model_id):
        raise LLMConfigError("model id contains invalid characters")
    return model_id


def external_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    source = env if env is not None else os.environ
    raw = str(source.get("MSOE_LLM_EXTERNAL", "on")).strip().lower()
    return raw not in {"off", "0", "false", "no"}


@runtime_checkable
class ModelTransport(Protocol):
    def send(
        self,
        *,
        model: str,
        prompt: str,
        timeout: float,
        headers: Mapping[str, str],
    ) -> str: ...


@dataclass(frozen=True)
class BudgetLimits:
    max_calls_per_tenant: int = 1000
    max_calls_per_user: int = 200
    max_calls_per_task: int = 20

    def __post_init__(self) -> None:
        for name in (
            "max_calls_per_tenant",
            "max_calls_per_user",
            "max_calls_per_task",
        ):
            if getattr(self, name) < 1:
                raise LLMConfigError(f"{name} must be >= 1")


class BudgetLedger:
    def __init__(self, limits: BudgetLimits) -> None:
        self.limits = limits
        self._tenant: dict[str, int] = {}
        self._user: dict[str, int] = {}
        self._task: dict[str, int] = {}

    def consume(self, *, tenant: str, user: str, task: str) -> None:
        checks = (
            ("tenant", self._tenant, tenant, self.limits.max_calls_per_tenant),
            ("user", self._user, user, self.limits.max_calls_per_user),
            ("task", self._task, task, self.limits.max_calls_per_task),
        )
        for scope, bucket, key, limit in checks:
            if bucket.get(key, 0) + 1 > limit:
                raise BudgetExceededError(f"{scope}:{key}", limit)
        for _scope, bucket, key, _limit in checks:
            bucket[key] = bucket.get(key, 0) + 1

    def usage(self) -> dict[str, dict[str, int]]:
        return {
            "tenant": dict(self._tenant),
            "user": dict(self._user),
            "task": dict(self._task),
        }


@dataclass(frozen=True)
class CallRecord:
    sequence: int
    requested_model: str
    used_model: str
    offline: bool
    fallback_used: bool
    redaction_count: int
    prompt_sha256: str
    transport_attempts: int
    error_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "requested_model": self.requested_model,
            "used_model": self.used_model,
            "offline": self.offline,
            "fallback_used": self.fallback_used,
            "redaction_count": self.redaction_count,
            "prompt_sha256": self.prompt_sha256,
            "transport_attempts": self.transport_attempts,
            "error_count": self.error_count,
        }


@dataclass(frozen=True)
class GatewayResponse:
    text: str
    requested_model: str
    used_model: str
    offline: bool
    fallback_used: bool
    redaction_count: int


class ModelGateway:
    def __init__(
        self,
        *,
        transport: Optional[ModelTransport] = None,
        default_model: str = DEFAULT_FREE_MODEL,
        fallback_model: str = DEFAULT_FREE_FALLBACK,
        timeout: float = 30.0,
        limits: Optional[BudgetLimits] = None,
        env: Optional[Mapping[str, str]] = None,
        audit: Optional[AuditLog] = None,
        clock: Optional[Callable[[], Any]] = None,
    ) -> None:
        validate_model_id(default_model)
        validate_model_id(fallback_model)
        if not default_model.endswith(":free"):
            raise LLMConfigError("default model must be a :free variant")
        if not fallback_model.endswith(":free"):
            raise LLMConfigError("fallback model must be a :free variant")
        if timeout <= 0:
            raise LLMConfigError("timeout must be positive")
        self._transport = transport
        self._default_model = default_model
        self._fallback_model = fallback_model
        self._timeout = float(timeout)
        self._budget = BudgetLedger(limits or BudgetLimits())
        self._env = env
        self._audit = audit
        self._telemetry: list[CallRecord] = []
        self._offline_override = False

    @property
    def default_model(self) -> str:
        return self._default_model

    @property
    def fallback_model(self) -> str:
        return self._fallback_model

    def telemetry(self) -> tuple[CallRecord, ...]:
        return tuple(self._telemetry)

    def _is_offline(self) -> bool:
        if self._offline_override:
            return True
        return not external_enabled(self._env)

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

        if self._is_offline():
            text = (
                f"[offline deterministic template task_class={task_class}] "
                "External model calls are disabled; use deterministic metrics, "
                "templates and checks."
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
            raise LLMConfigError("external model mode requires a transport")

        # Charge the task/tenant/user budget before any network attempt.
        self._budget.consume(tenant=tenant_key, user=actor.actor_id, task=task_id)

        if scrubbed.redaction_count and self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="pii.redacted",
                subject_id=task_id,
                payload={
                    "context": "external_model",
                    "redaction_count": scrubbed.redaction_count,
                    "redactions": [
                        {"kind": r.kind, "count": r.count}
                        for r in scrubbed.redactions
                    ],
                },
            )

        headers = {"X-Title": "Alchemist", "Content-Type": "application/json"}
        call_timeout = float(timeout) if timeout is not None else self._timeout
        if call_timeout <= 0:
            raise LLMConfigError("timeout must be positive")
        attempts = 0
        errors = 0
        last_error: Optional[BaseException] = None
        candidates: list[tuple[str, bool]] = [(requested, False)]
        if requested != self._fallback_model:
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
                    raise ModelCallError("transport returned a non-string response")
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
                        event_type="model.call",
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
            f"all model attempts failed after {attempts} attempt(s)"
        ) from last_error


class OpenRouterTransport:
    """Minimal stdlib OpenRouter transport; secrets never appear in errors/logs."""

    def __init__(
        self,
        *,
        env: Optional[Mapping[str, str]] = None,
        base_url: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
    ) -> None:
        source = env if env is not None else os.environ
        self._base_url = (
            base_url
            or source.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
        ).rstrip("/")
        self._api_key = source.get("OPENROUTER_API_KEY", "")
        self._max_tokens = int(max_tokens)
        self._temperature = float(temperature)
        if not self._base_url.startswith("https://"):
            raise LLMConfigError("OpenRouter base URL must use https")
        if not self._api_key:
            raise LLMConfigError("OPENROUTER_API_KEY is required for external calls")

    def send(
        self,
        *,
        model: str,
        prompt: str,
        timeout: float,
        headers: Mapping[str, str],
    ) -> str:
        body = json.dumps(
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": self._max_tokens,
                "temperature": self._temperature,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}/chat/completions",
            data=body,
            method="POST",
            headers={
                **dict(headers),
                "Authorization": f"Bearer {self._api_key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ModelCallError(
                f"OpenRouter request failed with HTTP {exc.code}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelCallError("OpenRouter request failed") from exc
        try:
            return str(payload["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelCallError("OpenRouter returned an unexpected payload") from exc
