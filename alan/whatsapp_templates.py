"""Tenant-scoped WhatsApp template registry with approval-state validation.

Meta refuses business-initiated WhatsApp messages unless the template is
APPROVED for the sending WhatsApp Business Account.  Before this module the
attendance ladder synthesised a name (``attendance_<stage>_v1``) and nothing
checked whether the template existed, matched the tenant, or was still
approved.  Staging and dispatch now resolve through :func:`lookup`.

Model
-----
One record is keyed by ``(school_id, stage, kind, language)`` and carries
``{name, language, status, variables}``.  ``status`` is one of ``APPROVED``,
``PENDING`` or ``REJECTED``.  ``variables`` is the fixed, ordered tuple of
allowlisted placeholders the template body expects.  ``kind`` is
``"attendance"`` (one student) or ``"family"`` (consolidated siblings).

Resolution never pattern-matches a name, stage, language or tenant prefix.
With an explicit source (the production configuration) the registry is an
allowlist: a key either has a declared record or it does not.  The built-in
pack is a declared record set, not a pattern; see below for why it is the
instance default in development.

Declarative source
------------------
1. ``MSOE_WHATSAPP_TEMPLATES_JSON`` (inline JSON) or
   ``MSOE_WHATSAPP_TEMPLATES_FILE`` (path).  Shape::

       {"templates": [
           {"school_id": "school-a", "stage": "DAY_1_NOTICE",
            "kind": "attendance", "language": "en",
            "name": "attendance_day1notice_v1", "status": "APPROVED",
            "variables": ["student_ref", "stage", "effective_days", "date"]}
       ]}

   A bare list is also accepted.  When either variable is set the source is
   authoritative: a school absent from it has **no** template and staging /
   dispatch fail closed.  This is the production configuration.
2. Otherwise the additive in-module UAE pack (English and Arabic, every
   attendance ladder stage) is the instance default.  Those records are an
   explicit catalogue for the default single-tenant/demo deployment, not a
   wildcard: the pack has no name or tenant patterns.  A deployment that
   needs tenant isolation sets the JSON/file source above, at which point an
   unlisted tenant is refused.  Setting
   ``MSOE_WHATSAPP_TEMPLATES_STRICT_TENANTS=1`` enforces the same allowlist
   against the pack: only ``MSOE_WHATSAPP_DEFAULT_TENANT`` (default
   ``"default"``) resolves; every other tenant is refused.  This keeps the
   existing demo/test tenants working in development while making production
   strict with either switch.

Fail closed
-----------
No APPROVED record means no staging and no send.  There is no free-text
downgrade for a template-required send; plain text is still used only when the
caller staged **no** template at all (``mode=text``, or ``auto`` with no
``provider_template``).  An approved template is never silently downgraded.

Variables
---------
Only :data:`ALLOWED_VARIABLES` may appear in a template body.  Student identity
is an opaque tenant-scoped hash (:func:`opaque_student_ref`), never a name,
phone, e-mail or free text.  :func:`build_variables` rejects any fact key that
is not allowlisted (for example ``student_name``) and any value that looks like
PII.  The message body keeps its existing :mod:`pii_guard` scrub; template
variables never carry the body.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Optional

import attendance_policy

REGISTRY_JSON_ENV = "MSOE_WHATSAPP_TEMPLATES_JSON"
REGISTRY_FILE_ENV = "MSOE_WHATSAPP_TEMPLATES_FILE"
STRICT_TENANTS_ENV = "MSOE_WHATSAPP_TEMPLATES_STRICT_TENANTS"
DEFAULT_TENANT_ENV = "MSOE_WHATSAPP_DEFAULT_TENANT"

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "ar")
KINDS: tuple[str, ...] = ("attendance", "family")
STATUSES: tuple[str, ...] = ("APPROVED", "PENDING", "REJECTED")

#: Lateness is a separate notice family in ``attendance_comms``; it is not in
#: ``attendance_policy.STAGE_ORDER`` but is still a real ladder step.
LATE_PATTERN_STAGE = "LATE_PATTERN_NOTICE"

KNOWN_STAGES: tuple[str, ...] = tuple(
    dict.fromkeys(
        [stage for stage in attendance_policy.STAGE_ORDER
         if stage != attendance_policy.STAGE_NONE]
        + [attendance_policy.STAGE_SEN_SUPPORT_REVIEW, LATE_PATTERN_STAGE]
    )
)

#: The only placeholder names a template may declare or receive.  Anything
#: else (notably ``student_name``) is refused rather than passed to Meta.
ALLOWED_VARIABLES: frozenset[str] = frozenset({
    "student_ref",
    "student_refs",
    "stage",
    "date",
    "effective_days",
    "late_count",
    "window_start",
    "window_end",
})

MAX_VARIABLE_CHARS = 1024

#: Shapes that must never travel inside a template variable.  A 10-character
#: opaque ref cannot reach eleven digits, so the phone test is safe.
_PII_SHAPE = re.compile(
    r"@|https?://|[\r\n]|\+\d{8,}|\b\d{11,}\b",
    re.IGNORECASE,
)
_NAME_PATTERN = re.compile(r"^[a-z0-9_]{1,512}$")

#: Sentinel school id for the in-module instance pack.  It is not a wildcard
#: query value; :func:`lookup` rewrites the returned record's ``school_id`` to
#: the caller's tenant so nothing downstream sees an unscoped template.
_INSTANCE_SCOPE = ""

_NO_TEMPLATE_NEXT_STEP = (
    "Nothing was staged or sent. Ask the WhatsApp administrator to approve a "
    "template in Meta Business Manager, then record it as APPROVED in "
    f"{REGISTRY_JSON_ENV} (or point {REGISTRY_FILE_ENV} at the registry "
    "file) and retry."
)


class TemplateRegistryError(ValueError):
    """Base class for registry refusals; ``code`` is stable for tests/API."""

    def __init__(self, code: str, message: str, **detail: Any):
        self.code = code
        self.message = message
        self.detail = detail
        super().__init__(f"{code}: {message}")


class TemplateConfigError(TemplateRegistryError):
    """The declarative source is malformed; fail closed rather than guess."""


class TemplateVariableError(TemplateRegistryError):
    """A template variable is missing, not allowlisted, or looks like PII."""


class TemplateNotApproved(TemplateRegistryError):
    """No APPROVED template for this tenant/stage/language, or a mismatch."""


@dataclass(frozen=True)
class TemplateRecord:
    school_id: str
    stage: str
    kind: str
    language: str
    name: str
    status: str
    variables: tuple[str, ...]
    source: str = "builtin"

    @property
    def approved(self) -> bool:
        return self.status == "APPROVED"


@dataclass(frozen=True)
class TemplateLookup:
    """Typed result of :func:`lookup`; never raises for a simple miss."""

    school_id: str
    stage: str
    kind: str
    language: str
    record: Optional[TemplateRecord]
    code: str
    detail: str

    @property
    def found(self) -> bool:
        return self.record is not None

    @property
    def approved(self) -> bool:
        return self.record is not None and self.record.status == "APPROVED"


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

def _tenant(value: Any) -> str:
    return str(value or "").strip()[:64]


def _stage(value: Any) -> str:
    return str(value or "").strip().upper()


def _language(value: Any) -> str:
    return str(value or "").strip().lower()


def _kind(value: Any) -> str:
    return str(value or "attendance").strip().lower()


def _source_value() -> Optional[str]:
    inline = str(os.environ.get(REGISTRY_JSON_ENV) or "").strip()
    if inline:
        return inline
    path = str(os.environ.get(REGISTRY_FILE_ENV) or "").strip()
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise TemplateConfigError(
            "WHATSAPP_TEMPLATE_CONFIG_UNREADABLE",
            f"{REGISTRY_FILE_ENV} points at {path!r}, which could not be read "
            f"({type(exc).__name__}). No template can be resolved, so nothing "
            "is staged or sent.",
            path=path,
        ) from exc


def _parse_config(raw: str) -> tuple[TemplateRecord, ...]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TemplateConfigError(
            "WHATSAPP_TEMPLATE_CONFIG_INVALID",
            f"The WhatsApp template registry is not valid JSON ({exc.msg} at "
            f"character {exc.pos}). Nothing is staged or sent until it is "
            "fixed.",
        ) from exc
    entries = payload.get("templates") if isinstance(payload, Mapping) else payload
    if not isinstance(entries, list):
        raise TemplateConfigError(
            "WHATSAPP_TEMPLATE_CONFIG_INVALID",
            "The WhatsApp template registry must be a list of template "
            'objects, or an object with a "templates" list.',
        )
    records: list[TemplateRecord] = []
    seen: set[tuple[str, str, str, str]] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} is not an object.",
            )
        school_id = _tenant(entry.get("school_id"))
        stage = _stage(entry.get("stage"))
        kind = _kind(entry.get("kind"))
        language = _language(entry.get("language"))
        name = str(entry.get("name") or "").strip().lower()
        status = str(entry.get("status") or "").strip().upper()
        variables_raw = entry.get("variables")
        if not school_id:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} has no school_id. A tenant is "
                "required; there is no wildcard tenant.",
            )
        if stage not in KNOWN_STAGES:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} has unknown stage {stage!r}; "
                f"expected one of {list(KNOWN_STAGES)}.",
            )
        if kind not in KINDS:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} has unknown kind {kind!r}; expected "
                f"one of {list(KINDS)}.",
            )
        if language not in SUPPORTED_LANGUAGES:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} has unsupported language "
                f"{language!r}; expected one of {list(SUPPORTED_LANGUAGES)}.",
            )
        if not _NAME_PATTERN.match(name):
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} has invalid Meta template name "
                f"{name!r}; expected lowercase letters, digits and underscores.",
            )
        if status not in STATUSES:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} has invalid status {status!r}; "
                f"expected one of {list(STATUSES)}.",
            )
        if not isinstance(variables_raw, list) or not variables_raw:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} must declare a non-empty variables "
                "list of allowlisted placeholders.",
            )
        variables = tuple(str(value).strip() for value in variables_raw)
        invalid = [value for value in variables
                   if value not in ALLOWED_VARIABLES]
        if invalid:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} declares placeholders {invalid} that "
                f"are not allowlisted; allowed: {sorted(ALLOWED_VARIABLES)}.",
            )
        if len(set(variables)) != len(variables):
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} repeats a placeholder: {variables}.",
            )
        key = (school_id, stage, kind, language)
        if key in seen:
            raise TemplateConfigError(
                "WHATSAPP_TEMPLATE_CONFIG_INVALID",
                f"Template entry {index} duplicates {key}; keep one record per "
                "tenant/stage/kind/language.",
            )
        seen.add(key)
        records.append(TemplateRecord(
            school_id=school_id,
            stage=stage,
            kind=kind,
            language=language,
            name=name,
            status=status,
            variables=variables,
            source="config",
        ))
    return tuple(records)


def configured_records() -> Optional[tuple[TemplateRecord, ...]]:
    """Parsed declarative source, or ``None`` when the built-in pack applies."""
    raw = _source_value()
    if raw is None:
        return None
    return _parse_config(raw)


def _strict_tenants() -> bool:
    value = str(os.environ.get(STRICT_TENANTS_ENV, "")).strip().lower()
    return value in {"1", "true", "on", "yes"}


def _default_tenant() -> str:
    return str(os.environ.get(DEFAULT_TENANT_ENV) or "default").strip()[:64]


# ---------------------------------------------------------------------------
# Built-in UAE pack
# ---------------------------------------------------------------------------

def _stage_token(stage: str) -> str:
    return stage.lower().replace("stage_", "").replace("_", "")


def stage_template_name(stage: str, *, family: bool = False) -> str:
    """The declared Meta name for a ladder step (no registry lookup)."""
    prefix = "attendance_family_" if family else "attendance_"
    return f"{prefix}{_stage_token(_stage(stage))}_v1"


def _builtin_records() -> tuple[TemplateRecord, ...]:
    records: list[TemplateRecord] = []
    for stage in KNOWN_STAGES:
        individual_variables = (
            ("student_ref", "stage", "late_count", "date")
            if stage == LATE_PATTERN_STAGE
            else ("student_ref", "stage", "effective_days", "date")
        )
        family_variables = ("student_refs", "stage", "effective_days", "date")
        for language in SUPPORTED_LANGUAGES:
            records.append(TemplateRecord(
                school_id=_INSTANCE_SCOPE,
                stage=stage,
                kind="attendance",
                language=language,
                name=stage_template_name(stage),
                status="APPROVED",
                variables=individual_variables,
                source="builtin",
            ))
            records.append(TemplateRecord(
                school_id=_INSTANCE_SCOPE,
                stage=stage,
                kind="family",
                language=language,
                name=stage_template_name(stage, family=True),
                status="APPROVED",
                variables=family_variables,
                source="builtin",
            ))
    return tuple(records)


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------

def _missing(school_id: str, stage: str, kind: str, language: str,
             code: str, detail: str) -> TemplateLookup:
    return TemplateLookup(
        school_id=school_id,
        stage=stage,
        kind=kind,
        language=language,
        record=None,
        code=code,
        detail=detail,
    )


def lookup(school_id: Any, stage: Any, language: Any, *,
           kind: str = "attendance") -> TemplateLookup:
    """Resolve one template record for ``(tenant, stage, kind, language)``.

    Unknown tenant/stage/language returns a typed result with no record; it
    never falls back to another tenant, stage, language or a name pattern.
    """
    sid = _tenant(school_id)
    stage_norm = _stage(stage)
    language_norm = _language(language)
    kind_norm = _kind(kind)

    if not sid:
        return _missing(sid, stage_norm, kind_norm, language_norm,
                        "TENANT_REQUIRED",
                        "A school is required to resolve a WhatsApp template.")
    if kind_norm not in KINDS:
        return _missing(sid, stage_norm, kind_norm, language_norm,
                        "KIND_UNKNOWN",
                        f"Unknown template kind {kind!r}; expected one of "
                        f"{list(KINDS)}.")
    if language_norm not in SUPPORTED_LANGUAGES:
        return _missing(sid, stage_norm, kind_norm, language_norm,
                        "LANGUAGE_UNSUPPORTED",
                        f"No WhatsApp template is registered for language "
                        f"{language!r}; supported: {list(SUPPORTED_LANGUAGES)}.")
    if stage_norm not in KNOWN_STAGES:
        return _missing(sid, stage_norm, kind_norm, language_norm,
                        "STAGE_UNKNOWN",
                        f"No WhatsApp template is registered for stage "
                        f"{stage!r}.")

    records = configured_records()
    if records is None:
        if _strict_tenants() and sid != _default_tenant():
            return _missing(
                sid, stage_norm, kind_norm, language_norm,
                "TENANT_UNKNOWN",
                f"No WhatsApp templates are registered for school {sid!r}. "
                f"{STRICT_TENANTS_ENV} is on, so only "
                f"{_default_tenant()!r} may use the built-in pack; there is no "
                "wildcard tenant.",
            )
        # Instance default pack.  Records are rewritten to the caller's tenant
        # on return, so the result is always tenant-scoped.
        candidates = [record for record in _builtin_records()
                      if record.stage == stage_norm
                      and record.kind == kind_norm
                      and record.language == language_norm]
    else:
        candidates = [record for record in records
                      if record.school_id == sid
                      and record.stage == stage_norm
                      and record.kind == kind_norm
                      and record.language == language_norm]

    if not candidates:
        if records is not None:
            tenant_records = [record for record in records
                              if record.school_id == sid]
            if not tenant_records:
                return _missing(
                    sid, stage_norm, kind_norm, language_norm,
                    "TENANT_UNKNOWN",
                    f"No WhatsApp templates are registered for school {sid!r}. "
                    "Unlisted tenants are refused; there is no wildcard "
                    "tenant.",
                )
            if not any(record.stage == stage_norm and record.kind == kind_norm
                       for record in tenant_records):
                return _missing(
                    sid, stage_norm, kind_norm, language_norm,
                    "STAGE_UNKNOWN",
                    f"School {sid!r} has no {kind_norm} template for stage "
                    f"{stage_norm!r}.",
                )
            return _missing(
                sid, stage_norm, kind_norm, language_norm,
                "LANGUAGE_UNSUPPORTED",
                f"School {sid!r} has no {kind_norm} template for stage "
                f"{stage_norm!r} in language {language_norm!r}.",
            )
        return _missing(
            sid, stage_norm, kind_norm, language_norm,
            "STAGE_UNKNOWN",
            f"No {kind_norm} template is declared for stage {stage_norm!r} in "
            f"language {language_norm!r}.",
        )

    record = replace(candidates[0], school_id=sid)
    if record.status == "APPROVED":
        return TemplateLookup(
            school_id=sid,
            stage=stage_norm,
            kind=kind_norm,
            language=language_norm,
            record=record,
            code="OK",
            detail=(
                f"Template {record.name!r} is APPROVED for school {sid!r}."
            ),
        )
    code = ("TEMPLATE_PENDING" if record.status == "PENDING"
            else "TEMPLATE_REJECTED")
    return TemplateLookup(
        school_id=sid,
        stage=stage_norm,
        kind=kind_norm,
        language=language_norm,
        record=record,
        code=code,
        detail=(
            f"Template {record.name!r} is {record.status} for school {sid!r}; "
            "only an APPROVED template may be staged or sent."
        ),
    )


def require_approved(school_id: Any, stage: Any, language: Any, *,
                     kind: str = "attendance") -> TemplateRecord:
    """Return the APPROVED record or raise a plain-English typed refusal."""
    result = lookup(school_id, stage, language, kind=kind)
    if result.approved:
        return result.record  # type: ignore[return-value]
    reason = result.detail or "No APPROVED template was found."
    raise TemplateNotApproved(
        "WHATSAPP_TEMPLATE_NOT_APPROVED",
        f"{reason} {_NO_TEMPLATE_NEXT_STEP}",
        registry_code=result.code,
        school_id=result.school_id,
        stage=result.stage,
        kind=result.kind,
        language=result.language,
    )


# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------

def opaque_student_ref(school_id: Any, student_id: Any) -> str:
    """A deterministic, tenant-scoped opaque reference (never a name)."""
    sid = _tenant(school_id)
    try:
        numeric = int(student_id)
    except (TypeError, ValueError):
        numeric = str(student_id or "").strip()
    raw = f"{sid}|{numeric}".encode("utf-8", "replace")
    return "STU-" + hashlib.sha256(raw).hexdigest()[:10].upper()


def _check_variable_value(placeholder: str, value: Any) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        raise TemplateVariableError(
            "WHATSAPP_TEMPLATE_VARIABLE_MISSING",
            f"Template {placeholder!r} has no value; nothing was staged or "
            "sent.",
            placeholder=placeholder,
        )
    if len(text) > MAX_VARIABLE_CHARS:
        raise TemplateVariableError(
            "WHATSAPP_TEMPLATE_VARIABLE_TOO_LONG",
            f"Template variable {placeholder!r} is longer than "
            f"{MAX_VARIABLE_CHARS} characters; nothing was staged or sent.",
            placeholder=placeholder,
        )
    if _PII_SHAPE.search(text):
        raise TemplateVariableError(
            "WHATSAPP_TEMPLATE_VARIABLE_PII",
            f"Template variable {placeholder!r} looks like PII (e-mail, "
            "phone, URL or multi-line text). Use an opaque reference; "
            "nothing was staged or sent.",
            placeholder=placeholder,
        )
    return text


def build_variables(record: TemplateRecord,
                    facts: Mapping[str, Any]) -> tuple[str, ...]:
    """Build the ordered values for ``record`` from allowlisted facts only.

    ``facts`` keys outside :data:`ALLOWED_VARIABLES` are refused.  This is what
    stops a caller from passing ``student_name`` (or any other free text) to
    Meta.  Every declared placeholder must be present and must not look like
    an e-mail, URL, phone number or multi-line text.
    """
    unknown = sorted({str(key) for key in facts}
                     - set(ALLOWED_VARIABLES))
    if unknown:
        raise TemplateVariableError(
            "WHATSAPP_TEMPLATE_VARIABLE_NOT_ALLOWED",
            f"Template variables {unknown} are not allowlisted. Only "
            f"{sorted(ALLOWED_VARIABLES)} may be sent to Meta; student names "
            "and free text are refused. Nothing was staged or sent.",
            refused=unknown,
            allowed=sorted(ALLOWED_VARIABLES),
        )
    if not record.variables:
        raise TemplateVariableError(
            "WHATSAPP_TEMPLATE_VARIABLE_MISSING",
            f"Template {record.name!r} declares no variables; nothing can be "
            "filled in.",
        )
    values: list[str] = []
    for placeholder in record.variables:
        if placeholder not in ALLOWED_VARIABLES:
            raise TemplateVariableError(
                "WHATSAPP_TEMPLATE_VARIABLE_NOT_ALLOWED",
                f"Template {record.name!r} declares {placeholder!r}, which is "
                "not allowlisted.",
            )
        raw = facts.get(placeholder)
        values.append(_check_variable_value(placeholder, raw))
    return tuple(values)


def verify_staged_template(school_id: Any,
                           staged: Mapping[str, Any]) -> TemplateRecord:
    """Re-validate a staged ``provider_template`` at dispatch time.

    The record must still be APPROVED, and its name, language and declared
    placeholders must match what was staged.  A renamed, retargeted, pending
    or rejected template is refused before any Cloud API call is built.
    """
    if not isinstance(staged, Mapping) or not staged:
        raise TemplateNotApproved(
            "WHATSAPP_TEMPLATE_REQUIRED",
            "This send requires a WhatsApp template but none was staged. "
            + _NO_TEMPLATE_NEXT_STEP,
        )
    stage = _stage(staged.get("stage"))
    language = _language(staged.get("language"))
    kind = _kind(staged.get("kind"))
    name = str(staged.get("name") or "").strip().lower()
    if not stage:
        raise TemplateNotApproved(
            "WHATSAPP_TEMPLATE_STAGE_MISSING",
            "The staged WhatsApp template does not name its attendance stage, "
            "so it cannot be checked against the tenant registry. Re-stage "
            "the notice; nothing was sent.",
        )
    record = require_approved(school_id, stage, language, kind=kind)
    if name != record.name:
        raise TemplateNotApproved(
            "WHATSAPP_TEMPLATE_NAME_MISMATCH",
            f"The staged template {name!r} is not the APPROVED template "
            f"{record.name!r} for school {_tenant(school_id)!r}, stage "
            f"{stage!r}, language {language!r}. Nothing was sent; re-stage "
            "from the registry.",
            staged_name=name,
            approved_name=record.name,
        )
    declared = staged.get("variable_names")
    if declared is not None:
        normalized = tuple(str(value) for value in declared)
        if normalized != record.variables:
            raise TemplateNotApproved(
                "WHATSAPP_TEMPLATE_VARIABLE_MISMATCH",
                f"The staged variables {list(normalized)} do not match the "
                f"APPROVED template's placeholders "
                f"{list(record.variables)}. Nothing was sent; re-stage from "
                "the registry.",
                staged_variables=list(normalized),
                approved_variables=list(record.variables),
            )
    values = staged.get("variables")
    if values is not None:
        if len(values) != len(record.variables):
            raise TemplateNotApproved(
                "WHATSAPP_TEMPLATE_VARIABLE_MISMATCH",
                f"The staged template has {len(values)} value(s) but the "
                f"APPROVED template expects {len(record.variables)}. Nothing "
                "was sent; re-stage from the registry.",
            )
        for placeholder, value in zip(record.variables, values):
            try:
                _check_variable_value(placeholder, value)
            except TemplateVariableError as exc:
                raise TemplateNotApproved(
                    "WHATSAPP_TEMPLATE_VARIABLE_REFUSED",
                    f"{exc.message} Nothing was sent; re-stage from the "
                    "registry.",
                    registry_code=exc.code,
                ) from exc
    return record


__all__ = [
    "ALLOWED_VARIABLES",
    "DEFAULT_TENANT_ENV",
    "KINDS",
    "KNOWN_STAGES",
    "LATE_PATTERN_STAGE",
    "REGISTRY_FILE_ENV",
    "REGISTRY_JSON_ENV",
    "STATUSES",
    "STRICT_TENANTS_ENV",
    "SUPPORTED_LANGUAGES",
    "TemplateConfigError",
    "TemplateLookup",
    "TemplateNotApproved",
    "TemplateRecord",
    "TemplateRegistryError",
    "TemplateVariableError",
    "build_variables",
    "configured_records",
    "lookup",
    "opaque_student_ref",
    "require_approved",
    "stage_template_name",
    "verify_staged_template",
]
