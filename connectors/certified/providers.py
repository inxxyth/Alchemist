"""Production Tier-1 certified-native connector adapters (fake-server tested).

Providers are defined by profiles (manifest + endpoint mapping).  Credentials
are resolved from environment variable *names* at request time; when a variable
is missing the adapter fails closed before any transport call.  Writes are
inherited from ConnectorAdapter and always blocked through the Gate boundary.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from connectors.sdk.adapter import ConnectorAdapter, ConnectorError, rows_for
from connectors.sdk.http_client import (
    BearerAuth,
    HeaderAuth,
    HttpClientError,
    SdkHttpClient,
    Transport,
    UrllibTransport,
)
from connectors.sdk.manifest import ConnectorManifest, ManifestError

_ENV_NAME_MAX = 80


class ConnectorConfigError(ConnectorError):
    def __init__(self, message: str, *, code: str = "CONNECTOR_CONFIG_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _env_name(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{label} must be an environment variable name")
    cleaned = value.strip()
    if (
        len(cleaned) > _ENV_NAME_MAX
        or cleaned.startswith(("sk-", "Bearer ", "eyJ"))
        or any(ch in cleaned for ch in " \t\n=:/")
    ):
        raise ManifestError(f"{label} must reference an env name, never a secret")
    return cleaned


@dataclass(frozen=True)
class ProviderProfile:
    connector_id: str
    display_name: str
    provider_key: str
    version: str
    base_url_env: str
    token_env: str
    auth_style: str
    read_entities: tuple[str, ...]
    entity_paths: Mapping[str, str]
    field_pii_map: Mapping[str, str]
    scopes: tuple[str, ...]
    data_classes: tuple[str, ...]
    items_key: str = "items"
    next_key: str = "next_cursor"
    health_path: str = "/health"

    def __post_init__(self) -> None:
        _env_name(self.base_url_env, "base_url_env")
        _env_name(self.token_env, "token_env")
        if self.auth_style not in ("bearer", "x-api-key"):
            raise ManifestError("auth_style must be bearer or x-api-key")
        if not self.read_entities or not self.entity_paths:
            raise ManifestError("provider needs read entities and paths")
        for entity in self.read_entities:
            if entity not in self.entity_paths:
                raise ManifestError(f"entity path missing for {entity}")
        object.__setattr__(self, "entity_paths", dict(self.entity_paths))
        object.__setattr__(self, "field_pii_map", dict(self.field_pii_map))

    def manifest(self) -> ConnectorManifest:
        return ConnectorManifest(
            connector_id=self.connector_id,
            version=self.version,
            owner="Alan connectors",
            tier=1,
            auth_methods=("oauth2",) if self.auth_style == "bearer" else ("api_key",),
            scopes=self.scopes,
            data_classes=self.data_classes,
            field_pii_map=self.field_pii_map,
            read_entities=self.read_entities,
            write_actions=(),
            webhook_support=False,
            rate_limits={"requests_per_minute": 60, "strategy": "bounded_retry"},
            pagination=True,
            backfill=True,
            test_sandbox=True,
            health_checks=("endpoint_reachable", "auth_configured"),
            known_limitations=(
                "Requires a live school account and vendor sandbox verification before production certification.",
            ),
            certification_status="sandbox-contract",
        )


PROVIDER_PROFILES: dict[str, ProviderProfile] = {
    "isams": ProviderProfile(
        connector_id="isams",
        display_name="iSAMS",
        provider_key="isams",
        version="1.0.0",
        base_url_env="MSOE_CONNECTOR_ISAMS_BASE_URL",
        token_env="MSOE_CONNECTOR_ISAMS_TOKEN",
        auth_style="bearer",
        read_entities=("students", "attendance", "timetable"),
        entity_paths={
            "students": "/api/v1/students",
            "attendance": "/api/v1/attendance",
            "timetable": "/api/v1/timetable",
        },
        field_pii_map={
            "student_id": "D3",
            "first_name": "D3",
            "last_name": "D3",
            "guardian_email": "D3",
            "attendance_status": "D2",
        },
        scopes=("students:read", "attendance:read", "timetable:read"),
        data_classes=("D1", "D2", "D3"),
    ),
    "managebac": ProviderProfile(
        connector_id="managebac",
        display_name="ManageBac / Faria",
        provider_key="managebac",
        version="1.0.0",
        base_url_env="MSOE_CONNECTOR_MANAGEBAC_BASE_URL",
        token_env="MSOE_CONNECTOR_MANAGEBAC_TOKEN",
        auth_style="bearer",
        read_entities=("students", "classes", "assessments"),
        entity_paths={
            "students": "/api/v1/students",
            "classes": "/api/v1/classes",
            "assessments": "/api/v1/assessments",
        },
        field_pii_map={
            "student_id": "D3",
            "full_name": "D3",
            "class_id": "D1",
            "assessment_score": "D2",
        },
        scopes=("students:read", "classes:read", "assessment:read"),
        data_classes=("D1", "D2", "D3"),
    ),
    "microsoft365": ProviderProfile(
        connector_id="microsoft365",
        display_name="Microsoft 365 Education",
        provider_key="microsoft365",
        version="1.0.0",
        base_url_env="MSOE_CONNECTOR_M365_BASE_URL",
        token_env="MSOE_CONNECTOR_M365_TOKEN",
        auth_style="bearer",
        read_entities=("users", "classes", "calendar"),
        entity_paths={
            "users": "/v1.0/users",
            "classes": "/v1.0/education/classes",
            "calendar": "/v1.0/education/me/calendar",
        },
        field_pii_map={
            "user_id": "D3",
            "mail": "D3",
            "display_name": "D3",
            "class_id": "D1",
        },
        scopes=("User.Read.All", "EduRoster.Read.All", "Calendars.Read"),
        data_classes=("D1", "D2", "D3"),
    ),
    "google_workspace": ProviderProfile(
        connector_id="google_workspace",
        display_name="Google Workspace for Education",
        provider_key="google_workspace",
        version="1.0.0",
        base_url_env="MSOE_CONNECTOR_GOOGLE_BASE_URL",
        token_env="MSOE_CONNECTOR_GOOGLE_TOKEN",
        auth_style="bearer",
        read_entities=("users", "courses", "roster"),
        entity_paths={
            "users": "/admin/directory/v1/users",
            "courses": "/classroom/v1/courses",
            "roster": "/classroom/v1/courses/roster",
        },
        field_pii_map={
            "user_id": "D3",
            "primary_email": "D3",
            "full_name": "D3",
            "course_id": "D1",
        },
        scopes=("admin.directory.user.readonly", "classroom.rosters.readonly"),
        data_classes=("D1", "D2", "D3"),
    ),
}


class CertifiedProviderAdapter(ConnectorAdapter):
    """Tier-1 adapter for a priority provider, driven by injectable transport.

    The adapter never stores a secret value in attributes that appear in repr,
    health output or error text.  Credentials are read lazily from ``env`` using
    the profile's env names for each call, so rotation and revocation take
    effect without restarting the process.
    """

    def __init__(
        self,
        profile: ProviderProfile,
        *,
        env: Mapping[str, str],
        transport: Optional[Transport] = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        backoff_base: float = 0.2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(profile, ProviderProfile):
            raise ManifestError("profile must be a ProviderProfile")
        if timeout <= 0 or max_retries < 0:
            raise ConnectorConfigError("timeout and retry settings are invalid", code="CONFIG_ERROR")
        self.profile = profile
        self.manifest = profile.manifest()
        self._env = dict(env)
        self._transport = transport if transport is not None else UrllibTransport()
        self._timeout = float(timeout)
        self._max_retries = int(max_retries)
        self._backoff_base = float(backoff_base)
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"CertifiedProviderAdapter(connector_id={self.profile.connector_id!r})"

    def _base_url(self) -> str:
        value = self._env.get(self.profile.base_url_env, "").strip()
        if not value:
            raise ConnectorConfigError(
                f"{self.profile.display_name} base URL is not configured ({self.profile.base_url_env}).",
                code="CONNECTOR_NOT_CONFIGURED",
            )
        if not value.startswith("https://") and not value.startswith("http://127.0.0.1"):
            raise ConnectorConfigError(
                f"{self.profile.display_name} base URL must use https.",
                code="CONNECTOR_CONFIG_INVALID",
            )
        return value.rstrip("/")

    def _token(self) -> str:
        value = self._env.get(self.profile.token_env, "").strip()
        if not value:
            raise ConnectorConfigError(
                f"{self.profile.display_name} credentials are not configured ({self.profile.token_env}).",
                code="CONNECTOR_AUTH_NOT_CONFIGURED",
            )
        return value

    def _client(self, *, require_auth: bool = True) -> SdkHttpClient:
        base_url = self._base_url()
        auth: Optional[BearerAuth | HeaderAuth] = None
        if require_auth:
            token = self._token()
            auth = (
                BearerAuth(token=token)
                if self.profile.auth_style == "bearer"
                else HeaderAuth(header_name="x-api-key", secret=token)
            )
        return SdkHttpClient(
            transport=self._transport,
            base_url=base_url,
            auth=auth,
            timeout=self._timeout,
            max_retries=self._max_retries,
            backoff_base=self._backoff_base,
            sleep=self._sleep,
            default_headers={"user-agent": "alan-connector/1.0"},
        )

    def health(self) -> Mapping[str, Any]:
        try:
            client = self._client()
            payload = client.request_json("GET", self.profile.health_path)
            status = "healthy"
            if isinstance(payload, Mapping):
                status = str(payload.get("status", "healthy"))
        except ConnectorConfigError as exc:
            return {
                "status": "not-configured",
                "connector_id": self.manifest.connector_id,
                "tier": 1,
                "code": exc.code,
            }
        except (HttpClientError, ConnectorError) as exc:
            return {
                "status": "unhealthy",
                "connector_id": self.manifest.connector_id,
                "tier": 1,
                "code": getattr(exc, "code", "CONNECTOR_ERROR"),
            }
        except Exception as exc:  # health never raises and never prints secrets
            return {
                "status": "unhealthy",
                "connector_id": self.manifest.connector_id,
                "tier": 1,
                "code": type(exc).__name__,
            }
        return {
            "status": status,
            "connector_id": self.manifest.connector_id,
            "tier": 1,
        }

    def read(
        self,
        *,
        entity: str,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> tuple[Mapping[str, Any], ...]:
        self._check_entity(entity)
        path = self.profile.entity_paths[entity]
        client = self._client()
        try:
            if self.manifest.pagination:
                raw_rows = client.paginate(
                    path,
                    items_key=self.profile.items_key,
                    next_key=self.profile.next_key,
                    params={"since": since, "limit": limit} if since else {"limit": limit},
                    # Bounded reads must stop once ``limit`` rows are collected
                    # instead of walking the whole dataset into max_pages.
                    # With ``since`` the server may filter less than requested,
                    # so keep the full-scan bound there.
                    max_items=None if since else max(1, int(limit)),
                )
            else:
                payload = client.request_json(
                    "GET",
                    path,
                    params={"since": since, "limit": limit} if since else {"limit": limit},
                )
                if isinstance(payload, Mapping):
                    candidate = payload.get(self.profile.items_key, payload.get("data"))
                else:
                    candidate = payload
                if not isinstance(candidate, list):
                    raise HttpClientError(
                        "connector response missing row list", code="INVALID_RESPONSE"
                    )
                raw_rows = tuple(candidate)
        except ConnectorConfigError:
            raise
        except HttpClientError as exc:
            raise ConnectorError(
                f"{self.profile.display_name} read failed for {entity} ({exc.code})."
            ) from exc
        rows = [dict(row) for row in raw_rows if isinstance(row, Mapping)]
        return rows_for(rows, since=since, limit=limit)


def build_provider_adapter(
    provider_key: str,
    *,
    env: Mapping[str, str],
    transport: Optional[Transport] = None,
    timeout: float = 10.0,
    max_retries: int = 3,
    backoff_base: float = 0.2,
    sleep: Callable[[float], None] = time.sleep,
) -> CertifiedProviderAdapter:
    profile = PROVIDER_PROFILES.get(provider_key)
    if profile is None:
        raise ConnectorConfigError(
            f"Unknown connector provider {provider_key!r}.", code="CONNECTOR_UNKNOWN"
        )
    return CertifiedProviderAdapter(
        profile,
        env=env,
        transport=transport,
        timeout=timeout,
        max_retries=max_retries,
        backoff_base=backoff_base,
        sleep=sleep,
    )
