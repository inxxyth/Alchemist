"""Phase 5 P5.8 dependency SBOM and secret scanner (stdlib only, offline).

Scans allowed text source paths for secret-like patterns and builds a
deterministic SBOM JSON document from ``requirements.txt``. It never reads
``.env*`` files, never prints matched values or file contents and makes no
network calls. Findings carry only a machine code, file path and line number.

CLI::

    python3 -m app.security_scan [paths...] [--root DIR] [--requirements FILE]

Exit codes: 0 when no findings, 1 when secret findings are reported, 2 when a
scan input error occurs. Output is deterministic JSON (sorted keys, no
timestamps) with no secret values.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

DEFAULT_SCAN_PATHS = (
    "app",
    "alan_platform",
    "agent_core",
    "gate",
    "domain_engines",
    "connectors",
)
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".claude",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "my-video",
        "scratch",
    }
)
SKIP_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".mp3",
        ".mp4",
        ".mov",
        ".wasm",
        ".p12",
        ".pfx",
        ".jks",
        ".pem",
        ".key",
        ".crt",
        ".der",
    }
)

_SCAN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PRIVATE_KEY", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    (
        "DATABASE_DSN",
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|redis|rediss|mongodb(?:\+srv)?)://"
            r"[^\s:@/\"']+:[^\s@/\"']+@"
        ),
    ),
    (
        "API_KEY",
        re.compile(
            r"\b(?:sk|pk|rk)[-_](?:live[-_]|test[-_]|proj[-_]|ant[-_]|syn[-_])?[A-Za-z0-9_-]{16,}\b"
        ),
    ),
    (
        "GITHUB_TOKEN",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "JWT",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    ),
    ("BEARER_TOKEN", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    (
        "SECRET_ASSIGNMENT",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|session[_-]?secret|client[_-]?secret"
            r"|access[_-]?token|refresh[_-]?token|auth[_-]?token|password|passwd"
            r"|db[_-]?password|private[_-]?key)\b\s*[:=]\s*"
            r"(?![A-Za-z_][A-Za-z0-9_]*\s*(?:\(|$|[)\]},#]))"
            r"[\"']?([A-Za-z0-9_./+=-]{12,})[\"']?"
        ),
    ),
)

_FINDING_MESSAGES: dict[str, str] = {
    "PRIVATE_KEY": "A private key block was found. Remove it from source and rotate the key.",
    "DATABASE_DSN": "A database connection string with a password was found. Move it to a secret store and rotate it.",
    "API_KEY": "An API key-like token was found. Move it to a secret store and rotate it.",
    "GITHUB_TOKEN": "A GitHub token was found. Revoke it and move any replacement to a secret store.",
    "SLACK_TOKEN": "A Slack token was found. Revoke it and move any replacement to a secret store.",
    "AWS_ACCESS_KEY": "An AWS access key was found. Revoke it and move any replacement to a secret store.",
    "JWT": "A JSON Web Token was found in source. Remove it and issue a fresh token through the secret store.",
    "BEARER_TOKEN": "A bearer token was found in source. Remove it and rotate the credential.",
    "SECRET_ASSIGNMENT": "A secret-like value was assigned in source. Move it to a secret store and rotate it.",
}


class SecurityScanError(ValueError):
    """Safe scanner input error; messages never contain file contents."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SecretFinding:
    path: str
    line: int
    code: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "line": self.line,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class SecurityScanReport:
    findings: tuple[SecretFinding, ...]
    files_scanned: int
    skipped: tuple[str, ...]
    sbom: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return not self.findings

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "ok" if self.ok else "findings",
            "files_scanned": self.files_scanned,
            "skipped": list(self.skipped),
            "findings": [finding.to_dict() for finding in self.findings],
        }
        if self.sbom is not None:
            payload["sbom"] = self.sbom
        return payload


def is_env_path(path: Path) -> bool:
    """True for .env, .env.* and any path segment starting with .env."""

    return any(part == ".env" or part.startswith(".env") for part in path.parts)


def _should_skip_name(name: str) -> bool:
    return name.startswith(".env") or name in SKIP_DIRS


