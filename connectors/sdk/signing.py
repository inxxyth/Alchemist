"""Signed connector packages, supply-chain scanning and certification."""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from connectors.sdk.manifest import ConnectorManifest
from gate.audit import AuditLog


class PackageError(ValueError):
    """Connector package signature, scan or certification failure."""

    def __init__(self, message: str, *, code: str = "PACKAGE_ERROR") -> None:
        super().__init__(message)
        self.code = code


_FORBIDDEN_CODE = re.compile(
    r"(?i)\b(rpa|selenium|puppeteer|browser_automation|file_drop|playwright)\b"
)
_DANGEROUS_CALL = re.compile(r"(?i)(\beval\s*\(|\bexec\s*\(|os\.system\s*\(|subprocess\.)")
_SECRET_PATTERN = re.compile(
    r"(?i)(sk-[a-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|"
    r"(?:password|api[_-]?key|secret)\s*=\s*['\"][^'\"]{8,})"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<!\d)(?:\+?971|0)5\d{8}(?!\d)")
_WRITE_SCOPE = re.compile(r"(?i)(^|[.:/_-])(write|delete|drop|admin)\b")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class PackageFile:
    path: str
    content: str

    def __post_init__(self) -> None:
        if not self.path.strip() or ".." in self.path.split("/"):
            raise PackageError("package file path is invalid", code="INVALID_PACKAGE")


@dataclass(frozen=True)
class ConnectorPackage:
    connector_id: str
    version: str
    manifest: ConnectorManifest
    files: tuple[PackageFile, ...]
    digest: str
    signature: str
    key_id: str


class PackageSigner:
    """HMAC-signed package contract; production uses managed KMS keys."""

    def __init__(self, *, key: str | bytes, key_id: str = "synthetic-connector-key-1") -> None:
        raw = key.encode("utf-8") if isinstance(key, str) else bytes(key)
        if len(raw) < 16:
            raise PackageError("signing key is too short", code="CONFIG_ERROR")
        self._key = raw
        self._key_id = key_id

    @staticmethod
    def digest_files(files: Sequence[PackageFile]) -> str:
        digest = hashlib.sha256()
        for item in sorted(files, key=lambda f: f.path):
            digest.update(item.path.encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(item.content.encode("utf-8")).hexdigest().encode("ascii"))
            digest.update(b"\n")
        return digest.hexdigest()

    def _canonical(self, manifest: ConnectorManifest, digest: str) -> str:
        return "|".join(
            (
                manifest.connector_id,
                manifest.version,
                str(manifest.tier),
                manifest.owner,
                digest,
            )
        )

    def build(
        self,
        manifest: ConnectorManifest,
        files: Sequence[PackageFile],
    ) -> ConnectorPackage:
        if not files:
            raise PackageError("package has no files", code="INVALID_PACKAGE")
        digest = self.digest_files(files)
        signature = hmac.new(
            self._key, self._canonical(manifest, digest).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return ConnectorPackage(
            connector_id=manifest.connector_id,
            version=manifest.version,
            manifest=manifest,
            files=tuple(sorted(files, key=lambda f: f.path)),
            digest=digest,
            signature=signature,
            key_id=self._key_id,
        )

    def verify(self, package: ConnectorPackage) -> bool:
        if package.manifest.connector_id != package.connector_id:
            return False
        if package.manifest.version != package.version:
            return False
        recomputed = self.digest_files(package.files)
        if recomputed != package.digest:
            return False
        expected = hmac.new(
            self._key,
            self._canonical(package.manifest, package.digest).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, package.signature)


@dataclass(frozen=True)
class ScanFinding:
    code: str
    path: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "path": self.path, "detail": self.detail}


@dataclass(frozen=True)
class ScanResult:
    findings: tuple[ScanFinding, ...]

    @property
    def clean(self) -> bool:
        return not self.findings

    def to_dict(self) -> dict[str, Any]:
        return {"clean": self.clean, "findings": [f.to_dict() for f in self.findings]}


