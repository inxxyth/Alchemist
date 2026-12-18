"""Phase 5 P5.8 security, KMS, uploads, headers and secret-scan regression tests.

Synthetic values only: no real secrets, real PII, network calls or .env reads.
All tests are deterministic and offline.
"""
from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from alan_platform.deployment import DeploymentError
from app.api import create_app
from app.config import ConfigError, Settings, load_settings
from app.security import (
    D4FieldCipher,
    EncryptedField,
    ExternalKmsAdapter,
    PIIRedactingFilter,
    SecurityConfigError,
    SecurityError,
    SecurityMiddleware,
    SyntheticLocalKms,
    UploadRejected,
    assert_upload_accepted,
    decrypt_record_fields,
    encrypt_record_fields,
    install_pii_log_guard,
    install_security_middleware,
    redact_log_value,
    require_secure_config,
    safe_config_diagnostics,
    sanitize_prompt_text,
    scrub_log_text,
    validate_security_config,
    validate_upload,
    verify_csrf_double_submit,
)
from app.security_scan import (
    SecurityScanError,
    build_sbom,
    main as security_scan_main,
    scan_secrets,
)
from evals.phase0.helpers import make_actor
from gate.audit import AuditLog

SYN_ROOT_SECRET = "synthetic-local-kms-root-secret-0123456789abcdef"
SYN_SESSION_SECRET = "synthetic-session-secret-0123456789abcdef"
SYN_DSN = "postgresql://syn_user:syn_pass_123@127.0.0.1:5432/syn_school"
SYN_EMAIL = "syn.student@example.invalid"
SYN_PHONE = "+971501234567"
SYN_EID = "784-1234-5678901-2"
SYN_BEARER = "Bearer syn-token-0123456789abcdef"
SYN_API_KEY = "sk-synthetic-0123456789abcdef"
SYN_PLAINTEXT = "synthetic-sensitive-clinical-note-do-not-leak"
SYN_OPAQUE_SECRET = "synthetic-opaque-value-archer-seven"
FIXED_NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


def _clock() -> datetime:
    return FIXED_NOW


def _prod_env(**overrides: str) -> dict[str, str]:
    env = {
        "MSOE_APP_ENV": "production",
        "MSOE_AUTH_MODE": "oidc",
        "MSOE_DATABASE_URL": SYN_DSN,
        "MSOE_SESSION_SECRET": SYN_SESSION_SECRET,
        "MSOE_CORS_ORIGINS": "https://sis.example.invalid",
        "MSOE_HOST_EMBED_ORIGINS": "https://sis.example.invalid",
    }
    env.update(overrides)
    return env


def _direct_prod_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "production",
        "auth_mode": "oidc",
        "bind_host": "127.0.0.1",
        "bind_port": 8000,
        "database_url": SYN_DSN,
        "test_database_url": None,
        "session_secret": SYN_SESSION_SECRET,
        "cors_origins": ("https://sis.example.invalid",),
        "host_embed_origins": ("https://sis.example.invalid",),
        "feature_flags": frozenset(),
        "llm_external_off": True,
    }
    values.update(overrides)
    return Settings(**values)


def _new_cipher() -> D4FieldCipher:
    audit = AuditLog(clock=_clock)
    kms = SyntheticLocalKms(root_secret=SYN_ROOT_SECRET)
    return D4FieldCipher(kms=kms, audit=audit, clock=_clock)


# ---------------------------------------------------------------------------
# Synthetic KMS adapter and D4 field encryption
# ---------------------------------------------------------------------------


def test_kms_adapter_is_explicitly_synthetic_and_external_stub_fails_closed() -> None:
    kms = SyntheticLocalKms(root_secret=SYN_ROOT_SECRET)
    assert kms.provider == "synthetic-local"
    assert kms.is_synthetic is True
    assert SYN_ROOT_SECRET not in repr(kms)
    assert "<redacted>" in repr(kms)

    cipher = _new_cipher()
    assert cipher.is_synthetic is True
    assert SYN_ROOT_SECRET not in repr(cipher)
    assert "synthetic-local" in repr(cipher)

    external = ExternalKmsAdapter(provider="external-kms")
    assert external.is_synthetic is False
    assert "configured=False" in repr(external)
    with pytest.raises(SecurityError) as caught:
        external.unwrap(None)  # type: ignore[arg-type]
    assert caught.value.code == "KMS_NOT_CONFIGURED"
    assert "external key service is connected in this build" in caught.value.message
    with pytest.raises(SecurityError) as caught_wrap:
        external.wrap(
            tenant_key="syn-group-001/syn-school-alpha",
            key_ref="k",
            version=1,
            plaintext=b"x",
            nonce=b"0" * 16,
        )
    assert caught_wrap.value.code == "KMS_NOT_CONFIGURED"

    with pytest.raises(SecurityError) as bad_provider:
        ExternalKmsAdapter(provider="bad provider")
    assert bad_provider.value.code == "INVALID_KMS_PROVIDER"

    with pytest.raises(DeploymentError) as short_root:
        SyntheticLocalKms(root_secret="too-short")
    assert "too-short" not in str(short_root.value)