def _display_path(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return path.name
    return path.as_posix()


def _scan_file(
    path: Path,
    *,
    display_path: str,
    max_file_bytes: int,
    skipped: list[str],
    findings: list[SecretFinding],
) -> int:
    if path.is_symlink():
        skipped.append(display_path)
        return 0
    if is_env_path(path) or path.name.startswith(".env"):
        skipped.append(display_path)
        return 0
    if path.suffix.lower() in SKIP_SUFFIXES:
        skipped.append(display_path)
        return 0
    try:
        stat = path.stat()
    except OSError:
        skipped.append(display_path)
        return 0
    if stat.st_size > max_file_bytes:
        skipped.append(display_path)
        return 0
    try:
        data = path.read_bytes()
    except OSError:
        skipped.append(display_path)
        return 0
    if b"\x00" in data[:4096]:
        skipped.append(display_path)
        return 0
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        skipped.append(display_path)
        return 0
    seen: set[tuple[int, str]] = set()
    for line_number, line in enumerate(text.splitlines(), start=1):
        for code, pattern in _SCAN_PATTERNS:
            if (line_number, code) in seen:
                continue
            if pattern.search(line):
                seen.add((line_number, code))
                findings.append(
                    SecretFinding(
                        path=display_path,
                        line=line_number,
                        code=code,
                        message=_FINDING_MESSAGES[code],
                    )
                )
    return 1


def _walk_path(
    target: Path,
    *,
    root: Path | None,
    max_file_bytes: int,
    skipped: list[str],
    findings: list[SecretFinding],
) -> int:
    if not target.exists():
        raise SecurityScanError("PATH_NOT_FOUND", "A requested scan path was not found.")
    files_scanned = 0
    if target.is_symlink():
        skipped.append(_display_path(target, root))
        return 0
    if target.is_file():
        return _scan_file(
            target,
            display_path=_display_path(target, root),
            max_file_bytes=max_file_bytes,
            skipped=skipped,
            findings=findings,
        )
    if not target.is_dir():
        skipped.append(_display_path(target, root))
        return 0
    if target.name in SKIP_DIRS or target.name.startswith(".env"):
        skipped.append(_display_path(target, root))
        return 0
    for child in sorted(target.iterdir(), key=lambda item: item.name):
        if child.name in SKIP_DIRS or child.name.startswith(".env"):
            if child.is_file() or child.is_dir():
                skipped.append(_display_path(child, root))
            continue
        files_scanned += _walk_path(
            child,
            root=root,
            max_file_bytes=max_file_bytes,
            skipped=skipped,
            findings=findings,
        )
    return files_scanned


def _resolve_targets(
    paths: Iterable[str | Path], *, root: Path | None
) -> list[Path]:
    resolved: list[Path] = []
    for item in paths:
        candidate = Path(item)
        if root is not None and not candidate.is_absolute():
            target = root / candidate
        else:
            target = candidate
        resolved.append(target)
    return resolved


def scan_secrets(
    paths: Iterable[str | Path],
    *,
    root: str | Path | None = None,
    max_file_bytes: int = 1_000_000,
    sbom: dict[str, Any] | None = None,
) -> SecurityScanReport:
    """Scan allowed text paths for secret patterns without printing values."""

    if type(max_file_bytes) is not int or max_file_bytes < 1:
        raise ValueError("max_file_bytes must be a positive integer")
    root_path = Path(root).resolve() if root is not None else None
    findings: list[SecretFinding] = []
    skipped: list[str] = []
    files_scanned = 0
    for target in _resolve_targets(paths, root=root_path):
        files_scanned += _walk_path(
            target,
            root=root_path,
            max_file_bytes=max_file_bytes,
            skipped=skipped,
            findings=findings,
        )
    findings_sorted = tuple(
        sorted(findings, key=lambda item: (item.path, item.line, item.code))
    )
    return SecurityScanReport(
        findings=findings_sorted,
        files_scanned=files_scanned,
        skipped=tuple(sorted(set(skipped))),
        sbom=sbom,
    )


_REQUIREMENT_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[([^\]]+)\])?\s*(.*?)\s*$"
)


