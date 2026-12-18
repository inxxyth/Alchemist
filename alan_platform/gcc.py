"""Phase 4 P4.5 GCC expansion contracts.

Country profiles are configurable defaults, not hardcoded UAE assumptions:
each school selects a country profile and may override timezone, school week,
weekend, locale/dialect, curfew, currency and residency region.  Regulator
Policy MCP connectors reference credential environment-variable names only and
fail closed through the existing Policy MCP refusal/cache contract.  Local
partner records are tenant-scoped and never store secret literals or PII.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from domain_engines.knowledge.policy_mcp import (
    PolicyAnswer,
    PolicyAuthError,
    PolicyHttpTransport,
    PolicyMCPClient,
)
from domain_engines.proactive.rhythm import RhythmError, SchoolRhythm
from alan_platform.i18n import (
    direction as locale_direction,
    format_local_datetime,
    resolve_locale,
)
from alan_platform.tenancy import ActorContext, TenantViolation
from gate.audit import AuditLog

_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_SUPPORTED_DIALECTS = (
    "ar",
    "ar-gulf",
    "ar-ae",
    "ar-sa",
    "ar-qa",
    "ar-kw",
    "ar-bh",
    "ar-om",
    "en",
)
_CALENDAR_SYSTEMS = ("gregorian", "hijri_aware")
_DIALECT_LABELS: dict[str, tuple[str, str]] = {
    "ar": ("Modern Standard Arabic", "العربية الفصحى"),
    "ar-gulf": ("Gulf Arabic", "العربية الخليجية"),
    "ar-ae": ("UAE Arabic", "العربية الإماراتية"),
    "ar-sa": ("Saudi Arabic", "العربية السعودية"),
    "ar-qa": ("Qatari Arabic", "العربية القطرية"),
    "ar-kw": ("Kuwaiti Arabic", "العربية الكويتية"),
    "ar-bh": ("Bahraini Arabic", "العربية البحرينية"),
    "ar-om": ("Omani Arabic", "العربية العمانية"),
    "en": ("English", "الإنجليزية"),
}

COUNTRY_PROFILES: dict[str, dict[str, Any]] = {
    "AE": {
        "timezone": "Asia/Dubai",
        "locale": "en",
        "dialect": "ar-ae",
        "calendar": "gregorian",
        "school_days": (0, 1, 2, 3, 4),
        "weekend_days": (5, 6),
        "curfew_start": "20:00",
        "curfew_end": "07:00",
        "currency": "AED",
        "residency_region": "uae-north",
        "data_regions": ("uae-north",),
        "regulator_ids": ("moe-ae",),
    },
    "SA": {
        "timezone": "Asia/Riyadh",
        "locale": "ar",
        "dialect": "ar-sa",
        "calendar": "hijri_aware",
        "school_days": (0, 1, 2, 3, 6),
        "weekend_days": (4, 5),
        "curfew_start": "20:00",
        "curfew_end": "07:00",
        "currency": "SAR",
        "residency_region": "sa-central",
        "data_regions": ("sa-central",),
        "regulator_ids": ("moe-sa",),
    },
    "QA": {
        "timezone": "Asia/Qatar",
        "locale": "ar",
        "dialect": "ar-qa",
        "calendar": "hijri_aware",
        "school_days": (0, 1, 2, 3, 6),
        "weekend_days": (4, 5),
        "curfew_start": "20:00",
        "curfew_end": "07:00",
        "currency": "QAR",
        "residency_region": "qatar-doha",
        "data_regions": ("qatar-doha",),
        "regulator_ids": ("moe-qa",),
    },
    "KW": {
        "timezone": "Asia/Kuwait",
        "locale": "ar",
        "dialect": "ar-kw",
        "calendar": "hijri_aware",
        "school_days": (0, 1, 2, 3, 6),
        "weekend_days": (4, 5),
        "curfew_start": "20:00",
        "curfew_end": "07:00",
        "currency": "KWD",
        "residency_region": "kuwait-kuwait",
        "data_regions": ("kuwait-kuwait",),
        "regulator_ids": ("moe-kw",),
    },
    "BH": {
        "timezone": "Asia/Bahrain",
        "locale": "ar",
        "dialect": "ar-bh",
        "calendar": "hijri_aware",
        "school_days": (0, 1, 2, 3, 6),
        "weekend_days": (4, 5),
        "curfew_start": "20:00",
        "curfew_end": "07:00",
        "currency": "BHD",
        "residency_region": "bahrain-manama",
        "data_regions": ("bahrain-manama",),
        "regulator_ids": ("moe-bh",),
    },
    "OM": {
        "timezone": "Asia/Muscat",
        "locale": "ar",
        "dialect": "ar-om",
        "calendar": "hijri_aware",
        "school_days": (0, 1, 2, 3, 6),
        "weekend_days": (4, 5),
        "curfew_start": "20:00",
        "curfew_end": "07:00",
        "currency": "OMR",
        "residency_region": "oman-muscat",
        "data_regions": ("oman-muscat",),
        "regulator_ids": ("moe-om",),
    },
}

SUPPORTED_COUNTRIES = tuple(sorted(COUNTRY_PROFILES))
REGIONAL_CONFIG_ROLES = ("principal", "group_director", "it_admin")
GROUP_WRITE_ROLES = ("group_director", "it_admin")
REGULATOR_ADMIN_ROLES = ("principal", "it_admin", "group_director", "dpo")
PARTNER_ADMIN_ROLES = ("group_director", "it_admin")


class GccError(ValueError):
    """GCC regional configuration, partner or regulator contract failure."""

    def __init__(self, message: str, *, code: str = "GCC_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        raise GccError("time must be timezone-aware", code="CONFIG_ERROR")
    return ts


def _normalize_dialect(dialect: Optional[str]) -> str:
    if dialect is None:
        return ""
    return str(dialect).strip().lower().replace("_", "-")


def resolve_dialect(dialect: Optional[str]) -> str:
    """Resolve a dialect tag to a supported dialect or explicit fallback."""
    normalized = _normalize_dialect(dialect)
    if not normalized:
        return "ar"
    if normalized in _SUPPORTED_DIALECTS:
        return normalized
    if normalized.startswith("ar"):
        return "ar"
    if normalized.startswith("en"):
        return "en"
    return "ar"


def supported_dialects() -> tuple[str, ...]:
    return _SUPPORTED_DIALECTS


def dialect_profile(dialect: Optional[str]) -> dict[str, Any]:
    resolved = resolve_dialect(dialect)
    label_en, label_ar = _DIALECT_LABELS[resolved]
    base_locale = "ar" if resolved.startswith("ar") else "en"
    return {
        "dialect": resolved,
        "requested": _normalize_dialect(dialect) or None,
        "base_locale": base_locale,
        "locale": resolve_locale(resolved if resolved.startswith("ar") else "en"),
        "direction": locale_direction(base_locale),
        "fallback": base_locale,
        "label_en": label_en,
        "label_ar": label_ar,
        "native_review_required": True,
        "supported_dialects": list(_SUPPORTED_DIALECTS),
    }


def residency_options(country_code: str) -> dict[str, Any]:
    profile = COUNTRY_PROFILES.get(country_code)
    if profile is None:
        raise GccError("unsupported GCC country code", code="INVALID_INPUT")
    return {
        "country_code": country_code,
        "data_regions": tuple(profile["data_regions"]),
        "residency_region": profile["residency_region"],
        "local_inference": (
            "uae-local-gpu-optional-not-provisioned"
            if country_code == "AE"
            else "local-node-pending-procurement"
        ),
        "external_route_requires_pii_scrub": True,
        "external_route_requires_zdr": True,
        "status": "synthetic-not-provisioned",
        "caveat": (
            "Residency options are synthetic deployment contracts; real cloud "
            "regions, DPAs and local GPU nodes remain procurement/legal gates."
        ),
    }


@dataclass(frozen=True)
class RegionalConfig:
    group_id: str
    school_id: str
    country_code: str
    timezone: str
    locale: str
    dialect: str
    calendar: str
    school_days: tuple[int, ...]
    weekend_days: tuple[int, ...]
    curfew_start: str
    curfew_end: str
    currency: str
    residency_region: str
    regulator_ids: tuple[str, ...]
    term_start: Optional[date] = None
    term_end: Optional[date] = None
    updated_by: str = ""
    updated_at: str = ""

    def to_rhythm(self) -> SchoolRhythm:
        return SchoolRhythm(
            group_id=self.group_id,
            school_id=self.school_id,
            timezone=self.timezone,
            school_days=self.school_days,
            term_start=self.term_start,
            term_end=self.term_end,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "school_id": self.school_id,
            "country_code": self.country_code,
            "timezone": self.timezone,
            "locale": self.locale,
            "dialect": self.dialect,
            "calendar": self.calendar,
            "school_days": list(self.school_days),
            "weekend_days": list(self.weekend_days),
            "curfew_start": self.curfew_start,
            "curfew_end": self.curfew_end,
            "currency": self.currency,
            "residency_region": self.residency_region,
            "regulator_ids": list(self.regulator_ids),
            "term_start": self.term_start.isoformat() if self.term_start else None,
            "term_end": self.term_end.isoformat() if self.term_end else None,
            "updated_by": self.updated_by,
            "updated_at": self.updated_at,
        }


def _normalize_days(values: Sequence[int], label: str) -> tuple[int, ...]:
    if isinstance(values, (str, bytes)) or not values:
        raise GccError(f"{label} must be a non-empty sequence", code="INVALID_INPUT")
    days: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 6:
            raise GccError(f"{label} values must be 0-6 (Monday=0)", code="INVALID_INPUT")
        if value in days:
            raise GccError(f"{label} must not contain duplicates", code="INVALID_INPUT")
        days.append(value)
    return tuple(sorted(days))


def _as_optional_date(value: Any, name: str) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise GccError(f"{name} must be an ISO date", code="INVALID_INPUT") from exc
    raise GccError(f"{name} must be an ISO date", code="INVALID_INPUT")


def format_regional_datetime(
    value: datetime | str, config: RegionalConfig
) -> str:
    return format_local_datetime(
        value, locale=config.locale, timezone=config.timezone
    )


class RegionalConfigService:
    """Tenant-scoped per-school GCC regional configuration."""

    def __init__(
        self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._configs: dict[tuple[str, str], RegionalConfig] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        return _aware(now if now is not None else self._clock())

    def _authorize(
        self,
        actor: ActorContext,
        school_id: str,
        roles: Sequence[str],
        action: str,
        ts: datetime,
    ) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*roles):
            raise GccError(
                f"{action} requires an authorised staff role", code="AUTHORIZATION_DENIED"
            )
        if actor.school_id != school_id and not actor.has_role(*GROUP_WRITE_ROLES):
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=school_id,
                payload={"operation": action},
                occurred_at=ts,
            )
            raise TenantViolation(
                "cross-school regional configuration access denied"
            )

    def configure(
        self,
        actor: ActorContext,
        *,
        school_id: str,
        country_code: str,
        timezone: Optional[str] = None,
        locale: Optional[str] = None,
        dialect: Optional[str] = None,
        calendar: Optional[str] = None,
        school_days: Optional[Sequence[int]] = None,
        weekend_days: Optional[Sequence[int]] = None,
        curfew_start: Optional[str] = None,
        curfew_end: Optional[str] = None,
        currency: Optional[str] = None,
        residency_region: Optional[str] = None,
        regulator_ids: Optional[Sequence[str]] = None,
        term_start: Any = None,
        term_end: Any = None,
        now: Optional[datetime] = None,
    ) -> RegionalConfig:
        ts = self._now(now)
        if not school_id.strip():
            raise GccError("school_id is required", code="INVALID_INPUT")
        self._authorize(actor, school_id, REGIONAL_CONFIG_ROLES, "regional configuration", ts)
        profile = COUNTRY_PROFILES.get(country_code)
        if profile is None:
            raise GccError("unsupported GCC country code", code="INVALID_INPUT")
        tz = timezone or profile["timezone"]
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise GccError("unknown timezone", code="INVALID_INPUT") from exc
        loc = resolve_locale(locale if locale is not None else profile["locale"])
        if locale is not None and str(locale).strip().lower() not in ("en", "ar"):
            raise GccError("locale must be en or ar", code="INVALID_INPUT")
        resolved_dialect = resolve_dialect(
            dialect if dialect is not None else profile["dialect"]
        )
        if dialect is not None and _normalize_dialect(dialect) not in _SUPPORTED_DIALECTS:
            raise GccError("unsupported Arabic dialect", code="INVALID_INPUT")
        cal = calendar if calendar is not None else profile["calendar"]
        if cal not in _CALENDAR_SYSTEMS:
            raise GccError("unsupported calendar system", code="INVALID_INPUT")
        days = _normalize_days(
            school_days if school_days is not None else profile["school_days"],
            "school_days",
        )
        weekend = _normalize_days(
            weekend_days if weekend_days is not None else profile["weekend_days"],
            "weekend_days",
        )
        if set(days) & set(weekend):
            raise GccError("school_days and weekend_days must not overlap", code="INVALID_INPUT")
        start = curfew_start if curfew_start is not None else profile["curfew_start"]
        end = curfew_end if curfew_end is not None else profile["curfew_end"]
        if not _TIME_RE.match(str(start)) or not _TIME_RE.match(str(end)) or start == end:
            raise GccError("curfew times must be distinct HH:MM values", code="INVALID_INPUT")
        cur = currency if currency is not None else profile["currency"]
        if not _CURRENCY_RE.match(str(cur)):
            raise GccError("currency must be a three-letter uppercase code", code="INVALID_INPUT")
        region = residency_region or profile["residency_region"]
        if not str(region).strip():
            raise GccError("residency_region is required", code="INVALID_INPUT")
        regulators = tuple(
            str(item).strip()
            for item in (regulator_ids if regulator_ids is not None else profile["regulator_ids"])
            if str(item).strip()
        )
        if not regulators:
            raise GccError("at least one regulator id is required", code="INVALID_INPUT")
        term_start_date = _as_optional_date(term_start, "term_start")
        term_end_date = _as_optional_date(term_end, "term_end")
        if (
            term_start_date is not None
            and term_end_date is not None
            and term_end_date < term_start_date
        ):
            raise GccError("term_end must not be before term_start", code="INVALID_INPUT")
        config = RegionalConfig(
            group_id=actor.group_id,
            school_id=school_id,
            country_code=country_code,
            timezone=tz,
            locale=loc,
            dialect=resolved_dialect,
            calendar=cal,
            school_days=days,
            weekend_days=weekend,
            curfew_start=str(start),
            curfew_end=str(end),
            currency=str(cur),
            residency_region=str(region),
            regulator_ids=regulators,
            term_start=term_start_date,
            term_end=term_end_date,
            updated_by=actor.actor_id,
            updated_at=ts.isoformat(),
        )
        try:
            config.to_rhythm()
        except RhythmError as exc:
            raise GccError(str(exc), code="INVALID_INPUT") from exc
        self._configs[(actor.group_id, school_id)] = config
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="gcc.region_configured",
            subject_id=school_id,
            payload={
                "country_code": country_code,
                "timezone": tz,
                "locale": loc,
                "dialect": resolved_dialect,
                "calendar": cal,
                "residency_region": str(region),
            },
            occurred_at=ts,
        )
        return config

    def config(
        self, actor: ActorContext, *, school_id: str, now: Optional[datetime] = None
    ) -> RegionalConfig:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise GccError("regional configuration requires a staff session", code="AUTHORIZATION_DENIED")
        self._authorize(actor, school_id, REGIONAL_CONFIG_ROLES, "regional configuration read", ts)
        config = self._configs.get((actor.group_id, school_id))
        if config is None:
            raise GccError("regional configuration not found for this school", code="NOT_FOUND")
        return config

    def rhythm(
        self, actor: ActorContext, *, school_id: str, now: Optional[datetime] = None
    ) -> SchoolRhythm:
        config = self.config(actor, school_id=school_id, now=now)
        return config.to_rhythm()

    def export_configs(self) -> list[dict[str, Any]]:
        return [config.to_dict() for _key, config in sorted(self._configs.items())]

    def import_configs(self, rows: Sequence[Mapping[str, Any]]) -> int:
        restored: dict[tuple[str, str], RegionalConfig] = {}
        for raw in rows:
            if not isinstance(raw, Mapping):
                raise GccError("persisted regional config is malformed", code="INVALID_INPUT")
            try:
                config = RegionalConfig(
                    group_id=str(raw["group_id"]),
                    school_id=str(raw["school_id"]),
                    country_code=str(raw["country_code"]),
                    timezone=str(raw["timezone"]),
                    locale=str(raw["locale"]),
                    dialect=str(raw["dialect"]),
                    calendar=str(raw["calendar"]),
                    school_days=tuple(int(day) for day in raw["school_days"]),
                    weekend_days=tuple(int(day) for day in raw["weekend_days"]),
                    curfew_start=str(raw["curfew_start"]),
                    curfew_end=str(raw["curfew_end"]),
                    currency=str(raw["currency"]),
                    residency_region=str(raw["residency_region"]),
                    regulator_ids=tuple(str(item) for item in raw["regulator_ids"]),
                    term_start=_as_optional_date(raw.get("term_start"), "term_start"),
                    term_end=_as_optional_date(raw.get("term_end"), "term_end"),
                    updated_by=str(raw.get("updated_by", "")),
                    updated_at=str(raw.get("updated_at", "")),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise GccError("persisted regional config is invalid", code="INVALID_INPUT") from exc
            restored[(config.group_id, config.school_id)] = config
        self._configs.update(restored)
        return len(restored)


@dataclass(frozen=True)
class RegulatorConnector:
    regulator_id: str
    country_code: str
    display_name: str
    base_url: str
    token_env_name: str
    document_namespaces: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.regulator_id.strip() or not self.display_name.strip():
            raise GccError("regulator_id and display_name are required", code="INVALID_INPUT")
        if self.country_code not in COUNTRY_PROFILES:
            raise GccError("unsupported GCC country code", code="INVALID_INPUT")
        if not isinstance(self.base_url, str) or not self.base_url.startswith("https://"):
            raise GccError("regulator base_url must use https", code="INVALID_INPUT")
        if not isinstance(self.token_env_name, str) or not _ENV_NAME_RE.match(self.token_env_name):
            raise GccError(
                "token_env_name must be an environment variable name, never a secret literal",
                code="INVALID_INPUT",
            )
        namespaces = tuple(str(ns).strip() for ns in self.document_namespaces if str(ns).strip())
        if not namespaces:
            raise GccError("at least one document namespace is required", code="INVALID_INPUT")
        object.__setattr__(self, "document_namespaces", namespaces)


class RegulatorPolicyRouter:
    """Multi-regulator Policy MCP clients with env-name-only credentials."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        credentials: Mapping[str, Callable[[], str]],
        request_json: Optional[Callable[..., Any]] = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._credentials = dict(credentials)
        self._request_json = request_json
        self._clock = clock
        self._connectors: dict[str, RegulatorConnector] = {}
        self._clients: dict[str, PolicyMCPClient] = {}

    def __repr__(self) -> str:
        return f"RegulatorPolicyRouter(regulators={sorted(self._connectors)})"

    def register(
        self,
        actor: ActorContext,
        connector: RegulatorConnector,
        *,
        now: Optional[datetime] = None,
    ) -> RegulatorConnector:
        ts = _aware(now if now is not None else self._clock())
        if actor.actor_type != "staff" or not actor.has_role(*REGULATOR_ADMIN_ROLES):
            raise GccError(
                "regulator connector registration requires an authorised admin role",
                code="AUTHORIZATION_DENIED",
            )
        if not isinstance(connector, RegulatorConnector):
            raise GccError("expected a RegulatorConnector", code="INVALID_INPUT")
        existing = self._connectors.get(connector.regulator_id)
        if existing is not None and existing != connector:
            raise GccError("regulator connector already exists", code="ALREADY_EXISTS")
        self._connectors[connector.regulator_id] = connector
        self._clients.pop(connector.regulator_id, None)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="gcc.regulator_registered",
            subject_id=connector.regulator_id,
            payload={
                "country_code": connector.country_code,
                "base_url": connector.base_url,
                "token_env_name": connector.token_env_name,
                "document_namespaces": list(connector.document_namespaces),
            },
            occurred_at=ts,
        )
        return connector

    def connectors_for_country(
        self, country_code: str
    ) -> tuple[RegulatorConnector, ...]:
        return tuple(
            self._connectors[regulator_id]
            for regulator_id in sorted(self._connectors)
            if self._connectors[regulator_id].country_code == country_code
        )

    def client_for(self, regulator_id: str) -> PolicyMCPClient:
        connector = self._connectors.get(regulator_id)
        if connector is None:
            raise GccError("unknown regulator connector", code="UNKNOWN_REGULATOR")
        cached = self._clients.get(regulator_id)
        if cached is not None:
            return cached
        provider = self._credentials.get(connector.token_env_name)

        def token_provider() -> str:
            if provider is None:
                raise PolicyAuthError(
                    "Policy MCP authentication is not configured for this regulator."
                )
            token = provider()
            if not isinstance(token, str) or not token.strip():
                raise PolicyAuthError(
                    "Policy MCP authentication is not configured for this regulator."
                )
            return token

        transport = PolicyHttpTransport(
            base_url=connector.base_url,
            token_provider=token_provider,
            request_json=self._request_json,
        )
        client = PolicyMCPClient(transport, ttl_seconds=3600, clock=self._clock)
        self._clients[regulator_id] = client
        return client

    def answer(
        self,
        regulator_id: str,
        document_id: str,
        clause_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> PolicyAnswer:
        return self.client_for(regulator_id).answer(document_id, clause_id, now=now)


class PartnerDirectory:
    """Tenant-scoped local GCC partner register without secret/PII literals."""

    def __init__(
        self, *, audit: AuditLog, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._partners: dict[tuple[str, str], dict[str, Any]] = {}

    def register(
        self,
        actor: ActorContext,
        *,
        partner_id: str,
        name: str,
        country_code: str,
        capabilities: Sequence[str],
        contact_env_name: str,
        dpa_signed: bool,
        residency_attested: bool,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = _aware(now if now is not None else self._clock())
        if actor.actor_type != "staff" or not actor.has_role(*PARTNER_ADMIN_ROLES):
            raise GccError(
                "partner registration requires a group director or IT admin role",
                code="AUTHORIZATION_DENIED",
            )
        if not partner_id.strip() or not name.strip():
            raise GccError("partner_id and name are required", code="INVALID_INPUT")
        if country_code not in COUNTRY_PROFILES:
            raise GccError("unsupported GCC country code", code="INVALID_INPUT")
        caps = tuple(str(item).strip() for item in capabilities if str(item).strip())
        if not caps:
            raise GccError("at least one capability is required", code="INVALID_INPUT")
        if not isinstance(contact_env_name, str) or not _ENV_NAME_RE.match(contact_env_name):
            raise GccError(
                "contact_env_name must be an environment variable name, never a secret literal",
                code="INVALID_INPUT",
            )
        for flag in (dpa_signed, residency_attested):
            if not isinstance(flag, bool):
                raise GccError("partner attestations must be booleans", code="INVALID_INPUT")
        key = (actor.group_id, partner_id.strip())
        if key in self._partners:
            raise GccError("partner already registered", code="ALREADY_EXISTS")
        status = "verified" if dpa_signed and residency_attested else "pending"
        record = {
            "partner_id": partner_id.strip(),
            "group_id": actor.group_id,
            "name": name.strip(),
            "country_code": country_code,
            "capabilities": caps,
            "contact_env_name": contact_env_name,
            "dpa_signed": dpa_signed,
            "residency_attested": residency_attested,
            "status": status,
            "registered_by": actor.actor_id,
            "registered_at": ts.isoformat(),
        }
        self._partners[key] = record
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="gcc.partner_registered",
            subject_id=record["partner_id"],
            payload={
                "country_code": country_code,
                "status": status,
                "dpa_signed": dpa_signed,
                "residency_attested": residency_attested,
                "contact_env_name": contact_env_name,
            },
            occurred_at=ts,
        )
        return dict(record)

    def partners(
        self,
        actor: ActorContext,
        *,
        country_code: Optional[str] = None,
        verified_only: bool = False,
    ) -> tuple[dict[str, Any], ...]:
        return tuple(
            dict(record)
            for (group_id, _partner_id), record in sorted(self._partners.items())
            if group_id == actor.group_id
            and (country_code is None or record["country_code"] == country_code)
            and (not verified_only or record["status"] == "verified")
        )