def test_d4_field_encryption_roundtrip_tamper_tenant_aad_and_rotation() -> None:
    cipher = _new_cipher()
    admin = make_actor(roles=("it_admin",))
    other = make_actor(school_key="beta", roles=("it_admin",))
    teacher = make_actor(roles=("teacher",))
    cipher.register_tenant_key(admin, now=FIXED_NOW)
    cipher.register_tenant_key(other, now=FIXED_NOW)

    envelope = cipher.encrypt_text(
        admin,
        field="clinical_detail",
        record_id="syn-case-001",
        value=SYN_PLAINTEXT,
        extra_aad={"purpose": "clinic_note"},
        now=FIXED_NOW,
    )
    assert envelope.scheme == "synthetic-local-hmac-stream-v1"
    assert envelope.key_version == 1
    assert SYN_PLAINTEXT not in repr(envelope)
    assert SYN_PLAINTEXT not in str(envelope.to_dict())
    assert cipher.decrypt_text(
        admin,
        envelope,
        field="clinical_detail",
        record_id="syn-case-001",
        extra_aad={"purpose": "clinic_note"},
    ) == SYN_PLAINTEXT

    restored = EncryptedField.from_dict(json.loads(json.dumps(envelope.to_dict())))
    assert cipher.decrypt_text(
        admin,
        restored,
        field="clinical_detail",
        record_id="syn-case-001",
        extra_aad={"purpose": "clinic_note"},
    ) == SYN_PLAINTEXT

    # Cross-tenant, wrong field/record/AAD all fail closed without leaking text.
    with pytest.raises(SecurityError) as wrong_tenant:
        cipher.decrypt_text(
            other,
            envelope,
            field="clinical_detail",
            record_id="syn-case-001",
            extra_aad={"purpose": "clinic_note"},
        )
    assert wrong_tenant.value.code == "TENANT_DENIED"
    for field, record_id, extra in (
        ("medication", "syn-case-001", {"purpose": "clinic_note"}),
        ("clinical_detail", "syn-case-002", {"purpose": "clinic_note"}),
        ("clinical_detail", "syn-case-001", {"purpose": "other"}),
    ):
        with pytest.raises(SecurityError) as aad_error:
            cipher.decrypt_text(
                admin,
                envelope,
                field=field,
                record_id=record_id,
                extra_aad=extra,
            )
        assert aad_error.value.code == "AAD_MISMATCH"
        assert SYN_PLAINTEXT not in str(aad_error.value)
        assert SYN_PLAINTEXT not in repr(aad_error.value)

    # Tampered envelope fields are caught.
    forged_tag = dict(envelope.to_dict())
    forged_tag["tag"] = "0" * 64
    with pytest.raises(SecurityError) as tampered:
        cipher.decrypt_text(admin, forged_tag, field="clinical_detail", record_id="syn-case-001")
    assert tampered.value.code == "TAMPERED"
    assert SYN_PLAINTEXT not in str(tampered.value)

    forged_nonce = dict(envelope.to_dict())
    forged_nonce["nonce"] = "!!!not-base64!!!"
    with pytest.raises(SecurityError) as bad_nonce:
        cipher.decrypt_text(admin, forged_nonce, field="clinical_detail", record_id="syn-case-001")
    assert bad_nonce.value.code == "TAMPERED"

    forged_version = dict(envelope.to_dict())
    forged_version["key_version"] = 99
    with pytest.raises(SecurityError) as bad_version:
        cipher.decrypt_text(admin, forged_version, field="clinical_detail", record_id="syn-case-001")
    assert bad_version.value.code == "INVALID_KEY_VERSION"

    forged_ref = dict(envelope.to_dict())
    forged_ref["key_ref"] = "other-key"
    with pytest.raises(SecurityError) as bad_ref:
        cipher.decrypt_text(admin, forged_ref, field="clinical_detail", record_id="syn-case-001")
    assert bad_ref.value.code == "KEY_REF_MISMATCH"

    malformed = dict(envelope.to_dict())
    malformed.pop("tag")
    with pytest.raises(SecurityError) as bad_envelope:
        cipher.decrypt_text(admin, malformed, field="clinical_detail", record_id="syn-case-001")
    assert bad_envelope.value.code == "INVALID_ENVELOPE"

    # Rotation issues version 2 while older envelopes stay readable.
    rotated = cipher.rotate_tenant_key(admin, now=FIXED_NOW)
    assert rotated.active_version == 2
    assert cipher.decrypt_text(
        admin,
        envelope,
        field="clinical_detail",
        record_id="syn-case-001",
        extra_aad={"purpose": "clinic_note"},
    ) == SYN_PLAINTEXT
    newer = cipher.encrypt_text(
        admin,
        field="clinical_detail",
        record_id="syn-case-001",
        value="synthetic-after-rotation",
        extra_aad={"purpose": "clinic_note"},
        now=FIXED_NOW,
    )
    assert newer.key_version == 2
    assert (
        cipher.decrypt_text(
            admin,
            newer,
            field="clinical_detail",
            record_id="syn-case-001",
            extra_aad={"purpose": "clinic_note"},
        )
        == "synthetic-after-rotation"
    )

    with pytest.raises(SecurityError) as unauthorized:
        cipher.rotate_tenant_key(teacher, now=FIXED_NOW)
    assert unauthorized.value.code == "AUTHORIZATION_DENIED"
    assert SYN_PLAINTEXT not in str(unauthorized.value)