class SupplyChainScanner:
    """Deterministic scanner for forbidden capabilities, secrets and raw PII."""

    def scan(self, package: ConnectorPackage) -> ScanResult:
        findings: list[ScanFinding] = []
        manifest = package.manifest
        if not manifest.production_eligible:
            findings.append(ScanFinding("NON_PRODUCTION_TIER", "manifest", "tier is not production eligible"))
        for scope in manifest.scopes:
            if _WRITE_SCOPE.search(scope):
                findings.append(
                    ScanFinding("WRITE_SCOPE", "manifest", f"write-like scope not allowed: {scope}")
                )
        for file in package.files:
            if _FORBIDDEN_CODE.search(file.content):
                findings.append(ScanFinding("FORBIDDEN_CAPABILITY", file.path, "forbidden automation capability"))
            if _DANGEROUS_CALL.search(file.content):
                findings.append(ScanFinding("DANGEROUS_CALL", file.path, "dynamic code execution is forbidden"))
            if _SECRET_PATTERN.search(file.content):
                findings.append(ScanFinding("SECRET_PATTERN", file.path, "possible secret literal detected"))
            if _EMAIL.search(file.content):
                findings.append(ScanFinding("PII_EMAIL", file.path, "email-like literal detected"))
            if _PHONE.search(file.content):
                findings.append(ScanFinding("PII_PHONE", file.path, "phone-like literal detected"))
        return ScanResult(tuple(findings))


@dataclass(frozen=True)
class CertificationRecord:
    certification_id: str
    connector_id: str
    version: str
    package_digest: str
    certification_status: str
    certified_by: str
    certified_at: str
    scan_clean: bool
    contract_passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "certification_id": self.certification_id,
            "connector_id": self.connector_id,
            "version": self.version,
            "package_digest": self.package_digest,
            "certification_status": self.certification_status,
            "certified_by": self.certified_by,
            "certified_at": self.certified_at,
            "scan_clean": self.scan_clean,
            "contract_passed": self.contract_passed,
        }


class ConnectorCertifier:
    """Certify a signed package only after a clean scan and passing contract."""

    def __init__(self, *, signer: PackageSigner, scanner: Optional[SupplyChainScanner] = None) -> None:
        self._signer = signer
        self._scanner = scanner or SupplyChainScanner()

    def inspect(
        self, package: ConnectorPackage, contract: Mapping[str, Any]
    ) -> tuple[ScanResult, dict[str, Any]]:
        scan = self._scanner.scan(package)
        report = {
            "signature_valid": self._signer.verify(package),
            "scan_clean": scan.clean,
            "contract_passed": bool(contract.get("passed")),
            "manifest_tier": package.manifest.tier,
        }
        return scan, report

    def certify(
        self,
        actor: Any,
        package: ConnectorPackage,
        *,
        contract: Mapping[str, Any],
        audit: AuditLog,
        now: Optional[datetime] = None,
    ) -> CertificationRecord:
        ts = now if now is not None else _utcnow()
        if ts.tzinfo is None:
            raise PackageError("now must be timezone-aware", code="CONFIG_ERROR")
        scan, report = self.inspect(package, contract)
        if not report["signature_valid"]:
            raise PackageError("connector package signature is invalid", code="SIGNATURE_INVALID")
        if not scan.clean:
            raise PackageError("connector package failed supply-chain scan", code="SCAN_FAILED")
        if not contract.get("passed"):
            raise PackageError("connector contract tests failed", code="CONTRACT_FAILED")
        record = CertificationRecord(
            certification_id=(
                "cert-"
                + hashlib.sha256(
                    f"{package.connector_id}|{package.version}|{package.digest}".encode("utf-8")
                ).hexdigest()[:12]
            ),
            connector_id=package.connector_id,
            version=package.version,
            package_digest=package.digest,
            certification_status="certified-synthetic",
            certified_by=actor.actor_id,
            certified_at=ts.isoformat(),
            scan_clean=True,
            contract_passed=True,
        )
        audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="connector.certified",
            subject_id=package.connector_id,
            payload=record.to_dict(),
            occurred_at=ts,
        )
        return record