def build_sbom(requirements_path: str | Path) -> dict[str, Any]:
    """Build a deterministic SBOM document from a requirements file."""

    path = Path(requirements_path)
    if not path.is_file():
        raise SecurityScanError(
            "REQUIREMENTS_NOT_FOUND",
            "The requirements file for the SBOM was not found.",
        )
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SecurityScanError(
            "REQUIREMENTS_UNREADABLE",
            "The requirements file for the SBOM could not be read as text.",
        ) from exc
    components: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for raw_line in content.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        spec_part = line.split(";", 1)[0].strip()
        match = _REQUIREMENT_RE.match(spec_part)
        if match is None:
            raise SecurityScanError(
                "INVALID_REQUIREMENT",
                "A requirements line could not be parsed for the SBOM.",
            )
        name, extras_raw, specifier = match.groups()
        normalized_name = name.lower().replace("_", "-")
        if normalized_name in seen_names:
            continue
        seen_names.add(normalized_name)
        extras = sorted(
            {item.strip().lower() for item in (extras_raw or "").split(",") if item.strip()}
        )
        specifier = specifier.strip()
        exact_version: str | None = None
        if (
            specifier.startswith("==")
            and "," not in specifier
            and "*" not in specifier
            and len(specifier) > 2
        ):
            exact_version = specifier[2:].strip() or None
        purl = f"pkg:pypi/{normalized_name}"
        if exact_version is not None:
            purl = f"{purl}@{exact_version}"
        components.append(
            {
                "type": "library",
                "name": normalized_name,
                "version": exact_version,
                "version_specifier": specifier,
                "extras": extras,
                "purl": purl,
            }
        )
    components.sort(key=lambda item: (item["name"], item["version_specifier"]))
    return {
        "bom_format": "alan-requirements-sbom/v1",
        "source": path.name,
        "components": components,
    }


def run_security_scan(
    root: str | Path,
    *,
    paths: Iterable[str | Path] | None = None,
    requirements_path: str | Path | None = None,
    include_sbom: bool = True,
    max_file_bytes: int = 1_000_000,
) -> SecurityScanReport:
    """Run the secret scan and optional SBOM build against a repository root."""

    root_path = Path(root).resolve()
    scan_paths = list(paths) if paths is not None else list(DEFAULT_SCAN_PATHS)
    sbom = None
    if include_sbom:
        req_path = Path(requirements_path) if requirements_path is not None else root_path / "requirements.txt"
        sbom = build_sbom(req_path)
    return scan_secrets(
        scan_paths,
        root=root_path,
        max_file_bytes=max_file_bytes,
        sbom=sbom,
    )


def _repository_root() -> Path:
    return Path(__file__).resolve().parent.parent


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.security_scan",
        description=(
            "Scan allowed text paths for secret patterns without reading .env files "
            "and build a deterministic requirements SBOM (offline, stdlib only)."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Relative or absolute paths to scan (default: production source folders).",
    )
    parser.add_argument(
        "--root",
        default=str(_repository_root()),
        help="Repository root used to resolve relative scan paths.",
    )
    parser.add_argument(
        "--requirements",
        default=None,
        help="Requirements file for the SBOM (default: <root>/requirements.txt).",
    )
    parser.add_argument(
        "--no-sbom",
        action="store_true",
        help="Skip SBOM generation and print findings only.",
    )
    parser.add_argument(
        "--max-file-bytes",
        type=int,
        default=1_000_000,
        help="Skip files larger than this many bytes.",
    )
    args = parser.parse_args(argv)
    try:
        report = run_security_scan(
            args.root,
            paths=args.paths or None,
            requirements_path=args.requirements,
            include_sbom=not args.no_sbom,
            max_file_bytes=args.max_file_bytes,
        )
    except SecurityScanError as exc:
        print(
            json.dumps(
                {"status": "error", "code": exc.code, "message": exc.message},
                sort_keys=True,
            )
        )
        return 2
    print(json.dumps(report.to_dict(), sort_keys=True, indent=2))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