def test_d4_record_field_encryption_utility_roundtrips_without_plaintext_leak() -> None:
    cipher = _new_cipher()
    actor = make_actor(roles=("it_admin",))
    cipher.register_tenant_key(actor, now=FIXED_NOW)
    record = {
        "student_name": "Synthetic Student One",
        "clinical_detail": SYN_PLAINTEXT,
        "medication": "synthetic-medication-value",
        "note": "ordinary note stays readable",
        "optional_field": None,
    }
    encrypted, names = encrypt_record_fields(
        cipher,
        actor,
        record,
        record_id="syn-record-001",
        extra_aad={"source": "synthetic"},
        now=FIXED_NOW,
    )
    assert "clinical_detail" in names
    assert "medication" in names
    assert isinstance(encrypted["clinical_detail"], dict)
    assert encrypted["clinical_detail"]["scheme"] == "synthetic-local-hmac-stream-v1"
    assert encrypted["note"] == "ordinary note stays readable"
    assert encrypted["optional_field"] is None
    rendered = json.dumps(encrypted, sort_keys=True)
    assert SYN_PLAINTEXT not in rendered
    assert "synthetic-medication-value" not in rendered
    assert "Synthetic Student One" not in rendered

    decrypted = decrypt_record_fields(
        cipher,
        actor,
        encrypted,
        record_id="syn-record-001",
        extra_aad={"source": "synthetic"},
    )
    assert decrypted == record

    only_clinic, only_names = encrypt_record_fields(
        cipher,
        actor,
        record,
        record_id="syn-record-001",
        fields=["clinical_detail"],
        now=FIXED_NOW,
    )
    assert only_names == ("clinical_detail",)
    assert only_clinic["medication"] == "synthetic-medication-value"
    assert SYN_PLAINTEXT not in str(only_clinic["clinical_detail"])


# ---------------------------------------------------------------------------
# Fail-closed security config validation
# ---------------------------------------------------------------------------


def test_security_config_validation_accepts_safe_production_settings() -> None:
    settings = load_settings(_prod_env(MSOE_LLM_EXTERNAL="off"))
    report = validate_security_config(settings)
    assert report.ok is True
    assert report.issues == ()
    assert require_secure_config(settings) == report
    diagnostics = safe_config_diagnostics(settings)
    rendered = json.dumps(diagnostics, sort_keys=True)
    assert diagnostics["security"]["ok"] is True
    assert SYN_SESSION_SECRET not in rendered
    assert SYN_DSN not in rendered
    assert "syn_pass_123" not in rendered


@pytest.mark.parametrize(
    "overrides,expected_code,env_name",
    [
        ({"database_url": None}, "PRODUCTION_DATABASE_MISSING", "MSOE_DATABASE_URL"),
        ({"session_secret": None}, "PRODUCTION_SESSION_SECRET_MISSING", "MSOE_SESSION_SECRET"),
        ({"session_secret": "short-secret"}, "SESSION_SECRET_WEAK", "MSOE_SESSION_SECRET"),
        ({"auth_mode": "local_synthetic"}, "PRODUCTION_AUTH_MODE_WEAK", "MSOE_AUTH_MODE"),
        (
            {"cors_origins": ("http://sis.example.invalid",)},
            "CORS_ORIGIN_UNSAFE",
            "MSOE_CORS_ORIGINS",
        ),
        (
            {"host_embed_origins": ("*",)},
            "HOST_EMBED_ORIGIN_UNSAFE",
            "MSOE_HOST_EMBED_ORIGINS",
        ),
        (
            {"database_url": "mysql://syn_user:leak-password@127.0.0.1/syn"},
            "INVALID_DATABASE_URL",
            "MSOE_DATABASE_URL",
        ),
    ],
)
def test_security_config_fails_closed_without_echoing_values(
    overrides: dict[str, Any], expected_code: str, env_name: str
) -> None:
    settings = _direct_prod_settings(**overrides)
    report = validate_security_config(settings)
    assert report.ok is False
    codes = [issue.code for issue in report.issues]
    assert expected_code in codes
    issue = next(item for item in report.issues if item.code == expected_code)
    assert env_name in issue.message
    with pytest.raises(SecurityConfigError) as caught:
        require_secure_config(settings)
    assert isinstance(caught.value, ConfigError)
    combined = " ".join(
        [issue.message for issue in report.issues] + [str(caught.value)]
    )
    for forbidden in (
        SYN_SESSION_SECRET,
        SYN_DSN,
        "syn_pass_123",
        "leak-password",
        "short-secret",
        "local_synthetic_should_not_echo",
    ):
        assert forbidden not in combined


# ---------------------------------------------------------------------------
# PII / secret logging guard
# ---------------------------------------------------------------------------


def _capturing_logger(
    name: str, fmt: str = "%(message)s", *, secrets: tuple[str, ...] = ()
) -> tuple[logging.Logger, io.StringIO]:
    stream = io.StringIO()
    target = logging.getLogger(name)
    target.handlers.clear()
    target.filters.clear()
    target.propagate = False
    target.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter(fmt))
    target.addHandler(handler)
    install_pii_log_guard(target, secrets=secrets)
    return target, stream


