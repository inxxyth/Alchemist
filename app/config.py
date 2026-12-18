"""Phase 5 P5.1 failure-first configuration for the production API.

Environment names are the approved P5.1 contract (ADR 0016). Values and
secrets are never included in validation errors or public representations.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import urlsplit

from alan_platform.settings import FEATURE_FLAG_NAMES

ENV_NAMES = (
    "MSOE_APP_ENV",
    "MSOE_DATABASE_URL",
    "MSOE_TEST_DATABASE_URL",
    "MSOE_SESSION_SECRET",
    "MSOE_AUTH_MODE",
    "MSOE_BIND_HOST",
    "MSOE_BIND_PORT",
    "MSOE_CORS_ORIGINS",
    "MSOE_HOST_EMBED_ORIGINS",
    "MSOE_FEATURE_FLAGS",
)

APP_ENVS = frozenset({"development", "test", "staging", "production"})
AUTH_MODES = frozenset({"local_synthetic", "host_launch", "oidc", "saml"})
MIN_SESSION_SECRET_LENGTH = 32


class ConfigError(ValueError):
    """Invalid deployment configuration. Messages never contain env values."""


@dataclass(frozen=True, slots=True)
class Settings:
    app_env: str
    auth_mode: str
    bind_host: str
    bind_port: int
    database_url: str | None = field(default=None, repr=False)
    test_database_url: str | None = field(default=None, repr=False)
    session_secret: str | None = field(default=None, repr=False)
    cors_origins: tuple[str, ...] = ()
    host_embed_origins: tuple[str, ...] = ()
    feature_flags: frozenset[str] = field(default_factory=frozenset)
    llm_external_off: bool = False

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def feature_enabled(self, name: str) -> bool:
        if name not in FEATURE_FLAG_NAMES:
            raise KeyError(f"unknown enterprise feature flag: {name}")
        return name in self.feature_flags

    def to_public_dict(self) -> dict[str, object]:
        return {
            "app_env": self.app_env,
            "auth_mode": self.auth_mode,
            "bind_host": self.bind_host,
            "bind_port": self.bind_port,
            "database_configured": self.database_url is not None,
            "test_database_configured": self.test_database_url is not None,
            "session_secret_configured": self.session_secret is not None,
            "cors_origins": list(self.cors_origins),
            "host_embed_origins": list(self.host_embed_origins),
            "feature_flags": sorted(self.feature_flags),
            "llm_external_off": self.llm_external_off,
        }


def _raw(source: Mapping[str, str], name: str) -> str | None:
    value = source.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be a string value.")
    stripped = value.strip()
    return stripped or None


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    source = os.environ if environ is None else environ

    app_env = _raw(source, "MSOE_APP_ENV") or "development"
    if app_env not in APP_ENVS:
        raise ConfigError("MSOE_APP_ENV must be one of: development, test, staging, production.")
    is_production = app_env == "production"

    auth_mode = _raw(source, "MSOE_AUTH_MODE")
    if auth_mode is None:
        if is_production:
            raise ConfigError("MSOE_AUTH_MODE must be set explicitly in production.")
        auth_mode = "local_synthetic"
    if auth_mode not in AUTH_MODES:
        raise ConfigError("MSOE_AUTH_MODE must be one of: local_synthetic, host_launch, oidc, saml.")
    if is_production and auth_mode == "local_synthetic":
        raise ConfigError("MSOE_AUTH_MODE cannot be local_synthetic in production.")

    bind_host = _raw(source, "MSOE_BIND_HOST") or "127.0.0.1"
    if any(character.isspace() for character in bind_host):
        raise ConfigError("MSOE_BIND_HOST must not contain whitespace.")

    bind_port = _bind_port(source, "MSOE_BIND_PORT", 8000)

    database_url = _optional_postgres_url(source, "MSOE_DATABASE_URL")
    if is_production and database_url is None:
        raise ConfigError("MSOE_DATABASE_URL is required in production.")
    test_database_url = _optional_postgres_url(source, "MSOE_TEST_DATABASE_URL")

    session_secret = _optional_session_secret(source)
    if is_production and session_secret is None:
        raise ConfigError("MSOE_SESSION_SECRET is required in production.")

    cors_origins = _origins(source, "MSOE_CORS_ORIGINS", is_production)
    host_embed_origins = _origins(source, "MSOE_HOST_EMBED_ORIGINS", is_production)
    feature_flags = _feature_flags(source)
    llm_external_off = (_raw(source, "MSOE_LLM_EXTERNAL") or "on").lower() == "off"

    return Settings(
        app_env=app_env,
        auth_mode=auth_mode,
        bind_host=bind_host,
        bind_port=bind_port,
        database_url=database_url,
        test_database_url=test_database_url,
        session_secret=session_secret,
        cors_origins=cors_origins,
        host_embed_origins=host_embed_origins,
        feature_flags=feature_flags,
        llm_external_off=llm_external_off,
    )


def _bind_port(source: Mapping[str, str], name: str, default: int) -> int:
    raw = _raw(source, name)
    if raw is None:
        return default
    if not raw.isdigit():
        raise ConfigError(f"{name} must be an integer between 1 and 65535.")
    port = int(raw)
    if port < 1 or port > 65535:
        raise ConfigError(f"{name} must be an integer between 1 and 65535.")
    return port


def _optional_session_secret(source: Mapping[str, str]) -> str | None:
    secret = _raw(source, "MSOE_SESSION_SECRET")
    if secret is None:
        return None
    if len(secret) < MIN_SESSION_SECRET_LENGTH:
        raise ConfigError(
            f"MSOE_SESSION_SECRET must be at least {MIN_SESSION_SECRET_LENGTH} characters."
        )
    return secret


def _optional_postgres_url(source: Mapping[str, str], name: str) -> str | None:
    value = _raw(source, name)
    if value is None:
        return None
    if any(character.isspace() for character in value):
        raise ConfigError(f"{name} must be a PostgreSQL URL without whitespace.")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ConfigError(f"{name} must be a valid PostgreSQL URL.") from None
    if (
        parts.scheme not in {"postgresql", "postgres"}
        or not parts.hostname
        or port == 0
        or parts.path in {"", "/"}
    ):
        raise ConfigError(f"{name} must be a PostgreSQL URL (postgresql://host/db).")
    return value


def _origins(source: Mapping[str, str], name: str, is_production: bool) -> tuple[str, ...]:
    raw = _raw(source, name)
    if raw is None:
        return ()
    origins: list[str] = []
    for part in raw.split(","):
        origin = part.strip()
        if not origin:
            continue
        _validate_origin(name, origin, is_production)
        if origin not in origins:
            origins.append(origin)
    if not origins:
        raise ConfigError(f"{name} must contain at least one origin when set.")
    return tuple(origins)


def _validate_origin(name: str, origin: str, is_production: bool) -> None:
    if origin == "*" or any(character.isspace() or ord(character) < 32 for character in origin):
        raise ConfigError(f"{name} must not contain wildcards, whitespace or control characters.")
    try:
        parts = urlsplit(origin)
        _ = parts.port
    except ValueError:
        raise ConfigError(f"{name} contains an invalid origin.") from None
    allowed_schemes = {"https"} if is_production else {"http", "https"}
    if (
        parts.scheme not in allowed_schemes
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in {"",}
        or parts.query
        or parts.fragment
    ):
        raise ConfigError(
            f"{name} must contain origins only (scheme://host[:port]); https is required in production."
        )


def _feature_flags(source: Mapping[str, str]) -> frozenset[str]:
    raw = _raw(source, "MSOE_FEATURE_FLAGS")
    if raw is None:
        return frozenset()
    flags: set[str] = set()
    for part in raw.split(","):
        flag = part.strip()
        if not flag:
            continue
        if flag not in FEATURE_FLAG_NAMES:
            raise ConfigError("MSOE_FEATURE_FLAGS contains an unknown feature flag.")
        flags.add(flag)
    return frozenset(flags)
