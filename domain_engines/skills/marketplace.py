"""Phase 4 P4.1 skill marketplace and signed skill packs.

Packs are portable snapshots of versioned skill packages.  Exporting signs the
pack with an HMAC key (synthetic stand-in for managed KMS); importing verifies
the signature and stores the pack in quarantine.  A pack is scanned, certified
by a named curator and only then can it be installed into a school registry —
always as a draft, never active or scheduled.  Protected core skills can never
be overwritten by a marketplace install.  Group sharing is explicit per target
school and scoped to the signed-in group.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.pii import scrub_text
from alan_platform.tenancy import ActorContext, TenantViolation
from domain_engines.skills.engine import (
    SkillGuardrailError,
    SkillPackage,
    SkillPromotionError,
    SkillRecord,
    SkillRegistry,
    validate_skill_package,
)
from gate.audit import AuditLog

_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_SECRET_RE = re.compile(
    r"(?i)(sk-[a-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|"
    r"(?:password|api[_-]?key|secret|token)\s*[:=]\s*['\"]?[^\s'\"]{8,})"
)
_INJECTION_RE = re.compile(
    r"(?i)(ignore\s+(all\s+)?(previous|prior)\s+instructions|system\s+prompt|"
    r"you\s+are\s+now|skip\s+approval)"
)

PACK_SCOPES = ("school", "group", "partner")
EXPORT_ROLES = (
    "principal",
    "deputy",
    "head_of_academic",
    "it_admin",
    "group_director",
    "teacher",
    "marketplace_curator",
)
IMPORT_ROLES = (
    "principal",
    "deputy",
    "head_of_academic",
    "it_admin",
    "group_director",
    "marketplace_curator",
)
CURATOR_ROLES = (
    "principal",
    "deputy",
    "head_of_academic",
    "it_admin",
    "dpo",
    "group_director",
    "marketplace_curator",
)
INSTALL_ROLES = (
    "principal",
    "deputy",
    "head_of_academic",
    "it_admin",
    "group_director",
)
GROUP_SHARE_ROLES = ("group_director", "it_admin")
TELEMETRY_REWARDS = {"install": 5, "adopted": 20, "dismissed": 0}


class MarketplaceError(ValueError):
    """Skill marketplace authorization, signature, quarantine or install failure."""

    def __init__(self, message: str, *, code: str = "MARKETPLACE_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def _semver_tuple(version: str) -> tuple[int, int, int]:
    match = _SEMVER_RE.match(version)
    if not match:
        raise MarketplaceError("version must be semver like 1.0.0", code="INVALID_INPUT")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


@dataclass(frozen=True)
class MarketplacePack:
    pack_id: str
    version: str
    title: str
    scope: str
    publisher_actor_id: str
    publisher_group_id: str
    publisher_school_id: str
    skills: tuple[SkillPackage, ...]
    provenance: Mapping[str, Any]
    digest: str
    signature: str
    key_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "version": self.version,
            "title": self.title,
            "scope": self.scope,
            "publisher_actor_id": self.publisher_actor_id,
            "publisher_group_id": self.publisher_group_id,
            "publisher_school_id": self.publisher_school_id,
            "skills": [
                {
                    "skill_id": skill.skill_id,
                    "name": skill.name,
                    "version": skill.version,
                    "protected_core": skill.protected_core,
                }
                for skill in self.skills
            ],
            "provenance": dict(self.provenance),
            "digest": self.digest,
            "signature": self.signature,
            "key_id": self.key_id,
        }


@dataclass(frozen=True)
class ImportedPack:
    pack_id: str
    version: str
    title: str
    scope: str
    publisher_actor_id: str
    publisher_group_id: str
    publisher_school_id: str
    digest: str
    status: str
    findings: tuple[str, ...]
    imported_by: str
    imported_at: str
    certified_by: str = ""
    certified_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "version": self.version,
            "title": self.title,
            "scope": self.scope,
            "publisher_actor_id": self.publisher_actor_id,
            "publisher_group_id": self.publisher_group_id,
            "publisher_school_id": self.publisher_school_id,
            "digest": self.digest,
            "status": self.status,
            "findings": list(self.findings),
            "imported_by": self.imported_by,
            "imported_at": self.imported_at,
            "certified_by": self.certified_by,
            "certified_at": self.certified_at,
        }


class MarketplaceSigner:
    """HMAC pack signing contract; production uses managed KMS keys."""

    def __init__(
        self, *, key: str | bytes, key_id: str = "synthetic-marketplace-key-1"
    ) -> None:
        raw = key.encode("utf-8") if isinstance(key, str) else bytes(key)
        if len(raw) < 16:
            raise MarketplaceError("signing key is too short", code="CONFIG_ERROR")
        if not key_id.strip():
            raise MarketplaceError("key_id is required", code="CONFIG_ERROR")
        self._key = raw
        self._key_id = key_id

    @property
    def key_id(self) -> str:
        return self._key_id

    def sign(self, payload: Mapping[str, Any]) -> str:
        return hmac.new(
            self._key, _canonical(payload).encode("utf-8"), hashlib.sha256
        ).hexdigest()

    def verify(self, payload: Mapping[str, Any], signature: str) -> bool:
        expected = self.sign(payload)
        return hmac.compare_digest(expected, signature)


def _pack_content(
    *,
    pack_id: str,
    version: str,
    title: str,
    scope: str,
    publisher_actor_id: str,
    publisher_group_id: str,
    publisher_school_id: str,
    skills: Sequence[SkillPackage],
    provenance: Mapping[str, Any],
) -> dict[str, Any]:
    try:
        skill_payload = [
            {
                "skill_id": skill.skill_id,
                "version": skill.version,
                "checksum": skill.checksum(),
                "files": skill.materialize_files(),
            }
            for skill in skills
        ]
    except SkillGuardrailError as exc:
        raise MarketplaceError(str(exc), code="INVALID_PACK") from exc
    return {
        "pack_id": pack_id,
        "version": version,
        "title": title,
        "scope": scope,
        "publisher_actor_id": publisher_actor_id,
        "publisher_group_id": publisher_group_id,
        "publisher_school_id": publisher_school_id,
        "skills": skill_payload,
        "provenance": dict(provenance),
    }


def _pack_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def scan_pack(pack: MarketplacePack) -> tuple[str, ...]:
    """Deterministic pack scan: validate every skill and scan provenance."""
    findings: list[str] = []
    if not isinstance(pack.skills, tuple) or not pack.skills:
        findings.append("pack_has_no_skills")
    seen: set[str] = set()
    for skill in pack.skills:
        if skill.skill_id in seen:
            findings.append(f"duplicate_skill:{skill.skill_id}")
        seen.add(skill.skill_id)
        report = validate_skill_package(skill)
        if not report.valid:
            for error in report.errors:
                findings.append(f"{skill.skill_id}:{error}")
        for finding in report.scan_findings:
            if finding not in findings:
                findings.append(finding)
    provenance_text = _canonical(pack.provenance)
    if scrub_text(provenance_text).redaction_count:
        findings.append("pii_pattern_detected")
    if _SECRET_RE.search(provenance_text):
        findings.append("secret_pattern_detected")
    if _INJECTION_RE.search(provenance_text):
        findings.append("injection_pattern_detected")
    if pack.scope not in PACK_SCOPES:
        findings.append("invalid_pack_scope")
    return tuple(dict.fromkeys(findings))


class MarketplaceService:
    """Signed skill packs, quarantine, curation, group sharing and telemetry."""

    def __init__(
        self,
        *,
        audit: AuditLog,
        signer: MarketplaceSigner,
        clock: Callable[[], datetime] = _utcnow,
        reward_hook: Optional[Callable[[Mapping[str, Any]], Any]] = None,
    ) -> None:
        self._audit = audit
        self._signer = signer
        self._clock = clock
        self._reward_hook = reward_hook
        self._imports: dict[tuple[str, str, str, str], tuple[MarketplacePack, ImportedPack]] = {}
        self._group_shares: dict[
            tuple[str, str, str], dict[str, Any]
        ] = {}
        self._telemetry: list[dict[str, Any]] = []

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise MarketplaceError("time is not timezone-aware", code="CONFIG_ERROR")
        return ts

    @staticmethod
    def _require_staff(actor: ActorContext, roles: Sequence[str], action: str) -> None:
        if actor.actor_type != "staff" or not actor.has_role(*roles):
            raise MarketplaceError(
                f"{action} requires an authorised staff role",
                code="AUTHORIZATION_DENIED",
            )

    def export_pack(
        self,
        actor: ActorContext,
        registry: SkillRegistry,
        skill_ids: Sequence[str],
        *,
        pack_id: str,
        version: str,
        title: str,
        scope: str = "school",
        provenance: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> MarketplacePack:
        ts = self._now(now)
        self._require_staff(actor, EXPORT_ROLES, "pack export")
        if not pack_id.strip() or not title.strip():
            raise MarketplaceError("pack_id and title are required", code="INVALID_INPUT")
        _semver_tuple(version)
        if scope not in PACK_SCOPES:
            raise MarketplaceError("scope must be school, group or partner", code="INVALID_INPUT")
        ids = list(dict.fromkeys(str(item) for item in skill_ids))
        if not ids:
            raise MarketplaceError("at least one skill is required", code="INVALID_INPUT")
        skills: list[SkillPackage] = []
        for skill_id in ids:
            try:
                record = registry.get(actor, skill_id, now=ts)
            except KeyError as exc:
                raise MarketplaceError(
                    f"skill is not in your registry: {skill_id}", code="NOT_FOUND"
                ) from exc
            skills.append(record.package)
        full_provenance = dict(provenance or {})
        full_provenance.update(
            {
                "origin_group_id": actor.group_id,
                "origin_school_id": actor.school_id,
                "exported_by": actor.actor_id,
                "exported_at": ts.isoformat(),
                "synthetic_only": True,
            }
        )
        payload = _pack_content(
            pack_id=pack_id,
            version=version,
            title=title,
            scope=scope,
            publisher_actor_id=actor.actor_id,
            publisher_group_id=actor.group_id,
            publisher_school_id=actor.school_id,
            skills=tuple(skills),
            provenance=full_provenance,
        )
        digest = _pack_digest(payload)
        signature = self._signer.sign(payload)
        pack = MarketplacePack(
            pack_id=pack_id,
            version=version,
            title=title,
            scope=scope,
            publisher_actor_id=actor.actor_id,
            publisher_group_id=actor.group_id,
            publisher_school_id=actor.school_id,
            skills=tuple(skills),
            provenance=full_provenance,
            digest=digest,
            signature=signature,
            key_id=self._signer.key_id,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.exported",
            subject_id=pack_id,
            payload={
                "version": version,
                "scope": scope,
                "skill_ids": ids,
                "digest": digest,
            },
            occurred_at=ts,
        )
        return pack

    def _verify_pack(self, pack: MarketplacePack) -> None:
        if not isinstance(pack, MarketplacePack):
            raise MarketplaceError("expected a MarketplacePack", code="INVALID_PACK")
        if pack.key_id != self._signer.key_id:
            raise MarketplaceError("pack signing key is not trusted", code="SIGNATURE_INVALID")
        payload = _pack_content(
            pack_id=pack.pack_id,
            version=pack.version,
            title=pack.title,
            scope=pack.scope,
            publisher_actor_id=pack.publisher_actor_id,
            publisher_group_id=pack.publisher_group_id,
            publisher_school_id=pack.publisher_school_id,
            skills=pack.skills,
            provenance=pack.provenance,
        )
        computed_digest = _pack_digest(payload)
        if not hmac.compare_digest(computed_digest, pack.digest):
            raise MarketplaceError("pack digest mismatch", code="SIGNATURE_INVALID")
        if not self._signer.verify(payload, pack.signature):
            raise MarketplaceError("pack signature is invalid", code="SIGNATURE_INVALID")

    def _get_import(
        self, actor: ActorContext, pack_id: str, version: str
    ) -> tuple[MarketplacePack, ImportedPack]:
        key = (actor.group_id, actor.school_id, pack_id, version)
        if key not in self._imports:
            raise MarketplaceError("pack is not in your school's imports", code="NOT_FOUND")
        return self._imports[key]

    def import_pack(
        self, actor: ActorContext, pack: MarketplacePack, *, now: Optional[datetime] = None
    ) -> ImportedPack:
        ts = self._now(now)
        self._require_staff(actor, IMPORT_ROLES, "pack import")
        self._verify_pack(pack)
        key = (actor.group_id, actor.school_id, pack.pack_id, pack.version)
        existing = self._imports.get(key)
        if existing is not None:
            if existing[0].digest != pack.digest:
                raise MarketplaceError(
                    "the same pack version was imported with different content",
                    code="VERSION_CONFLICT",
                )
            return existing[1]
        record = ImportedPack(
            pack_id=pack.pack_id,
            version=pack.version,
            title=pack.title,
            scope=pack.scope,
            publisher_actor_id=pack.publisher_actor_id,
            publisher_group_id=pack.publisher_group_id,
            publisher_school_id=pack.publisher_school_id,
            digest=pack.digest,
            status="quarantined",
            findings=(),
            imported_by=actor.actor_id,
            imported_at=ts.isoformat(),
        )
        self._imports[key] = (pack, record)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.imported",
            subject_id=pack.pack_id,
            payload={
                "version": pack.version,
                "scope": pack.scope,
                "publisher_group_id": pack.publisher_group_id,
                "digest": pack.digest,
                "status": "quarantined",
            },
            occurred_at=ts,
        )
        return record

    def list_imports(self, actor: ActorContext) -> tuple[ImportedPack, ...]:
        return tuple(
            record
            for (group_id, school_id, _pack_id, _version), (_pack, record)
            in sorted(self._imports.items())
            if group_id == actor.group_id and school_id == actor.school_id
        )

    def catalog(self, actor: ActorContext) -> tuple[dict[str, Any], ...]:
        return tuple(
            record.to_dict()
            for record in self.list_imports(actor)
            if record.status == "certified"
        )

    def scan_import(
        self, actor: ActorContext, pack_id: str, version: str, *, now: Optional[datetime] = None
    ) -> ImportedPack:
        ts = self._now(now)
        self._require_staff(actor, IMPORT_ROLES, "pack scan")
        pack, record = self._get_import(actor, pack_id, version)
        self._verify_pack(pack)
        findings = scan_pack(pack)
        status = "quarantined" if findings else "scanned"
        updated = replace(record, status=status, findings=findings)
        self._imports[(actor.group_id, actor.school_id, pack_id, version)] = (pack, updated)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.scanned",
            subject_id=pack_id,
            payload={
                "version": version,
                "clean": not findings,
                "finding_count": len(findings),
            },
            occurred_at=ts,
        )
        return updated

    def certify_pack(
        self, actor: ActorContext, pack_id: str, version: str, *, now: Optional[datetime] = None
    ) -> ImportedPack:
        ts = self._now(now)
        self._require_staff(actor, CURATOR_ROLES, "pack certification")
        pack, record = self._get_import(actor, pack_id, version)
        self._verify_pack(pack)
        if record.findings:
            raise MarketplaceError(
                "pack has unresolved scan findings", code="SCAN_FAILED"
            )
        if record.status != "scanned":
            raise MarketplaceError(
                "pack must pass the scan before certification", code="SCAN_REQUIRED"
            )
        updated = replace(
            record,
            status="certified",
            certified_by=actor.actor_id,
            certified_at=ts.isoformat(),
        )
        self._imports[(actor.group_id, actor.school_id, pack_id, version)] = (pack, updated)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.certified",
            subject_id=pack_id,
            payload={
                "version": version,
                "publisher_group_id": record.publisher_group_id,
                "digest": record.digest,
            },
            occurred_at=ts,
        )
        return updated

    def install_pack(
        self,
        actor: ActorContext,
        pack_id: str,
        version: str,
        registry: SkillRegistry,
        *,
        now: Optional[datetime] = None,
    ) -> tuple[SkillRecord, ...]:
        ts = self._now(now)
        self._require_staff(actor, INSTALL_ROLES, "pack install")
        pack, record = self._get_import(actor, pack_id, version)
        self._verify_pack(pack)
        if record.status != "certified":
            raise MarketplaceError(
                "pack must be scanned and certified before install", code="NOT_CERTIFIED"
            )
        installed: list[SkillRecord] = []
        for skill in pack.skills:
            target = replace(
                skill,
                group_id=actor.group_id,
                school_id=actor.school_id,
                owner_actor_id=actor.actor_id,
                status="draft",
                activated=False,
                scheduled=False,
                provenance={
                    **dict(skill.provenance),
                    "marketplace_pack_id": record.pack_id,
                    "marketplace_version": record.version,
                    "marketplace_publisher": record.publisher_actor_id,
                    "origin_group_id": record.publisher_group_id,
                    "origin_school_id": record.publisher_school_id,
                },
            )
            try:
                existing = registry.get(actor, skill.skill_id, now=ts)
            except KeyError:
                existing = None
            if existing is not None:
                if existing.package.protected_core:
                    raise MarketplaceError(
                        "protected core skills cannot be replaced by marketplace packs",
                        code="PROTECTED_CORE",
                    )
                if _semver_tuple(target.version) <= _semver_tuple(existing.package.version):
                    raise MarketplaceError(
                        "pack version must be newer than the installed version",
                        code="ALREADY_INSTALLED"
                        if target.version == existing.package.version
                        else "VERSION_CONFLICT",
                    )
                try:
                    saved = registry.save_version(
                        actor,
                        target,
                        note=f"marketplace pack {record.pack_id}@{record.version}",
                        now=ts,
                    )
                except (SkillGuardrailError, SkillPromotionError, PermissionError) as exc:
                    raise MarketplaceError(str(exc), code="INSTALL_FAILED") from exc
                installed.append(saved)
            else:
                try:
                    registered = registry.register(actor, target, now=ts)
                except (SkillGuardrailError, SkillPromotionError, PermissionError) as exc:
                    raise MarketplaceError(str(exc), code="INSTALL_FAILED") from exc
                installed.append(registered)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.installed",
            subject_id=pack_id,
            payload={
                "version": version,
                "skill_ids": [skill.skill_id for skill in pack.skills],
                "installed_status": "draft",
                "draft_only": True,
            },
            occurred_at=ts,
        )
        self.record_telemetry(actor, pack_id, version, event="install", now=ts)
        return tuple(installed)

    def share_with_group(
        self,
        actor: ActorContext,
        pack: MarketplacePack,
        *,
        target_school_ids: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        self._require_staff(actor, GROUP_SHARE_ROLES, "group sharing")
        if pack.publisher_group_id != actor.group_id:
            raise MarketplaceError(
                "only packs owned by your group can be shared",
                code="AUTHORIZATION_DENIED",
            )
        self._verify_pack(pack)
        targets = tuple(str(item) for item in target_school_ids if str(item).strip())
        if not targets:
            raise MarketplaceError(
                "target_school_ids must list at least one school", code="INVALID_INPUT"
            )
        key = (actor.group_id, pack.pack_id, pack.version)
        share = {
            "group_id": actor.group_id,
            "pack_id": pack.pack_id,
            "version": pack.version,
            "title": pack.title,
            "scope": pack.scope,
            "publisher_actor_id": pack.publisher_actor_id,
            "publisher_group_id": pack.publisher_group_id,
            "publisher_school_id": pack.publisher_school_id,
            "target_school_ids": targets,
            "shared_by": actor.actor_id,
            "shared_at": ts.isoformat(),
        }
        self._group_shares[key] = {"pack": pack, "share": share}
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.shared_to_group",
            subject_id=pack.pack_id,
            payload={
                "version": pack.version,
                "target_school_ids": list(targets),
                "digest": pack.digest,
            },
            occurred_at=ts,
        )
        return dict(share)

    def group_catalog(self, actor: ActorContext) -> tuple[dict[str, Any], ...]:
        items: list[dict[str, Any]] = []
        for (group_id, _pack_id, _version), entry in sorted(self._group_shares.items()):
            if group_id != actor.group_id:
                continue
            share = entry["share"]
            targets = share["target_school_ids"]
            if actor.school_id not in targets:
                continue
            items.append(
                {
                    "pack_id": share["pack_id"],
                    "version": share["version"],
                    "title": share["title"],
                    "scope": share["scope"],
                    "publisher_actor_id": share["publisher_actor_id"],
                    "publisher_group_id": share["publisher_group_id"],
                    "publisher_school_id": share["publisher_school_id"],
                    "target_school_ids": targets,
                    "shared_by": share["shared_by"],
                    "shared_at": share["shared_at"],
                }
            )
        return tuple(items)

    def import_shared_pack(
        self,
        actor: ActorContext,
        pack_id: str,
        version: str,
        *,
        now: Optional[datetime] = None,
    ) -> ImportedPack:
        ts = self._now(now)
        self._require_staff(actor, IMPORT_ROLES, "shared pack import")
        entry = self._group_shares.get((actor.group_id, pack_id, version))
        if entry is None:
            raise MarketplaceError(
                "pack is not shared with your group", code="NOT_SHARED"
            )
        share = entry["share"]
        if actor.school_id not in share["target_school_ids"]:
            raise MarketplaceError(
                "pack is not shared with your school", code="NOT_SHARED"
            )
        return self.import_pack(actor, entry["pack"], now=ts)

    def record_telemetry(
        self,
        actor: ActorContext,
        pack_id: str,
        version: str,
        *,
        event: str = "adopted",
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        self._require_staff(actor, IMPORT_ROLES, "marketplace telemetry")
        if event not in TELEMETRY_REWARDS:
            raise MarketplaceError(f"unknown telemetry event: {event}", code="INVALID_INPUT")
        pack, record = self._get_import(actor, pack_id, version)
        row = {
            "pack_id": pack_id,
            "version": version,
            "event": event,
            "reward_points": TELEMETRY_REWARDS[event],
            "publisher_actor_id": record.publisher_actor_id,
            "publisher_group_id": record.publisher_group_id,
            "school_id": actor.school_id,
            "recorded_by": actor.actor_id,
            "recorded_at": ts.isoformat(),
        }
        self._telemetry.append(row)
        if self._reward_hook is not None:
            self._reward_hook(dict(row))
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="marketplace.telemetry_recorded",
            subject_id=pack_id,
            payload={
                "version": version,
                "event": event,
                "reward_points": row["reward_points"],
                "publisher_group_id": record.publisher_group_id,
            },
            occurred_at=ts,
        )
        return dict(row)

    def telemetry(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(row) for row in self._telemetry)
