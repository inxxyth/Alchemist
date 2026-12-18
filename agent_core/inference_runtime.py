"""P5.26 production inference runtime configuration and evaluation store.

Config comes from environment names only. Missing local endpoint/credentials
fail closed when inference is attempted; offline mode (``MSOE_LLM_EXTERNAL=off``)
keeps the deterministic template path with zero network calls.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.pii import scrub_text
from agent_core.inference_router import (
    InferenceSample,
    LocalInferenceTransport,
    LocalModelGateway,
    ResidencyConfig,
    ResidencyModelGateway,
    evaluate_inference_routes,
)
from agent_core.model_gateway import (
    LLMConfigError,
    ModelCallError,
    ModelGateway,
    external_enabled,
    validate_model_id,
)
from alan_platform.tenancy import ActorContext

LOCAL_BASE_ENV = "MSOE_LOCAL_INFERENCE_BASE_URL"
LOCAL_TOKEN_ENV = "MSOE_LOCAL_INFERENCE_TOKEN"
LOCAL_MODEL_ENV = "MSOE_LOCAL_INFERENCE_MODEL"
RESIDENCY_COUNTRY_ENV = "MSOE_RESIDENCY_COUNTRY"
EXTERNAL_ZDR_ENV = "MSOE_EXTERNAL_ZDR"
DEFAULT_LOCAL_MODEL = "qwen/qwen4-35b"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InferenceRuntimeStatus(dict):
    """Plain dict with stable JSON shape for status endpoints/tests."""


class _UnavailableExternalGateway:
    def complete(self, prompt: str, **kwargs: Any) -> Any:
        raise ModelCallError("external model transport is not configured")


def runtime_status(env: Mapping[str, str]) -> dict[str, Any]:
    model = str(env.get(LOCAL_MODEL_ENV, DEFAULT_LOCAL_MODEL)).strip() or DEFAULT_LOCAL_MODEL
    try:
        validate_model_id(model)
        model_valid = True
    except LLMConfigError:
        model_valid = False
    country = str(env.get(RESIDENCY_COUNTRY_ENV, "AE")).strip().upper() or "AE"
    zdr = str(env.get(EXTERNAL_ZDR_ENV, "off")).strip().lower() in ("on", "1", "true", "yes")
    base_configured = bool(str(env.get(LOCAL_BASE_ENV, "")).strip())
    token_configured = bool(str(env.get(LOCAL_TOKEN_ENV, "")).strip())
    return {
        "status": "not-provisioned" if not (base_configured and token_configured) else "configured-not-verified",
        "implementation_status": "env-configured-not-provisioned",
        "provisioned": False,
        "country": country,
        "local_model": model,
        "model_valid": model_valid,
        "local_base_env": LOCAL_BASE_ENV,
        "local_token_env": LOCAL_TOKEN_ENV,
        "local_model_env": LOCAL_MODEL_ENV,
        "base_url_configured": base_configured,
        "token_configured": token_configured,
        "credential_values_included": False,
        "offline": not external_enabled(env),
        "external_zdr_enabled": zdr,
        "dpa_update_required": True,
        "residency_attestation": "external-dpa-pending",
        "network_calls_made": False,
    }


def build_residency_gateway(
    env: Mapping[str, str],
    *,
    local_transport: Any = None,
    external_transport: Any = None,
    audit: Any = None,
    clock: Callable[[], datetime] = _utcnow,
    authorize: Optional[Callable[[ActorContext, str], bool]] = None,
) -> ResidencyModelGateway:
    model = str(env.get(LOCAL_MODEL_ENV, DEFAULT_LOCAL_MODEL)).strip() or DEFAULT_LOCAL_MODEL
    validate_model_id(model)
    country = str(env.get(RESIDENCY_COUNTRY_ENV, "AE")).strip().upper() or "AE"
    zdr = str(env.get(EXTERNAL_ZDR_ENV, "off")).strip().lower() in ("on", "1", "true", "yes")
    config = ResidencyConfig(
        country=country,
        local_model=model,
        external_zdr_enabled=zdr,
    )
    offline = not external_enabled(env)
    resolved_local = local_transport
    if resolved_local is None and not offline:
        base = str(env.get(LOCAL_BASE_ENV, "")).strip()
        token = str(env.get(LOCAL_TOKEN_ENV, "")).strip()
        if base and token:
            if not base.startswith("https://") and not base.startswith("http://127.0.0.1"):
                raise LLMConfigError("local inference base URL must use https")
            resolved_local = LocalInferenceTransport(
                base_url=base,
                token_provider=lambda: str(env.get(LOCAL_TOKEN_ENV, "")).strip(),
            )
    local_gateway = LocalModelGateway(
        transport=resolved_local,
        default_model=model,
        env=env,
        audit=audit,
        clock=clock,
    )
    external_gateway: Any
    if external_transport is not None:
        external_gateway = ModelGateway(
            transport=external_transport,
            env=env,
            audit=audit,
            clock=clock,
        )
    else:
        external_gateway = _UnavailableExternalGateway()
    return ResidencyModelGateway(
        local=local_gateway,
        external=external_gateway,
        config=config,
        audit=audit,
        clock=clock,
        authorize=authorize,
    )


def export_residency_profile(env: Mapping[str, str]) -> dict[str, Any]:
    status = runtime_status(env)
    model = status["local_model"]
    profile = {
        "country": status["country"],
        "local_model": model,
        "local_region": str(env.get("MSOE_LOCAL_REGION", "azure-uae-north")).strip()
        or "azure-uae-north",
        "offline": status["offline"],
        "external_zdr_enabled": status["external_zdr_enabled"],
        "external_requires_pii_scrub": True,
        "external_requires_zdr": True,
        "local_never_bypasses_gate": True,
        "dpa_update_required": True,
        "residency_attestation": "external-dpa-pending",
        "credential_values_included": False,
    }
    return profile


class RouteEvaluationStore:
    """Atomic JSON store for synthetic route/latency/cost/quality evaluations."""

    def __init__(self, path: str | os.PathLike[str], *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._path = Path(path)
        self._clock = clock
        self._records: list[dict[str, Any]] = []
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise LLMConfigError("route evaluation store could not be read") from exc
            if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("evaluations"), list):
                raise LLMConfigError("route evaluation store is malformed")
            self._records = [dict(row) for row in raw["evaluations"] if isinstance(row, Mapping)]

    def record(
        self,
        samples: Sequence[InferenceSample],
        *,
        evaluated_by: str,
        env: Mapping[str, str],
    ) -> dict[str, Any]:
        result = evaluate_inference_routes(samples)
        record = {
            "evaluated_at": self._clock().isoformat(),
            "evaluated_by": evaluated_by,
            "country": str(env.get(RESIDENCY_COUNTRY_ENV, "AE")).strip().upper() or "AE",
            "provisioned": False,
            "offline": True,
            "result": result,
        }
        # Ensure no secret values in stored metadata.
        serialized = json.dumps(record, sort_keys=True, default=str)
        scrub = scrub_text(serialized)
        if scrub.redaction_count:
            raise LLMConfigError("route evaluation record contained scrubbed PII")
        self._records.append(record)
        self._persist()
        return record

    def _persist(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"version": 1, "evaluations": self._records},
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        fd, temp_name = tempfile.mkstemp(prefix=".route-evals-", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def records(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(item) for item in self._records)