def test_log_filter_redacts_pii_tokens_dsns_cookies_and_exceptions() -> None:
    target, stream = _capturing_logger(
        "test.p5_8.pii", secrets=(SYN_OPAQUE_SECRET,)
    )
    target.info(
        "student %s phone %s eid %s",
        SYN_EMAIL,
        SYN_PHONE,
        SYN_EID,
    )
    line = stream.getvalue()
    assert SYN_EMAIL not in line and SYN_PHONE not in line and SYN_EID not in line
    assert "[EMAIL_REDACTED]" in line
    assert "[PHONE_REDACTED]" in line
    assert "[EMIRATES_ID_REDACTED]" in line

    target.info(
        "dsn=%s auth=%s key=%s env MSOE_SESSION_SECRET=%s cookie alan_session=syn-cookie-value-123",
        SYN_DSN,
        SYN_BEARER,
        SYN_API_KEY,
        SYN_SESSION_SECRET,
    )
    output = stream.getvalue()
    for forbidden in (
        SYN_DSN,
        "syn_pass_123",
        SYN_BEARER,
        SYN_API_KEY,
        SYN_SESSION_SECRET,
        "syn-cookie-value-123",
    ):
        assert forbidden not in output
    assert "[DSN_REDACTED]" in output
    assert "[TOKEN_REDACTED]" in output
    assert "[REDACTED]" in output

    try:
        raise RuntimeError(f"failure with {SYN_DSN} and {SYN_SESSION_SECRET}")
    except RuntimeError:
        target.exception("request failed")
    exception_output = stream.getvalue()
    assert SYN_DSN not in exception_output
    assert SYN_SESSION_SECRET not in exception_output
    assert "syn_pass_123" not in exception_output
    assert "[DSN_REDACTED]" in exception_output

    target.info("opaque configured value %s", SYN_OPAQUE_SECRET)
    configured_output = stream.getvalue()
    assert SYN_OPAQUE_SECRET not in configured_output
    assert "[REDACTED]" in configured_output


def test_log_filter_redacts_structured_extras_and_prompt_text() -> None:
    target, stream = _capturing_logger("test.p5_8.extras", fmt="%(message)s | %(detail)s")
    target.info(
        "event",
        extra={
            "detail": f"email {SYN_EMAIL} token {SYN_API_KEY}",
            "session_secret": SYN_SESSION_SECRET,
        },
    )
    # Formatter only renders detail; session_secret was still redacted in record.
    detail_output = stream.getvalue()
    assert SYN_EMAIL not in detail_output
    assert SYN_API_KEY not in detail_output
    assert "[EMAIL_REDACTED]" in detail_output
    assert "[TOKEN_REDACTED]" in detail_output

    redacted = redact_log_value(
        {
            "session_secret": SYN_SESSION_SECRET,
            "note": f"mail {SYN_EMAIL}",
            "nested": {"dsn": SYN_DSN},
            "items": [SYN_BEARER, b"binary-synthetic"],
        }
    )
    rendered = json.dumps(redacted, sort_keys=True)
    for forbidden in (SYN_SESSION_SECRET, SYN_EMAIL, SYN_DSN, SYN_BEARER, "syn_pass_123"):
        assert forbidden not in rendered
    assert redacted["session_secret"] == "[SECRET_REDACTED]"
    assert redacted["items"][1] == "[BINARY_REDACTED]"

    result = scrub_log_text(
        f"prompt email={SYN_EMAIL} phone={SYN_PHONE} token={SYN_API_KEY} dsn={SYN_DSN}"
    )
    assert SYN_EMAIL not in result.text
    assert SYN_PHONE not in result.text
    assert SYN_API_KEY not in result.text
    assert SYN_DSN not in result.text
    assert result.redaction_count >= 4
    kinds = {redaction.kind for redaction in result.redactions}
    assert {"email", "phone", "token", "dsn"} <= kinds

    prompt = sanitize_prompt_text(
        f"Use {SYN_OPAQUE_SECRET} for {SYN_EMAIL}", extra_terms=[SYN_OPAQUE_SECRET]
    )
    assert SYN_OPAQUE_SECRET not in prompt
    assert SYN_EMAIL not in prompt
    assert "[REDACTED]" in prompt
    assert "[EMAIL_REDACTED]" in prompt
    patterned_prompt = sanitize_prompt_text(f"Use {SYN_SESSION_SECRET} for {SYN_EMAIL}")
    assert SYN_SESSION_SECRET not in patterned_prompt
    assert SYN_EMAIL not in patterned_prompt
    assert "[SECRET_REDACTED]" in patterned_prompt

    assert isinstance(PIIRedactingFilter(), logging.Filter)
    assert verify_csrf_double_submit("abc", "abc") is True
    assert verify_csrf_double_submit("abc", "xyz") is False
    assert verify_csrf_double_submit(None, "abc") is False


# ---------------------------------------------------------------------------
# Security middleware: headers, CSP, CORS, CSRF origin and body limits
# ---------------------------------------------------------------------------


