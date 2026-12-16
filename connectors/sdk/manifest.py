"""Production connector capability manifest (tiers 1-3 only)."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Optional


class ManifestError(ValueError):
    """Invalid connector capability manifest."""


PRODUCTION_TIERS = (1, 2, 3)
TIER_NAMES = {
    1: "certified_native",
    2: "universal_api",
    3: "live_read_only_replica",
}
VALID_DATA_CLASSES = ("D0", "D1", "D2", "D3", "D4")
VALID_AUTH_METHODS = (
    "oauth2",
    "api_key",
    "service_account",
    "db_read_only",
    "sftp",
)
FORBIDDEN_TOKENS = ("rpa", "browser_automation", "selenium", "puppeteer", "file_drop", "csv_drop")


@dataclass(frozen=True)
class ConnectorManifest:
    connector_id: str
    version: str
    owner: str
    tier: int
    auth_methods: tuple[str, ...]
    scopes: tuple[str, ...]
    data_classes: tuple[str, ...]
    field_pii_map: Mapping[str, str]
    read_entities: tuple[str, ...]
    write_actions: tuple[str, ...]
    webhook_support: bool
    rate_limits: Mapping[str, Any]
    pagination: bool
    backfill: bool
    test_sandbox: bool
    health_checks: tuple[str, ...]
    known_limitations: tuple[str, ...]
    certification_status: str = "synthetic-test"

    def __post_init__(self) -> None:
        for name in (
            "connector_id",
            "version",
            "owner",
            "certification_status",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ManifestError(f"manifest field {name} must be non-empty")
        if self.tier not in PRODUCTION_TIERS:
            raise ManifestError(
                "production connector manifests support tiers 1-3 only "
                f"(got {self.tier!r}); file-drop is isolated pilot-only"
            )
        if not self.auth_methods:
            raise ManifestError("manifest must declare auth_methods")
        if not self.scopes:
            raise ManifestError("manifest must declare scopes")
        if not self.data_classes:
            raise ManifestError("manifest must declare data_classes")
        for data_class in self.data_classes:
            if data_class not in VALID_DATA_CLASSES:
                raise ManifestError(f"invalid data class: {data_class!r}")
        for method in self.auth_methods:
            if method not in VALID_AUTH_METHODS:
                raise ManifestError(f"unsupported auth method: {method!r}")
        if not self.read_entities:
            raise ManifestError("manifest must declare read_entities")
        if not isinstance(self.field_pii_map, Mapping):
            raise ManifestError("field_pii_map must be a mapping")
        for field, data_class in self.field_pii_map.items():
            if not isinstance(field, str) or not field.strip():
                raise ManifestError("field_pii_map keys must be fields")
            if data_class not in VALID_DATA_CLASSES:
                raise ManifestError(f"invalid field PII class for {field}")
        if self.tier == 3 and self.write_actions:
            raise ManifestError("live read-only replica must not declare write actions")
        lowered = " ".join(
            [
                self.connector_id,
                *self.scopes,
                *self.known_limitations,
                *self.auth_methods,
            ]
        ).lower()
        for token in FORBIDDEN_TOKENS:
            if token in lowered:
                raise ManifestError(
                    f"forbidden connector capability token: {token}"
                )
        if not isinstance(self.rate_limits, Mapping) or not self.rate_limits:
            raise ManifestError("manifest must declare rate_limits")
        if not self.health_checks:
            raise ManifestError("manifest must declare health_checks")
        object.__setattr__(
            self, "field_pii_map", MappingProxyType(dict(self.field_pii_map))
        )
        object.__setattr__(
            self, "rate_limits", MappingProxyType(dict(self.rate_limits))
        )

    @property
    def tier_name(self) -> str:
        return TIER_NAMES[self.tier]

    @property
    def production_eligible(self) -> bool:
        return self.tier in PRODUCTION_TIERS

    def to_dict(self) -> dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "version": self.version,
            "owner": self.owner,
            "tier": self.tier,
            "tier_name": self.tier_name,
            "auth_methods": list(self.auth_methods),
            "scopes": list(self.scopes),
            "data_classes": list(self.data_classes),
            "field_pii_map": dict(self.field_pii_map),
            "read_entities": list(self.read_entities),
            "write_actions": list(self.write_actions),
            "webhook_support": self.webhook_support,
            "rate_limits": dict(self.rate_limits),
            "pagination": self.pagination,
            "backfill": self.backfill,
            "test_sandbox": self.test_sandbox,
            "health_checks": list(self.health_checks),
            "known_limitations": list(self.known_limitations),
            "certification_status": self.certification_status,
        }


def validate_manifest_dict(raw: Mapping[str, Any]) -> ConnectorManifest:
    required = (
        "connector_id",
        "version",
        "owner",
        "tier",
        "auth_methods",
        "scopes",
        "data_classes",
        "field_pii_map",
        "read_entities",
        "write_actions",
        "webhook_support",
        "rate_limits",
        "pagination",
        "backfill",
        "test_sandbox",
        "health_checks",
        "known_limitations",
    )
    missing = [key for key in required if key not in raw]
    if missing:
        raise ManifestError("manifest missing fields: " + ", ".join(missing))
    try:
        return ConnectorManifest(
            connector_id=raw["connector_id"],
            version=raw["version"],
            owner=raw["owner"],
            tier=int(raw["tier"]),
            auth_methods=tuple(raw["auth_methods"]),
            scopes=tuple(raw["scopes"]),
            data_classes=tuple(raw["data_classes"]),
            field_pii_map=dict(raw["field_pii_map"]),
            read_entities=tuple(raw["read_entities"]),
            write_actions=tuple(raw["write_actions"]),
            webhook_support=bool(raw["webhook_support"]),
            rate_limits=dict(raw["rate_limits"]),
            pagination=bool(raw["pagination"]),
            backfill=bool(raw["backfill"]),
            test_sandbox=bool(raw["test_sandbox"]),
            health_checks=tuple(raw["health_checks"]),
            known_limitations=tuple(raw["known_limitations"]),
            certification_status=str(
                raw.get("certification_status", "synthetic-test")
            ),
        )
    except (TypeError, ValueError) as exc:
        if isinstance(exc, ManifestError):
            raise
        raise ManifestError(f"manifest field type error: {exc}") from exc