def _bare_app() -> FastAPI:
    app = FastAPI()

    @app.get("/ok")
    def ok() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        body = await request.body()
        return {"bytes": len(body)}

    @app.get("/crash")
    def crash() -> dict[str, str]:
        raise RuntimeError(f"do-not-leak {SYN_SESSION_SECRET} {SYN_DSN}")

    return app


def _assert_security_headers(response: Any, *, frame_ancestors: str = "'none'") -> None:
    assert response.headers["x-request-id"].startswith("req_")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    assert "camera=()" in response.headers["permissions-policy"]
    csp = response.headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert f"frame-ancestors {frame_ancestors}" in csp
    assert "x-frame-options" not in response.headers
    assert len(response.headers.get_list("content-security-policy")) == 1
    assert len(response.headers.get_list("x-content-type-options")) == 1
    assert len(response.headers.get_list("x-request-id")) == 1


def test_security_middleware_headers_errors_and_body_limit() -> None:
    settings = load_settings({"MSOE_APP_ENV": "test"})
    app = _bare_app()
    assert install_security_middleware(app, settings, max_body_bytes=16) is app
    assert install_security_middleware(app, settings, max_body_bytes=16) is app
    assert sum(1 for item in app.user_middleware if item.cls is SecurityMiddleware) == 1
    client = TestClient(app, raise_server_exceptions=False)

    ok = client.get("/ok")
    assert ok.status_code == 200
    _assert_security_headers(ok)

    not_found = client.get("/missing")
    assert not_found.status_code == 404
    _assert_security_headers(not_found)

    crash = client.get("/crash")
    assert crash.status_code == 500
    assert crash.json()["status"] == "error"
    assert crash.json()["code"] == "INTERNAL_ERROR"
    assert "do-not-leak" not in crash.text
    assert SYN_SESSION_SECRET not in crash.text
    assert SYN_DSN not in crash.text
    _assert_security_headers(crash)

    exact = client.post("/echo", content=b"x" * 16)
    assert exact.status_code == 200
    assert exact.json() == {"bytes": 16}
    limited = client.post("/echo", content=b"x" * 17)
    assert limited.status_code == 413
    payload = limited.json()
    assert payload["status"] == "error"
    assert payload["code"] == "PAYLOAD_TOO_LARGE"
    assert payload["message"] == "The request is larger than allowed."
    assert payload["request_id"] == limited.headers["x-request-id"]
    _assert_security_headers(limited)

    def chunks() -> Any:
        yield b"0123456789"
        yield b"0123456789"

    streamed = client.post("/echo", content=chunks())
    assert streamed.status_code == 413
    assert streamed.json()["code"] == "PAYLOAD_TOO_LARGE"
    _assert_security_headers(streamed)


def test_security_middleware_cors_closed_by_default_and_scoped_when_configured() -> None:
    closed_settings = load_settings({"MSOE_APP_ENV": "test"})
    closed_app = _bare_app()
    install_security_middleware(closed_app, closed_settings)
    closed = TestClient(closed_app)

    no_cors = closed.get("/ok", headers={"Origin": "https://sis.example.invalid"})
    assert "access-control-allow-origin" not in no_cors.headers
    denied_preflight = closed.options(
        "/ok",
        headers={
            "Origin": "https://sis.example.invalid",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert denied_preflight.status_code == 403
    assert denied_preflight.json()["code"] == "CORS_DENIED"
    assert "access-control-allow-origin" not in denied_preflight.headers
    _assert_security_headers(denied_preflight)

    allowed_origin = "https://sis.example.invalid"
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_CORS_ORIGINS": allowed_origin,
            "MSOE_HOST_EMBED_ORIGINS": allowed_origin,
        }
    )
    app = _bare_app()
    install_security_middleware(app, settings)
    client = TestClient(app)

    allowed = client.get("/ok", headers={"Origin": allowed_origin})
    assert allowed.status_code == 200
    _assert_security_headers(
        allowed, frame_ancestors=f"'self' {allowed_origin}"
    )
    assert allowed.headers.get_list("access-control-allow-origin") == [allowed_origin]
    assert allowed.headers["access-control-allow-credentials"] == "true"
    assert "X-Request-ID" in allowed.headers["access-control-expose-headers"]
    assert "Origin" in allowed.headers["vary"]

    evil = client.get("/ok", headers={"Origin": "https://evil.example.invalid"})
    assert evil.status_code == 200
    assert "access-control-allow-origin" not in evil.headers
    _assert_security_headers(evil, frame_ancestors=f"'self' {allowed_origin}")

    preflight = client.options(
        "/ok",
        headers={
            "Origin": allowed_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token",
        },
    )
    assert preflight.status_code == 204
    assert preflight.headers.get_list("access-control-allow-origin") == [allowed_origin]
    assert "POST" in preflight.headers["access-control-allow-methods"]
    assert "content-type" in preflight.headers["access-control-allow-headers"].lower()
    assert "x-csrf-token" in preflight.headers["access-control-allow-headers"].lower()
    _assert_security_headers(preflight, frame_ancestors=f"'self' {allowed_origin}")

    bad_method = client.options(
        "/ok",
        headers={"Origin": allowed_origin, "Access-Control-Request-Method": "TRACE"},
    )
    assert bad_method.status_code == 403
    assert bad_method.json()["code"] == "CORS_DENIED"
    bad_header = client.options(
        "/ok",
        headers={
            "Origin": allowed_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-Evil-Header",
        },
    )
    assert bad_header.status_code == 403
    assert bad_header.json()["code"] == "CORS_DENIED"

    csrf_denied = client.post(
        "/echo", content=b"abc", headers={"Origin": "https://evil.example.invalid"}
    )
    assert csrf_denied.status_code == 403
    assert csrf_denied.json()["code"] == "CSRF_FAILED"
    assert "evil.example.invalid" not in csrf_denied.text
    _assert_security_headers(csrf_denied, frame_ancestors=f"'self' {allowed_origin}")
    csrf_allowed = client.post(
        "/echo", content=b"abc", headers={"Origin": allowed_origin}
    )
    assert csrf_allowed.status_code == 200
    assert csrf_allowed.json() == {"bytes": 3}
    no_origin = client.post("/echo", content=b"abc")
    assert no_origin.status_code == 200


def test_security_middleware_preserves_p5_1_created_app_behavior_without_duplicate_headers() -> None:
    allowed_origin = "https://sis.example.invalid"
    settings = load_settings(
        {
            "MSOE_APP_ENV": "test",
            "MSOE_CORS_ORIGINS": allowed_origin,
            "MSOE_HOST_EMBED_ORIGINS": allowed_origin,
            "MSOE_LLM_EXTERNAL": "off",
        }
    )
    app = create_app(settings)
    install_security_middleware(app, settings)
    client = TestClient(app)

    health = client.get("/health", headers={"Origin": allowed_origin})
    assert health.status_code == 200
    _assert_security_headers(health, frame_ancestors=f"'self' {allowed_origin}")
    assert health.headers.get_list("access-control-allow-origin") == [allowed_origin]
    assert health.headers["x-content-type-options"] == "nosniff"
    assert "x-frame-options" not in health.headers

    missing = client.get("/no-such-route")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"
    assert missing.json()["request_id"] == missing.headers["x-request-id"]
    _assert_security_headers(missing, frame_ancestors=f"'self' {allowed_origin}")


# ---------------------------------------------------------------------------
# Upload / attachment validation and quarantine findings
# ---------------------------------------------------------------------------


def _pdf_bytes() -> bytes:
    return b"%PDF-1.4\n%synthetic-pdf-body\n%%EOF\n"


def _jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0" + b"synthetic-jpeg-body"


def _png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"


def _heic_bytes() -> bytes:
    return b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"


@pytest.mark.parametrize(
    "filename,content,mime,detected,safe_name",
    [
        ("report.pdf", _pdf_bytes(), "application/pdf", "application/pdf", "report.pdf"),
        ("report.pdf", _pdf_bytes(), "application/pdf; charset=binary", "application/pdf", "report.pdf"),
        ("photo.JPG", _jpeg_bytes(), "image/jpeg", "image/jpeg", "photo.jpg"),
        ("photo.jpeg", _jpeg_bytes(), "image/jpeg", "image/jpeg", "photo.jpeg"),
        ("image.png", _png_bytes(), "image/png", "image/png", "image.png"),
        ("photo.heic", _heic_bytes(), "image/heic", "image/heic", "photo.heic"),
        ("photo.heif", _heic_bytes(), "image/heif", "image/heic", "photo.heif"),
    ],
)
def test_valid_upload_types_are_accepted_with_honest_quarantine_findings(
    filename: str, content: bytes, mime: str, detected: str, safe_name: str
) -> None:
    result = validate_upload(filename, content, declared_content_type=mime)
    assert result.accepted is True
    assert result.quarantined is False
    assert result.code == "UPLOAD_ACCEPTED"
    assert result.detected_type == detected
    assert result.safe_filename == safe_name
    assert result.size_bytes == len(content)
    assert result.message != result.code
    assert " " in result.message
    finding_codes = [finding.code for finding in result.findings]
    assert "NO_MALWARE_SCAN" in finding_codes
    assert "STRUCTURE_CHECKED" in finding_codes
    advisory = next(f for f in result.findings if f.code == "NO_MALWARE_SCAN")
    assert advisory.severity == "advisory"
    assert "not been scanned" in advisory.message
    assert "clean" not in advisory.message.lower()
    assert "synthetic-pdf-body" not in json.dumps(result.to_dict(), sort_keys=True)


def test_upload_filename_sanitization_and_plain_language_rejections() -> None:
    pdf = _pdf_bytes()
    png = _png_bytes()
    accepted = validate_upload(
        "my report (final).pdf", pdf, declared_content_type="application/pdf"
    )
    assert accepted.accepted is True
    assert accepted.safe_filename == "my_report_final.pdf"
    assert "/" not in accepted.safe_filename and "\\" not in accepted.safe_filename

    cases: list[tuple[str, bytes, str, str]] = [
        ("../../etc/passwd.pdf", pdf, "application/pdf", "PATH_TRAVERSAL_BLOCKED"),
        ("..\\evil.pdf", pdf, "application/pdf", "PATH_TRAVERSAL_BLOCKED"),
        ("/abs/report.pdf", pdf, "application/pdf", "PATH_TRAVERSAL_BLOCKED"),
        ("report%2e%2e.pdf", pdf, "application/pdf", "PATH_TRAVERSAL_BLOCKED"),
        ("report.pdf.exe", pdf, "application/pdf", "DANGEROUS_FILE_TYPE"),
        ("report.exe.pdf", pdf, "application/pdf", "DANGEROUS_FILE_TYPE"),
        ("report.pdf.html", pdf, "application/pdf", "DANGEROUS_FILE_TYPE"),
        ("notes.html", b"<html><script>alert(1)</script></html>", "text/html", "DANGEROUS_FILE_TYPE"),
        ("vector.svg", b"<svg onload='alert(1)'></svg>", "image/svg+xml", "DANGEROUS_FILE_TYPE"),
        ("run.js", b"alert('synthetic')", "application/javascript", "DANGEROUS_FILE_TYPE"),
        ("payload.exe", b"MZ\x90\x00synthetic", "application/octet-stream", "DANGEROUS_FILE_TYPE"),
        ("report.pdf.pdf", pdf, "application/pdf", "DOUBLE_EXTENSION_BLOCKED"),
        ("report.pdf.png", png, "image/png", "DOUBLE_EXTENSION_BLOCKED"),
        ("report.pdf", b"<html><script>alert(1)</script></html>", "application/pdf", "TYPE_MISMATCH"),
        ("report.pdf", png, "application/pdf", "TYPE_MISMATCH"),
        ("report.png", png, "text/html", "TYPE_NOT_ALLOWED"),
        ("report.pdf", pdf, "image/png", "TYPE_MISMATCH"),
        ("report.txt", b"synthetic text body", "text/plain", "UNSUPPORTED_FILE_TYPE"),
        ("archive.pdf", b"PK\x03\x04" + b"\x00" * 32, "application/pdf", "ARCHIVE_NOT_ALLOWED"),
        ("bad\x00name.pdf", pdf, "application/pdf", "FILENAME_INVALID"),
        ("bad:name.pdf", pdf, "application/pdf", "FILENAME_INVALID"),
        (".hidden.pdf", pdf, "application/pdf", "FILENAME_INVALID"),
        ("", pdf, "application/pdf", "FILENAME_REQUIRED"),
        (
            "wrongbrand.heic",
            b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom",
            "image/heic",
            "TYPE_MISMATCH",
        ),
    ]
    for filename, content, mime, expected_code in cases:
        result = validate_upload(filename, content, declared_content_type=mime)
        assert result.accepted is False, (filename, expected_code)
        assert result.quarantined is True
        assert result.code == expected_code, (filename, result.code, expected_code)
        assert result.safe_filename is None
        assert result.message != result.code
        assert " " in result.message
        assert result.findings and result.findings[-1].severity == "blocking"
        assert result.quarantine_findings == result.findings
        rendered = json.dumps(result.to_dict(), sort_keys=True)
        assert "alert(" not in rendered
        assert "synthetic-pdf-body" not in rendered
        assert "passwd" not in rendered

    empty = validate_upload("report.pdf", b"")
    assert empty.code == "UPLOAD_EMPTY"
    assert empty.accepted is False
    too_big = validate_upload("report.pdf", pdf + b"A" * 200, max_bytes=64)
    assert too_big.code == "UPLOAD_TOO_LARGE"
    assert too_big.accepted is False
    assert "64 bytes" in too_big.message

    with pytest.raises(TypeError):
        validate_upload("report.pdf", "not bytes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        validate_upload("report.pdf", pdf, max_bytes=0)

    accepted_result = validate_upload("report.pdf", pdf, declared_content_type="application/pdf")
    assert assert_upload_accepted(accepted_result) is accepted_result
    with pytest.raises(UploadRejected) as caught:
        assert_upload_accepted(too_big)
    assert caught.value.code == "UPLOAD_TOO_LARGE"
    assert caught.value.message == too_big.message


# ---------------------------------------------------------------------------
# Dependency/SBOM and secret scanner
# ---------------------------------------------------------------------------


def _write_scan_fixture(root: Path) -> None:
    app_dir = root / "app"
    app_dir.mkdir()
    (app_dir / "clean.py").write_text("VALUE = 1\n", encoding="utf-8")
    (app_dir / "leak.py").write_text(
        "# synthetic scanner fixture\n"
        f'API_TOKEN = "{SYN_API_KEY}"\n'
        f'DATABASE_URL = "{SYN_DSN}"\n'
        f'BEARER = "{SYN_BEARER}"\n'
        'PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\\n'
        'synthetic-key-body\\n-----END PRIVATE KEY-----"\n',
        encoding="utf-8",
    )
    (root / ".env").write_text(
        f"MSOE_SESSION_SECRET={SYN_SESSION_SECRET}\nSYN_ENV_MARKER=do-not-read\n",
        encoding="utf-8",
    )
    (root / ".env.local").write_text("SYN_ENV_MARKER=do-not-read\n", encoding="utf-8")
    node_modules = root / "node_modules"
    node_modules.mkdir()
    (node_modules / "leak.js").write_text(
        f'const leaked = "{SYN_API_KEY}";\n', encoding="utf-8"
    )
    (root / "requirements.txt").write_text(
        "# synthetic fixture requirements\n"
        "fastapi>=0.115\n"
        "uvicorn[standard]>=0.30\n"
        "python-multipart>=0.0.9\n"
        "pydantic==2.7.1\n",
        encoding="utf-8",
    )


def test_secret_scanner_finds_synthetic_secret_never_prints_it_and_skips_env_files(
    tmp_path: Path,
) -> None:
    _write_scan_fixture(tmp_path)
    report = scan_secrets([".env", ".env.local", "app", "node_modules"], root=tmp_path)
    codes = {finding.code for finding in report.findings}
    assert {"API_KEY", "DATABASE_DSN", "BEARER_TOKEN", "PRIVATE_KEY"} <= codes
    assert all(finding.path == "app/leak.py" for finding in report.findings)
    assert all(finding.line >= 1 for finding in report.findings)
    assert report.files_scanned == 2
    assert ".env" in report.skipped
    assert ".env.local" in report.skipped
    assert "node_modules" in report.skipped

    rendered = json.dumps(report.to_dict(), sort_keys=True)
    for forbidden in (
        SYN_API_KEY,
        SYN_DSN,
        "syn_pass_123",
        SYN_BEARER,
        "synthetic-key-body",
        SYN_SESSION_SECRET,
        "SYN_ENV_MARKER",
        "do-not-read",
    ):
        assert forbidden not in rendered
    assert rendered == json.dumps(
        scan_secrets([".env", ".env.local", "app", "node_modules"], root=tmp_path).to_dict(),
        sort_keys=True,
    )

    env_only = scan_secrets([".env"], root=tmp_path)
    assert env_only.findings == ()
    assert env_only.files_scanned == 0
    assert env_only.skipped == (".env",)
    assert "SYN_ENV_MARKER" not in json.dumps(env_only.to_dict(), sort_keys=True)

    with pytest.raises(SecurityScanError) as missing_path:
        scan_secrets(["does-not-exist"], root=tmp_path)
    assert missing_path.value.code == "PATH_NOT_FOUND"


def test_secret_scanner_is_clean_on_its_own_security_modules() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    report = scan_secrets(
        ["app/security.py", "app/security_scan.py"], root=repo_root
    )
    assert report.findings == (), [
        (finding.path, finding.line, finding.code) for finding in report.findings
    ]
    assert report.files_scanned == 2


def test_sbom_is_deterministic_and_parses_requirements(tmp_path: Path) -> None:
    _write_scan_fixture(tmp_path)
    first = build_sbom(tmp_path / "requirements.txt")
    second = build_sbom(tmp_path / "requirements.txt")
    assert first == second
    assert first["bom_format"] == "alan-requirements-sbom/v1"
    assert first["source"] == "requirements.txt"
    assert "timestamp" not in json.dumps(first, sort_keys=True)
    names = [component["name"] for component in first["components"]]
    assert names == ["fastapi", "pydantic", "python-multipart", "uvicorn"]
    by_name = {component["name"]: component for component in first["components"]}
    assert by_name["uvicorn"]["extras"] == ["standard"]
    assert by_name["uvicorn"]["version_specifier"] == ">=0.30"
    assert by_name["pydantic"]["version"] == "2.7.1"
    assert by_name["pydantic"]["purl"] == "pkg:pypi/pydantic@2.7.1"

    repo_root = Path(__file__).resolve().parents[2]
    repo_sbom = build_sbom(repo_root / "requirements.txt")
    repo_names = {component["name"] for component in repo_sbom["components"]}
    assert {
        "fastapi",
        "uvicorn",
        "pydantic",
        "httpx",
        "psycopg",
        "python-multipart",
    } <= repo_names
    assert repo_sbom == build_sbom(repo_root / "requirements.txt")


def test_security_scan_cli_reports_findings_without_leaking_and_clean_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_scan_fixture(tmp_path)
    repo_root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.security_scan",
            "--root",
            str(tmp_path),
            ".env",
            "app",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "findings"
    assert any(finding["code"] == "DATABASE_DSN" for finding in payload["findings"])
    assert ".env" in payload["skipped"]
    assert "sbom" in payload
    combined = result.stdout + result.stderr
    for forbidden in (
        SYN_API_KEY,
        SYN_DSN,
        "syn_pass_123",
        SYN_BEARER,
        "synthetic-key-body",
        SYN_SESSION_SECRET,
        "SYN_ENV_MARKER",
        "do-not-read",
    ):
        assert forbidden not in combined

    clean_root = tmp_path / "clean_repo"
    clean_root.mkdir()
    (clean_root / "app").mkdir()
    (clean_root / "app" / "ok.py").write_text("VALUE = 'ok'\n", encoding="utf-8")
    (clean_root / "requirements.txt").write_text("fastapi>=0.115\n", encoding="utf-8")
    exit_code = security_scan_main(["--root", str(clean_root), "app"])
    captured = capsys.readouterr()
    assert exit_code == 0
    clean_payload = json.loads(captured.out)
    assert clean_payload["status"] == "ok"
    assert clean_payload["findings"] == []
    assert clean_payload["sbom"]["components"][0]["name"] == "fastapi"
    assert "timestamp" not in captured.out
