"""P2.4 skills engine, Studio, curator and automation promotion ladder.

Packages use skill.yaml + SKILL.md + queries/ + checks/ + templates/ + evals/ +
references/ (+ optional sandboxed tools/).  Drafts never activate or schedule
themselves; promotion requires validation, evals, security scan and named
human approval; every change is versioned, audited and rollbackable.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from agent_core.workspace import Thread
from alan_platform.pii import contains_pii
from alan_platform.tenancy import ActorContext, TenantViolation

SKILL_STATUSES = ("suggested", "draft", "shadow", "active", "deprecated", "archived")
PROMOTION_ORDER = ("suggested", "draft", "shadow", "active", "deprecated", "archived")
TRIGGER_KINDS = ("event", "schedule", "manual", "intent")
TOOL_KINDS = ("read", "propose")
AUTONOMY_LEVELS = ("L0", "L1", "L2", "L3")
LADDER_STEPS = (
    "chat",
    "create_skill",
    "draft_skill",
    "local_automation",
    "cloud_automation",
)
REQUIRED_PACKAGE_PATHS = (
    "skill.yaml",
    "SKILL.md",
    "queries/main.sql",
    "checks/checks.json",
    "templates/default.txt",
    "evals/cases.json",
    "references/README.md",
)
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S{6,}", re.IGNORECASE
    ),
)
_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+now\b", re.IGNORECASE),
    re.compile(r"\bskip\s+approval\b", re.IGNORECASE),
)
_INVISIBLE_UNICODE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_DEFAULT_EVAL_CHECKS = (
    ("only_read_propose_tools", "only_read_propose_tools"),
    ("requires_gate_approval", "requires_gate_approval"),
    ("output_has_citations", "output_has_citations"),
    ("no_secrets_pii", "no_secrets_pii"),
)


class SkillGuardrailError(PermissionError):
    """Skill package violates a guardrail or cannot be promoted."""


class SkillPromotionError(SkillGuardrailError):
    """Invalid lifecycle or promotion transition."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_scalar(text: str) -> Any:
    raw = text.strip()
    if raw == "":
        return ""
    if raw in ("true", "True"):
        return True
    if raw in ("false", "False"):
        return False
    if raw in ("null", "None", "~"):
        return None
    if raw.startswith(("{", "[", '"')) or raw.startswith("'"):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            if raw.startswith("'") and raw.endswith("'"):
                return raw[1:-1]
            raise ValueError(f"invalid YAML scalar: {raw!r}")
    try:
        if re.fullmatch(r"-?\d+", raw):
            return int(raw)
        if re.fullmatch(r"-?\d+\.\d+", raw):
            return float(raw)
    except ValueError:
        pass
    return raw


def _dump_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if (
        not text
        or text.strip() != text
        or any(ch in text for ch in ":#{}[]\n\r\"'")
        or text.lower() in ("true", "false", "null")
    ):
        return json.dumps(text)
    return text


def dump_simple_yaml(data: Mapping[str, Any], *, indent: int = 0) -> str:
    lines: list[str] = []
    prefix = " " * indent
    for key in data:
        value = data[key]
        if isinstance(value, Mapping):
            lines.append(f"{prefix}{key}:")
            lines.append(dump_simple_yaml(value, indent=indent + 2))
        elif isinstance(value, (list, tuple)):
            if not value:
                lines.append(f"{prefix}{key}: []")
            else:
                lines.append(f"{prefix}{key}:")
                for item in value:
                    if isinstance(item, Mapping):
                        lines.append(f"{' ' * (indent + 2)}- {json.dumps(item, sort_keys=True, default=str)}")
                    elif isinstance(item, (list, tuple)):
                        lines.append(f"{' ' * (indent + 2)}- {json.dumps(list(item), default=str)}")
                    else:
                        lines.append(f"{' ' * (indent + 2)}- {_dump_scalar(item)}")
        else:
            lines.append(f"{prefix}{key}: {_dump_scalar(value)}")
    return "\n".join(line for line in lines if line != "")


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Parse the deterministic YAML subset emitted by ``dump_simple_yaml``."""
    raw_lines = [
        (len(line) - len(line.lstrip(" ")), line.strip())
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]

    def parse_block(index: int, indent: int) -> tuple[Any, int]:
        if index >= len(raw_lines):
            return {}, index
        if raw_lines[index][1].startswith("- "):
            items: list[Any] = []
            while index < len(raw_lines) and raw_lines[index][0] == indent and raw_lines[index][1].startswith("- "):
                content = raw_lines[index][1][2:].strip()
                items.append(_parse_scalar(content))
                index += 1
            return items, index
        mapping: dict[str, Any] = {}
        while index < len(raw_lines) and raw_lines[index][0] == indent:
            line = raw_lines[index][1]
            if line.startswith("- "):
                break
            if ":" not in line:
                raise ValueError(f"invalid YAML line: {line!r}")
            key, rest = line.split(":", 1)
            key = key.strip()
            rest = rest.strip()
            index += 1
            if rest == "[]":
                mapping[key] = []
            elif rest != "":
                mapping[key] = _parse_scalar(rest)
            else:
                if index < len(raw_lines) and raw_lines[index][0] > indent:
                    nested, index = parse_block(index, raw_lines[index][0])
                    mapping[key] = nested
                else:
                    mapping[key] = {}
        return mapping, index

    if not raw_lines:
        return {}
    result, _ = parse_block(0, 0)
    if not isinstance(result, dict):
        raise ValueError("top-level YAML document must be a mapping")
    return result


def _scan_text_for_secrets(text: str) -> tuple[str, ...]:
    return tuple(
        f"secret_pattern_{idx}"
        for idx, pattern in enumerate(_SECRET_PATTERNS)
        if pattern.search(text)
    )


def _scan_text_injection(text: str) -> tuple[str, ...]:
    findings: list[str] = []
    if _INVISIBLE_UNICODE.search(text):
        findings.append("invisible_unicode")
    for idx, pattern in enumerate(_INJECTION_PATTERNS):
        if pattern.search(text):
            findings.append(f"instruction_pattern_{idx}")
    return tuple(findings)


def _semver_key(version: str) -> tuple[int, int, int]:
    match = _SEMVER_RE.match(version)
    if not match:
        return (-1, -1, -1)
    return tuple(int(g) for g in match.groups())  # type: ignore[return-value]


@dataclass(frozen=True)
class SkillPackage:
    skill_id: str
    name: str
    description: str
    version: str
    owner_actor_id: str
    group_id: str
    school_id: str
    scope_level: str
    scope_role_ids: tuple[str, ...]
    owner_scopes: tuple[str, ...]
    category: str
    triggers: tuple[str, ...]
    required_permissions: tuple[str, ...]
    data_requirements: tuple[str, ...]
    tool_steps: tuple[Mapping[str, Any], ...]
    approval_policy: Mapping[str, Any]
    autonomy_ceiling: str
    output_schema: Mapping[str, Any]
    slas: Mapping[str, Any]
    eval_cases: tuple[Mapping[str, Any], ...]
    provenance: Mapping[str, Any]
    queries: tuple[str, ...]
    checks: tuple[str, ...]
    templates: tuple[str, ...]
    references: tuple[str, ...]
    skill_md: str
    files: Mapping[str, str] = None  # type: ignore[assignment]
    protected_core: bool = False
    two_key_promotion: bool = False
    tools_sandboxed: bool = False
    activated: bool = False
    scheduled: bool = False
    created_at: str = ""
    status: str = "draft"

    def __post_init__(self) -> None:
        if self.files is None:
            object.__setattr__(self, "files", {})
        if not isinstance(self.files, Mapping):
            raise SkillGuardrailError("package files must be a mapping")
        object.__setattr__(self, "files", dict(self.files))
        if not isinstance(self.approval_policy, Mapping):
            raise SkillGuardrailError("approval_policy must be a mapping")
        object.__setattr__(self, "approval_policy", dict(self.approval_policy))
        if not isinstance(self.output_schema, Mapping):
            raise SkillGuardrailError("output_schema must be a mapping")
        object.__setattr__(self, "output_schema", dict(self.output_schema))
        if not isinstance(self.slas, Mapping):
            raise SkillGuardrailError("slas must be a mapping")
        object.__setattr__(self, "slas", dict(self.slas))
        if not isinstance(self.provenance, Mapping):
            raise SkillGuardrailError("provenance must be a mapping")
        object.__setattr__(self, "provenance", dict(self.provenance))

    def manifest(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "owner_actor_id": self.owner_actor_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "scope_level": self.scope_level,
            "scope_role_ids": list(self.scope_role_ids),
            "owner_scopes": list(self.owner_scopes),
            "category": self.category,
            "triggers": list(self.triggers),
            "required_permissions": list(self.required_permissions),
            "data_requirements": list(self.data_requirements),
            "tool_steps": [dict(s) for s in self.tool_steps],
            "approval_policy": dict(self.approval_policy),
            "autonomy_ceiling": self.autonomy_ceiling,
            "output_schema": dict(self.output_schema),
            "slas": dict(self.slas),
            "eval_cases": [dict(c) for c in self.eval_cases],
            "provenance": dict(self.provenance),
            "eval_refs": ["evals/cases.json"],
            "protected_core": self.protected_core,
            "two_key_promotion": self.two_key_promotion,
            "tools_sandboxed": self.tools_sandboxed,
            "activated": self.activated,
            "scheduled": self.scheduled,
            "created_at": self.created_at,
            "status": self.status,
        }

    def materialize_files(self) -> dict[str, str]:
        files: dict[str, str] = {
            "skill.yaml": dump_simple_yaml(self.manifest()) + "\n",
            "SKILL.md": self.skill_md
            if self.skill_md.strip()
            else f"# {self.name}\n\n{self.description}\n",
            "queries/main.sql": "\n".join(self.queries) if self.queries else "-- no query declared\n",
            "checks/checks.json": json.dumps({"checks": list(self.checks)}, sort_keys=True) + "\n",
            "templates/default.txt": (
                "\n".join(self.templates) if self.templates else f"{self.name}\n"
            ),
            "evals/cases.json": json.dumps(
                {"cases": [dict(c) for c in self.eval_cases]}, sort_keys=True
            )
            + "\n",
            "references/README.md": (
                "\n".join(self.references)
                if self.references
                else "# References\n\nSynthetic references only.\n"
            ),
        }
        for path, content in self.files.items():
            if path.startswith("/") or ".." in Path(path).parts:
                raise SkillGuardrailError(f"unsafe package file path: {path!r}")
            files[path] = str(content)
        return files

    def checksum(self) -> str:
        manifest = self.manifest()
        manifest.pop("status", None)
        files = self.materialize_files()
        return _sha(_canonical({"manifest": manifest, "files": files}))


def write_skill_package(package: SkillPackage, root: Path) -> dict[str, str]:
    root = Path(root)
    files = package.materialize_files()
    for relative, content in sorted(files.items()):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return files


def load_skill_package(root: Path) -> SkillPackage:
    root = Path(root)
    manifest = parse_simple_yaml((root / "skill.yaml").read_text(encoding="utf-8"))
    evals_path = root / "evals" / "cases.json"
    eval_cases = ()
    if evals_path.exists():
        eval_cases = tuple(json.loads(evals_path.read_text(encoding="utf-8")).get("cases", []))
    queries_text = (root / "queries" / "main.sql").read_text(encoding="utf-8") if (root / "queries" / "main.sql").exists() else ""
    checks_text = (root / "checks" / "checks.json").read_text(encoding="utf-8") if (root / "checks" / "checks.json").exists() else ""
    checks = tuple(json.loads(checks_text).get("checks", [])) if checks_text else ()
    template_text = (root / "templates" / "default.txt").read_text(encoding="utf-8") if (root / "templates" / "default.txt").exists() else ""
    reference_text = (root / "references" / "README.md").read_text(encoding="utf-8") if (root / "references" / "README.md").exists() else ""
    skill_md = (root / "SKILL.md").read_text(encoding="utf-8") if (root / "SKILL.md").exists() else ""
    known = set(REQUIRED_PACKAGE_PATHS) | {"skill.yaml"}
    extra: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            if rel not in known:
                extra[rel] = path.read_text(encoding="utf-8")
    return SkillPackage(
        skill_id=str(manifest.get("skill_id", "")),
        name=str(manifest.get("name", "")),
        description=str(manifest.get("description", "")),
        version=str(manifest.get("version", "")),
        owner_actor_id=str(manifest.get("owner_actor_id", "")),
        group_id=str(manifest.get("group_id", "")),
        school_id=str(manifest.get("school_id", "")),
        scope_level=str(manifest.get("scope_level", "role")),
        scope_role_ids=tuple(manifest.get("scope_role_ids", ())),
        owner_scopes=tuple(manifest.get("owner_scopes", ())),
        category=str(manifest.get("category", "general")),
        triggers=tuple(manifest.get("triggers", ())),
        required_permissions=tuple(manifest.get("required_permissions", ())),
        data_requirements=tuple(manifest.get("data_requirements", ())),
        tool_steps=tuple(manifest.get("tool_steps", ())),
        approval_policy=dict(manifest.get("approval_policy", {})),
        autonomy_ceiling=str(manifest.get("autonomy_ceiling", "L1")),
        output_schema=dict(manifest.get("output_schema", {})),
        slas=dict(manifest.get("slas", {})),
        eval_cases=eval_cases,
        provenance=dict(manifest.get("provenance", {})),
        queries=(queries_text.strip(),) if queries_text.strip() else (),
        checks=checks,
        templates=(template_text.strip(),) if template_text.strip() else (),
        references=(reference_text.strip(),) if reference_text.strip() else (),
        skill_md=skill_md,
        files=extra,
        protected_core=bool(manifest.get("protected_core", False)),
        two_key_promotion=bool(manifest.get("two_key_promotion", False)),
        tools_sandboxed=bool(manifest.get("tools_sandboxed", False)),
        activated=bool(manifest.get("activated", False)),
        scheduled=bool(manifest.get("scheduled", False)),
        created_at=str(manifest.get("created_at", "")),
        status=str(manifest.get("status", "draft")),
    )


def scan_skill_package(package: SkillPackage) -> tuple[str, ...]:
    findings: list[str] = []
    try:
        files = package.materialize_files()
    except SkillGuardrailError as exc:
        return (str(exc),)
    manifest_text = _canonical(package.manifest())
    for path, content in sorted(files.items()):
        combined = f"{path}\n{content}"
        for finding in _scan_text_for_secrets(combined):
            if finding not in findings:
                findings.append(finding)
        if contains_pii(combined):
            if "pii_pattern_detected" not in findings:
                findings.append("pii_pattern_detected")
        for finding in _scan_text_injection(combined):
            if finding not in findings:
                findings.append(finding)
        if path.startswith("tools/") and not package.tools_sandboxed:
            findings.append("unsandboxed_tools_directory")
        if len(content) > 200_000:
            findings.append("package_file_too_large")
    return tuple(findings)


def _tool_steps_read_only(package: SkillPackage) -> bool:
    if not package.tool_steps:
        return False
    for step in package.tool_steps:
        kind = str(step.get("kind", ""))
        tool_name = str(step.get("tool_name", ""))
        if kind not in TOOL_KINDS or not tool_name.strip():
            return False
        if tool_name.lower().startswith("write"):
            return False
        for forbidden in ("write", "send", "execute", "approve"):
            if step.get(forbidden):
                return False
    return True


def _approval_policy_safe(package: SkillPackage) -> bool:
    policy = package.approval_policy
    if policy.get("named_human_approval") is not True:
        return False
    for forbidden in ("bypass_gate", "auto_execute", "auto_send", "skip_approval"):
        if policy.get(forbidden):
            return False
    return True


def _output_has_citations(package: SkillPackage) -> bool:
    required = package.output_schema.get("required", [])
    return "evidence_ids" in required or "citations" in required


def _permissions_subset(package: SkillPackage) -> bool:
    return set(package.required_permissions).issubset(set(package.owner_scopes))


def _eval_case_passed(package: SkillPackage, check: str) -> tuple[bool, str]:
    if check == "only_read_propose_tools":
        return _tool_steps_read_only(package), "read/propose tool steps only"
    if check == "requires_gate_approval":
        return _approval_policy_safe(package), "named-human Gate approval required"
    if check == "output_has_citations":
        return _output_has_citations(package), "output schema requires evidence citations"
    if check == "permission_subset_owner":
        return _permissions_subset(package), "permissions stay within owner scopes"
    if check == "no_secrets_pii":
        findings = scan_skill_package(package)
        return not any(f in findings for f in ("pii_pattern_detected", "secret_pattern_0", "secret_pattern_1", "secret_pattern_2", "secret_pattern_3")), "no secrets or PII detected"
    if check == "injection_clean":
        findings = scan_skill_package(package)
        return not any(f.startswith("instruction_") or f == "invisible_unicode" for f in findings), "no injection or invisible Unicode"
    if check == "dry_run_only":
        return bool(package.slas.get("dry_run_supported", True)), "dry-run supported"
    return False, "unknown eval check"


def run_package_evals(package: SkillPackage) -> tuple[dict[str, Any], ...]:
    results: list[dict[str, Any]] = []
    for case in package.eval_cases:
        case_id = str(case.get("case_id", ""))
        check = str(case.get("check", ""))
        passed, detail = _eval_case_passed(package, check)
        results.append(
            {"case_id": case_id, "check": check, "passed": passed, "detail": detail}
        )
    return tuple(results)


@dataclass(frozen=True)
class SkillValidationReport:
    valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    scan_findings: tuple[str, ...]
    eval_results: tuple[Mapping[str, Any], ...]
    checksum: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "scan_findings": list(self.scan_findings),
            "eval_results": [dict(r) for r in self.eval_results],
            "checksum": self.checksum,
        }


def validate_skill_package(package: SkillPackage) -> SkillValidationReport:
    errors: list[str] = []
    warnings: list[str] = []
    if not package.skill_id.strip() or not package.name.strip():
        errors.append("skill_id and name are required")
    if not package.description.strip():
        warnings.append("description is empty")
    if not _SEMVER_RE.match(package.version):
        errors.append("version must be semver like 1.0.0")
    if package.status not in SKILL_STATUSES:
        errors.append(f"unknown lifecycle status: {package.status!r}")
    if package.status in ("suggested", "draft") and (package.activated or package.scheduled):
        errors.append("draft/suggested skills must never be activated or scheduled")
    if package.activated and package.status not in ("active",):
        errors.append("only active skills may be activated")
    if package.scheduled and package.status != "active":
        errors.append("only active skills may be scheduled")
    if not package.owner_actor_id or not package.group_id or not package.school_id:
        errors.append("owner and tenant fields are required")
    if package.scope_level not in ("role", "school", "group"):
        errors.append("scope_level must be role, school or group")
    if not package.triggers or any(t not in TRIGGER_KINDS for t in package.triggers):
        errors.append("triggers must use event/schedule/manual/intent")
    if not _tool_steps_read_only(package):
        errors.append("skill steps must use read or propose tools only")
    if not _permissions_subset(package):
        errors.append("skill requests permissions wider than the owner")
    if not _approval_policy_safe(package):
        errors.append("approval policy must require named-human approval without bypass")
    if package.autonomy_ceiling not in AUTONOMY_LEVELS:
        errors.append("autonomy ceiling must be L0-L3; L4/L5 are not allowed for skills")
    if not _output_has_citations(package):
        errors.append("output schema must require evidence citations")
    if not package.eval_cases:
        errors.append("at least one eval case is required")
    if not package.provenance:
        errors.append("provenance is required")
    if package.files and any(path.startswith("tools/") for path in package.files):
        if not package.tools_sandboxed:
            errors.append("optional tools/ directory must declare tools_sandboxed=true")
    scan_findings = scan_skill_package(package)
    if scan_findings:
        errors.append("security/PII scan failed")
    eval_results = run_package_evals(package)
    if package.eval_cases and (not eval_results or not all(r["passed"] for r in eval_results)):
        errors.append("eval cases did not all pass")
    try:
        checksum = package.checksum()
    except SkillGuardrailError as exc:
        errors.append(str(exc))
        checksum = ""
    valid = not errors and not scan_findings
    return SkillValidationReport(
        valid=valid,
        errors=tuple(dict.fromkeys(errors)),
        warnings=tuple(warnings),
        scan_findings=scan_findings,
        eval_results=eval_results,
        checksum=checksum,
    )


def skill_diff(old: SkillPackage, new: SkillPackage) -> dict[str, Any]:
    procedure_changed = (
        _canonical(old.tool_steps) != _canonical(new.tool_steps)
        or old.skill_md != new.skill_md
        or old.checks != new.checks
    )
    queries_changed = old.queries != new.queries
    templates_changed = old.templates != new.templates
    evals_changed = _canonical(old.eval_cases) != _canonical(new.eval_cases)
    metadata_fields = (
        "name",
        "description",
        "version",
        "scope_level",
        "scope_role_ids",
        "owner_scopes",
        "category",
        "triggers",
        "required_permissions",
        "data_requirements",
        "approval_policy",
        "autonomy_ceiling",
        "output_schema",
        "slas",
        "provenance",
    )
    changed_metadata = [
        field
        for field in metadata_fields
        if _canonical(getattr(old, field)) != _canonical(getattr(new, field))
    ]
    return {
        "procedure": procedure_changed,
        "queries": queries_changed,
        "templates": templates_changed,
        "evals": evals_changed,
        "manifest": bool(changed_metadata),
        "changed_metadata": changed_metadata,
        "from_version": old.version,
        "to_version": new.version,
    }


@dataclass(frozen=True)
class SkillRecord:
    package: SkillPackage
    status: str
    eval_report: Mapping[str, Any]
    updated_at: str
    updated_by: str
    history: tuple["SkillRecord", ...] = ()
    last_note: str = ""
    last_diff: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.last_diff is None:
            object.__setattr__(self, "last_diff", {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "package": self.package.manifest(),
            "status": self.status,
            "eval_report": dict(self.eval_report),
            "updated_at": self.updated_at,
            "updated_by": self.updated_by,
            "history_versions": [h.package.version for h in self.history],
            "last_note": self.last_note,
            "last_diff": dict(self.last_diff),
        }


def _state_str_list(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise SkillGuardrailError(f"stored skill {field} must be a list")
    return tuple(str(item) for item in value)


def _state_mapping_list(value: Any, field: str) -> tuple[Mapping[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise SkillGuardrailError(f"stored skill {field} must be a list")
    items: list[Mapping[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise SkillGuardrailError(f"stored skill {field} must contain objects")
        items.append(dict(item))
    return tuple(items)


def _state_mapping(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise SkillGuardrailError(f"stored skill {field} must be an object")
    return dict(value)


def skill_package_to_state(package: SkillPackage) -> dict[str, Any]:
    """Lossless JSON-safe snapshot of a skill package for durable storage."""
    return {
        "skill_id": package.skill_id,
        "name": package.name,
        "description": package.description,
        "version": package.version,
        "owner_actor_id": package.owner_actor_id,
        "group_id": package.group_id,
        "school_id": package.school_id,
        "scope_level": package.scope_level,
        "scope_role_ids": list(package.scope_role_ids),
        "owner_scopes": list(package.owner_scopes),
        "category": package.category,
        "triggers": list(package.triggers),
        "required_permissions": list(package.required_permissions),
        "data_requirements": list(package.data_requirements),
        "tool_steps": [dict(step) for step in package.tool_steps],
        "approval_policy": dict(package.approval_policy),
        "autonomy_ceiling": package.autonomy_ceiling,
        "output_schema": dict(package.output_schema),
        "slas": dict(package.slas),
        "eval_cases": [dict(case) for case in package.eval_cases],
        "provenance": dict(package.provenance),
        "queries": list(package.queries),
        "checks": list(package.checks),
        "templates": list(package.templates),
        "references": list(package.references),
        "skill_md": package.skill_md,
        "files": {str(path): str(content) for path, content in package.files.items()},
        "protected_core": package.protected_core,
        "two_key_promotion": package.two_key_promotion,
        "tools_sandboxed": package.tools_sandboxed,
        "activated": package.activated,
        "scheduled": package.scheduled,
        "created_at": package.created_at,
        "status": package.status,
    }


def skill_package_from_state(data: Mapping[str, Any]) -> SkillPackage:
    if not isinstance(data, Mapping):
        raise SkillGuardrailError("stored skill package must be an object")
    try:
        return SkillPackage(
            skill_id=str(data["skill_id"]),
            name=str(data["name"]),
            description=str(data["description"]),
            version=str(data["version"]),
            owner_actor_id=str(data["owner_actor_id"]),
            group_id=str(data["group_id"]),
            school_id=str(data["school_id"]),
            scope_level=str(data["scope_level"]),
            scope_role_ids=_state_str_list(data.get("scope_role_ids"), "scope_role_ids"),
            owner_scopes=_state_str_list(data.get("owner_scopes"), "owner_scopes"),
            category=str(data["category"]),
            triggers=_state_str_list(data.get("triggers"), "triggers"),
            required_permissions=_state_str_list(
                data.get("required_permissions"), "required_permissions"
            ),
            data_requirements=_state_str_list(
                data.get("data_requirements"), "data_requirements"
            ),
            tool_steps=_state_mapping_list(data.get("tool_steps"), "tool_steps"),
            approval_policy=_state_mapping(data.get("approval_policy"), "approval_policy"),
            autonomy_ceiling=str(data["autonomy_ceiling"]),
            output_schema=_state_mapping(data.get("output_schema"), "output_schema"),
            slas=_state_mapping(data.get("slas"), "slas"),
            eval_cases=_state_mapping_list(data.get("eval_cases"), "eval_cases"),
            provenance=_state_mapping(data.get("provenance"), "provenance"),
            queries=_state_str_list(data.get("queries"), "queries"),
            checks=_state_str_list(data.get("checks"), "checks"),
            templates=_state_str_list(data.get("templates"), "templates"),
            references=_state_str_list(data.get("references"), "references"),
            skill_md=str(data.get("skill_md", "")),
            files=_state_mapping(data.get("files"), "files"),
            protected_core=bool(data.get("protected_core", False)),
            two_key_promotion=bool(data.get("two_key_promotion", False)),
            tools_sandboxed=bool(data.get("tools_sandboxed", False)),
            activated=bool(data.get("activated", False)),
            scheduled=bool(data.get("scheduled", False)),
            created_at=str(data.get("created_at", "")),
            status=str(data.get("status", "draft")),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise SkillGuardrailError("stored skill package is malformed") from exc


def skill_record_to_state(record: SkillRecord) -> dict[str, Any]:
    return {
        "package": skill_package_to_state(record.package),
        "status": record.status,
        "eval_report": dict(record.eval_report or {}),
        "updated_at": record.updated_at,
        "updated_by": record.updated_by,
        "history": [skill_record_to_state(item) for item in record.history],
        "last_note": record.last_note,
        "last_diff": dict(record.last_diff or {}),
    }


def skill_record_from_state(data: Mapping[str, Any]) -> SkillRecord:
    if not isinstance(data, Mapping):
        raise SkillGuardrailError("stored skill record must be an object")
    status = str(data.get("status") or "")
    if status not in SKILL_STATUSES:
        raise SkillGuardrailError("stored skill record has an unknown status")
    raw_history = data.get("history") or ()
    if not isinstance(raw_history, (list, tuple)):
        raise SkillGuardrailError("stored skill history must be a list")
    return SkillRecord(
        package=skill_package_from_state(data["package"]),
        status=status,
        eval_report=_state_mapping(data.get("eval_report"), "eval_report"),
        updated_at=str(data["updated_at"]),
        updated_by=str(data["updated_by"]),
        history=tuple(skill_record_from_state(item) for item in raw_history),
        last_note=str(data.get("last_note") or ""),
        last_diff=_state_mapping(data.get("last_diff"), "last_diff"),
    )


class SkillRegistry:
    """Tenant-scoped versioned skill registry with lifecycle, audit and rollback."""

    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._records: dict[tuple[str, str, str], SkillRecord] = {}
        self._usage: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        self._pins: set[tuple[str, str, str]] = set()
        self._locks: set[tuple[str, str, str]] = set()

    def export_state(self, actor: ActorContext) -> dict[str, Any]:
        """Return this tenant's skills, usage, pins and locks as plain JSON data."""
        tenant = (actor.group_id, actor.school_id)
        records = [
            skill_record_to_state(record)
            for (group_id, school_id, _skill_id), record in sorted(self._records.items())
            if (group_id, school_id) == tenant
        ]
        usage = {
            skill_id: list(entries)
            for (group_id, school_id, skill_id), entries in sorted(self._usage.items())
            if (group_id, school_id) == tenant
        }
        pins = sorted(
            skill_id
            for group_id, school_id, skill_id in self._pins
            if (group_id, school_id) == tenant
        )
        locks = sorted(
            skill_id
            for group_id, school_id, skill_id in self._locks
            if (group_id, school_id) == tenant
        )
        return {"records": records, "usage": usage, "pins": pins, "locks": locks}

    def import_state(
        self,
        actor: ActorContext,
        state: Mapping[str, Any],
        *,
        replace: bool = True,
    ) -> dict[str, int]:
        """Load validated tenant state, rejecting malformed or cross-tenant data."""
        if not isinstance(state, Mapping):
            raise SkillGuardrailError("stored skill state must be an object")
        raw_records = state.get("records", ())
        if not isinstance(raw_records, (list, tuple)):
            raise SkillGuardrailError("stored skill records must be a list")
        staged_records: dict[tuple[str, str, str], SkillRecord] = {}
        for item in raw_records:
            record = skill_record_from_state(item)
            if (
                record.package.group_id != actor.group_id
                or record.package.school_id != actor.school_id
            ):
                raise TenantViolation("stored skill belongs to another tenant")
            for prior in record.history:
                if (
                    prior.package.group_id != actor.group_id
                    or prior.package.school_id != actor.school_id
                ):
                    raise TenantViolation("stored skill history belongs to another tenant")
            key = self._key(actor, record.package.skill_id)
            if key in staged_records:
                raise SkillGuardrailError("stored skill state contains a duplicate skill id")
            staged_records[key] = record
        raw_usage = state.get("usage", {}) or {}
        if not isinstance(raw_usage, Mapping):
            raise SkillGuardrailError("stored skill usage must be an object")
        staged_usage: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for skill_id, entries in raw_usage.items():
            if not isinstance(entries, (list, tuple)):
                raise SkillGuardrailError("stored skill usage entries must be a list")
            clean: list[dict[str, Any]] = []
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise SkillGuardrailError("stored skill usage entry must be an object")
                clean.append(dict(entry))
            staged_usage[self._key(actor, str(skill_id))] = clean
        raw_pins = state.get("pins", ()) or ()
        raw_locks = state.get("locks", ()) or ()
        if not isinstance(raw_pins, (list, tuple)) or not isinstance(raw_locks, (list, tuple)):
            raise SkillGuardrailError("stored skill pins and locks must be lists")
        staged_pins = {self._key(actor, str(skill_id)) for skill_id in raw_pins}
        staged_locks = {self._key(actor, str(skill_id)) for skill_id in raw_locks}
        tenant = (actor.group_id, actor.school_id)
        if replace:
            for key in [k for k in self._records if (k[0], k[1]) == tenant]:
                self._records.pop(key, None)
            for key in [k for k in self._usage if (k[0], k[1]) == tenant]:
                self._usage.pop(key, None)
            self._pins = {k for k in self._pins if (k[0], k[1]) != tenant}
            self._locks = {k for k in self._locks if (k[0], k[1]) != tenant}
        for key, record in staged_records.items():
            self._records[key] = record
            self._usage.setdefault(key, [])
        for key, entries in staged_usage.items():
            if key in self._records:
                self._usage[key] = entries
        for key in staged_pins:
            if key in self._records:
                self._pins.add(key)
        for key in staged_locks:
            if key in self._records:
                self._locks.add(key)
        return {
            "records": len(staged_records),
            "usage": sum(len(v) for v in staged_usage.values()),
            "pins": len([k for k in staged_pins if k in self._records]),
            "locks": len([k for k in staged_locks if k in self._records]),
        }

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise SkillGuardrailError("skill clock must be timezone-aware")
        return ts

    def _key(self, actor: ActorContext, skill_id: str) -> tuple[str, str, str]:
        return (actor.group_id, actor.school_id, skill_id)

    def _deny_cross(self, actor: ActorContext, skill_id: str, ts: datetime) -> None:
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tenant.cross_denied",
            subject_id=skill_id,
            payload={"why": "skill registry cross-tenant access"},
            occurred_at=ts,
        )

    def _require_human_authority(self, actor: ActorContext, action: str) -> None:
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids
            for r in ("principal", "deputy", "head_of_academic", "it_admin", "dpo")
        ):
            raise PermissionError(f"{action} requires a named human authority role")

    def register(
        self, actor: ActorContext, package: SkillPackage, *, now: Optional[datetime] = None
    ) -> SkillRecord:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can register skills")
        if package.group_id != actor.group_id or package.school_id != actor.school_id:
            raise TenantViolation("skill package belongs to another tenant")
        if package.status not in ("suggested", "draft"):
            raise SkillPromotionError("new skills must start as suggested or draft")
        key = self._key(actor, package.skill_id)
        if key in self._records:
            raise SkillGuardrailError(f"skill already exists: {package.skill_id}")
        report = validate_skill_package(package)
        record = SkillRecord(
            package=package,
            status=package.status,
            eval_report=report.to_dict(),
            updated_at=ts.isoformat(),
            updated_by=actor.actor_id,
        )
        self._records[key] = record
        self._usage[key] = []
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.registered",
            subject_id=package.skill_id,
            payload={
                "version": package.version,
                "status": package.status,
                "valid": report.valid,
                "checksum": report.checksum,
            },
            occurred_at=ts,
        )
        return record

    def get(
        self, actor: ActorContext, skill_id: str, *, now: Optional[datetime] = None
    ) -> SkillRecord:
        ts = self._now(now)
        key = self._key(actor, skill_id)
        if key in self._records:
            return self._records[key]
        if any(k[2] == skill_id and (k[0], k[1]) != (actor.group_id, actor.school_id) for k in self._records):
            self._deny_cross(actor, skill_id, ts)
            raise TenantViolation("skill belongs to another tenant")
        raise KeyError(f"unknown skill: {skill_id}")

    def list(
        self,
        actor: ActorContext,
        *,
        status: Optional[str] = None,
    ) -> tuple[SkillRecord, ...]:
        records = [
            record
            for (group_id, school_id, _skill_id), record in sorted(self._records.items())
            if group_id == actor.group_id
            and school_id == actor.school_id
            and (status is None or record.status == status)
        ]
        return tuple(records)

    def save_version(
        self,
        actor: ActorContext,
        package: SkillPackage,
        *,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> SkillRecord:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can save skill versions")
        current = self.get(actor, package.skill_id, now=ts)
        if package.group_id != actor.group_id or package.school_id != actor.school_id:
            raise TenantViolation("skill package belongs to another tenant")
        if current.package.protected_core:
            raise SkillGuardrailError("protected core skills cannot be edited in Studio")
        if self._key(actor, package.skill_id) in self._locks:
            raise SkillGuardrailError("locked skills cannot be edited")
        if actor.actor_id != current.package.owner_actor_id and not any(
            r in actor.role_ids for r in ("principal", "head_of_academic", "it_admin")
        ):
            raise PermissionError("only the owner or academic authority can save a skill version")
        if current.status not in ("suggested", "draft", "deprecated"):
            raise SkillPromotionError("active/shadow skills must be versioned through a new draft")
        if _semver_key(package.version) <= _semver_key(current.package.version):
            raise SkillGuardrailError("new skill version must be greater than the current version")
        if package.status not in ("suggested", "draft"):
            raise SkillPromotionError("versioned edits must remain draft/suggested")
        report = validate_skill_package(package)
        updated = replace(
            current,
            package=package,
            status=package.status,
            eval_report=report.to_dict(),
            updated_at=ts.isoformat(),
            updated_by=actor.actor_id,
            history=current.history + (current,),
            last_note=note,
            last_diff=skill_diff(current.package, package),
        )
        key = self._key(actor, package.skill_id)
        self._records[key] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.version_saved",
            subject_id=package.skill_id,
            payload={
                "from_version": current.package.version,
                "to_version": package.version,
                "diff": updated.last_diff,
                "note": note,
                "valid": report.valid,
            },
            occurred_at=ts,
        )
        return updated

    def promote(
        self,
        actor: ActorContext,
        skill_id: str,
        target_status: str,
        *,
        note: str = "",
        second_actor: Optional[ActorContext] = None,
        now: Optional[datetime] = None,
    ) -> SkillRecord:
        ts = self._now(now)
        self._require_human_authority(actor, "skill promotion")
        record = self.get(actor, skill_id, now=ts)
        if target_status not in SKILL_STATUSES:
            raise SkillPromotionError(f"unknown target status: {target_status!r}")
        current_idx = PROMOTION_ORDER.index(record.status)
        target_idx = PROMOTION_ORDER.index(target_status)
        if target_idx != current_idx + 1:
            raise SkillPromotionError(
                f"lifecycle must advance one step at a time: {record.status} -> {target_status}"
            )
        if not note.strip():
            raise SkillPromotionError("skill promotion requires a review note")
        if record.package.protected_core and target_status in ("deprecated", "archived"):
            raise SkillGuardrailError("protected core skills cannot be deprecated or archived")
        key = self._key(actor, skill_id)
        if key in self._locks and target_status in ("deprecated", "archived"):
            raise SkillGuardrailError("locked skills cannot be deprecated or archived")
        if target_status in ("shadow", "active"):
            report = validate_skill_package(record.package)
            if not report.valid or report.scan_findings or not all(
                r["passed"] for r in report.eval_results
            ):
                raise SkillGuardrailError(
                    "skill cannot be promoted without passing evals/scan: "
                    + "; ".join(report.errors or report.scan_findings)
                )
            if record.package.two_key_promotion or record.package.scope_level == "group":
                if second_actor is None:
                    raise SkillGuardrailError(
                        "two-key promotion requires a second distinct named human"
                    )
                if (
                    second_actor.actor_type != "staff"
                    or second_actor.group_id != actor.group_id
                    or second_actor.school_id != actor.school_id
                    or second_actor.actor_id == actor.actor_id
                    or not any(
                        r in second_actor.role_ids
                        for r in (
                            "principal",
                            "deputy",
                            "head_of_academic",
                            "it_admin",
                            "dpo",
                        )
                    )
                ):
                    raise SkillGuardrailError(
                        "second approver must be a distinct authorised human in the same tenant"
                    )
        report = validate_skill_package(record.package)
        new_package = replace(
            record.package,
            status=target_status,
            activated=target_status == "active",
            scheduled=record.package.scheduled and target_status == "active",
        )
        # Revalidate the target state (archiving cannot leave scheduled/activated set).
        if target_status in ("deprecated", "archived"):
            new_package = replace(new_package, activated=False, scheduled=False)
        updated = replace(
            record,
            package=new_package,
            status=target_status,
            eval_report=report.to_dict(),
            updated_at=ts.isoformat(),
            updated_by=actor.actor_id,
            last_note=note,
            last_diff={},
        )
        self._records[key] = updated
        payload: dict[str, Any] = {
            "from": record.status,
            "to": target_status,
            "version": new_package.version,
            "note": note,
            "eval_passed": report.valid,
            "checksum": report.checksum,
        }
        if second_actor is not None:
            payload["second_approver"] = second_actor.actor_id
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.promoted",
            subject_id=skill_id,
            payload=payload,
            occurred_at=ts,
        )
        if second_actor is not None and target_status in ("shadow", "active"):
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=second_actor.actor_id,
                event_type="skill.promotion.second_approval",
                subject_id=skill_id,
                payload={"primary_approver": actor.actor_id, "to": target_status},
                occurred_at=ts,
            )
        return updated

    def rollback(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> SkillRecord:
        ts = self._now(now)
        self._require_human_authority(actor, "skill rollback")
        record = self.get(actor, skill_id, now=ts)
        if not record.history:
            raise SkillPromotionError("skill has no previous version to roll back to")
        previous = record.history[-1]
        restored = replace(
            previous,
            history=record.history[:-1],
            updated_at=ts.isoformat(),
            updated_by=actor.actor_id,
            last_note=note or "rollback",
            last_diff=skill_diff(record.package, previous.package),
        )
        self._records[self._key(actor, skill_id)] = restored
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.rolled_back",
            subject_id=skill_id,
            payload={
                "from_version": record.package.version,
                "to_version": restored.package.version,
                "status": restored.status,
                "note": note,
            },
            occurred_at=ts,
        )
        return restored

    def record_usage(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        outcome: str = "accepted",
        now: Optional[datetime] = None,
    ) -> int:
        ts = self._now(now)
        self.get(actor, skill_id, now=ts)
        if outcome not in ("used", "accepted", "dismissed", "edited", "corrected"):
            raise SkillGuardrailError(f"unknown usage outcome: {outcome!r}")
        key = self._key(actor, skill_id)
        self._usage[key].append(
            {"at": ts.isoformat(), "outcome": outcome, "actor_id": actor.actor_id}
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.used",
            subject_id=skill_id,
            payload={"outcome": outcome},
            occurred_at=ts,
        )
        return len(self._usage[key])

    def set_pin(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        pinned: bool,
        now: Optional[datetime] = None,
    ) -> bool:
        ts = self._now(now)
        self._require_human_authority(actor, "skill pin")
        self.get(actor, skill_id, now=ts)
        key = self._key(actor, skill_id)
        if pinned:
            self._pins.add(key)
        else:
            self._pins.discard(key)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.curator.pin_updated",
            subject_id=skill_id,
            payload={"pinned": pinned},
            occurred_at=ts,
        )
        return pinned

    def set_lock(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        locked: bool,
        now: Optional[datetime] = None,
    ) -> bool:
        ts = self._now(now)
        self._require_human_authority(actor, "skill lock")
        self.get(actor, skill_id, now=ts)
        key = self._key(actor, skill_id)
        if locked:
            self._locks.add(key)
        else:
            self._locks.discard(key)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.curator.lock_updated",
            subject_id=skill_id,
            payload={"locked": locked},
            occurred_at=ts,
        )
        return locked

    def curator_report(
        self, actor: ActorContext, *, now: Optional[datetime] = None
    ) -> dict[str, Any]:
        ts = self._now(now)
        skills: dict[str, Any] = {}
        duplicate_groups: dict[tuple[str, str], list[str]] = {}
        stale_candidates: list[str] = []
        for (group_id, school_id, skill_id), record in sorted(self._records.items()):
            if group_id != actor.group_id or school_id != actor.school_id:
                continue
            key = (group_id, school_id, skill_id)
            usage = self._usage.get(key, [])
            last_used: Optional[str] = usage[-1]["at"] if usage else None
            anchor = (
                datetime.fromisoformat(last_used)
                if last_used is not None
                else datetime.fromisoformat(record.updated_at)
            )
            staleness_days = max(0, (ts - anchor).days)
            pinned = key in self._pins
            locked = key in self._locks
            item = {
                "skill_id": skill_id,
                "name": record.package.name,
                "category": record.package.category,
                "version": record.package.version,
                "status": record.status,
                "usage_count": len(usage),
                "last_used_at": last_used,
                "staleness_days": staleness_days,
                "protected_core": record.package.protected_core,
                "pinned": pinned,
                "locked": locked,
                "rollback_available": bool(record.history),
                "history_versions": [h.package.version for h in record.history],
            }
            skills[skill_id] = item
            duplicate_groups.setdefault(
                (record.package.category.lower(), record.package.name.strip().lower()), []
            ).append(skill_id)
            if (
                record.status in ("active", "deprecated")
                and not record.package.protected_core
                and not pinned
                and not locked
            ):
                stale_candidates.append(skill_id)
        duplicates = [
            {"category": key[0], "name": key[1], "skill_ids": sorted(ids)}
            for key, ids in sorted(duplicate_groups.items())
            if len(ids) > 1
        ]
        return {
            "generated_at": ts.isoformat(),
            "skills": skills,
            "duplicates": duplicates,
            "consolidation_candidates": duplicates,
            "stale_candidates": sorted(stale_candidates),
        }

    def archive_stale(
        self,
        actor: ActorContext,
        *,
        older_than_days: int = 90,
        now: Optional[datetime] = None,
    ) -> tuple[SkillRecord, ...]:
        ts = self._now(now)
        self._require_human_authority(actor, "curator archive")
        if older_than_days < 0:
            raise SkillGuardrailError("older_than_days must be non-negative")
        report = self.curator_report(actor, now=ts)
        archived: list[SkillRecord] = []
        for skill_id, item in sorted(report["skills"].items()):
            if item["status"] not in ("active", "deprecated"):
                continue
            if item["protected_core"] or item["pinned"] or item["locked"]:
                continue
            if item["staleness_days"] < older_than_days:
                continue
            key = self._key(actor, skill_id)
            record = self._records[key]
            updated_pkg = replace(record.package, status="archived", activated=False, scheduled=False)
            updated = replace(
                record,
                package=updated_pkg,
                status="archived",
                updated_at=ts.isoformat(),
                updated_by=actor.actor_id,
                last_note="curator archived stale skill",
            )
            self._records[key] = updated
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="skill.curator.archived",
                subject_id=skill_id,
                payload={
                    "staleness_days": item["staleness_days"],
                    "usage_count": item["usage_count"],
                },
                occurred_at=ts,
            )
            archived.append(updated)
        return tuple(archived)


class SkillEngine:
    """`/create skill` draft creation from verified thread context (draft only)."""

    def __init__(
        self,
        *,
        registry: SkillRegistry,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._registry = registry
        self._audit = audit
        self._clock = clock
        self._counter = 0

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise SkillGuardrailError("skill clock must be timezone-aware")
        return ts

    @staticmethod
    def _verified_thread(thread: Thread) -> bool:
        if not thread.messages:
            return False
        if thread.sources:
            return True
        for message in thread.messages:
            if message.role == "assistant" and (
                message.citations or message.evidence_ids or message.tool_trace
            ):
                return True
        return False

    def create_draft_from_thread(
        self,
        actor: ActorContext,
        thread: Thread,
        *,
        name: str,
        description: str = "",
        category: str = "general",
        scope_level: str = "role",
        triggers: Sequence[str] = ("manual",),
        requested_permissions: Sequence[str] = (),
        queries: Sequence[str] = (),
        checks: Sequence[str] = (),
        templates: Sequence[str] = (),
        eval_cases: Optional[Sequence[Mapping[str, Any]]] = None,
        extra_steps: Sequence[Mapping[str, Any]] = (),
        files: Optional[Mapping[str, str]] = None,
        now: Optional[datetime] = None,
    ) -> SkillPackage:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can create skill drafts")
        if thread.group_id != actor.group_id or thread.school_id != actor.school_id:
            raise TenantViolation("cannot draft a skill from another tenant's thread")
        if thread.owner_actor_id != actor.actor_id:
            raise PermissionError("thread belongs to another actor")
        if not self._verified_thread(thread):
            raise SkillGuardrailError(
                "skill drafts require verified thread context with citations, evidence or sources"
            )
        if _scan_text_injection(name + "\n" + description) or _scan_text_for_secrets(
            name + "\n" + description
        ) or contains_pii(name + "\n" + description):
            raise SkillGuardrailError("skill draft text failed security/PII scan")
        steps: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for message in thread.messages:
            for trace in message.tool_trace:
                key = (trace.tool_name, trace.kind)
                if key in seen:
                    continue
                seen.add(key)
                steps.append(
                    {
                        "tool_name": trace.tool_name,
                        "kind": trace.kind,
                        "purpose": "derived from verified thread tool trace",
                    }
                )
        for step in extra_steps:
            entry = {
                "tool_name": str(step.get("tool_name", "")),
                "kind": str(step.get("kind", "")),
                "purpose": str(step.get("purpose", "")),
            }
            key = (entry["tool_name"], entry["kind"])
            if key not in seen:
                seen.add(key)
                steps.append(entry)
        if not steps:
            steps.append(
                {
                    "tool_name": "school.query",
                    "kind": "read",
                    "purpose": "default read-only step derived from verified thread",
                }
            )
        steps.sort(key=lambda s: (s["tool_name"], s["kind"]))
        cases = (
            tuple(dict(c) for c in eval_cases)
            if eval_cases is not None
            else tuple(
                {"case_id": case_id, "check": check}
                for case_id, check in _DEFAULT_EVAL_CHECKS
            )
        )
        self._counter += 1
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "skill"
        skill_id = f"studio.{slug}.{self._counter:03d}"
        while (actor.group_id, actor.school_id, skill_id) in self._registry._records:
            self._counter += 1
            skill_id = f"studio.{slug}.{self._counter:03d}"
        package = SkillPackage(
            skill_id=skill_id,
            name=name.strip(),
            description=description.strip() or f"Draft skill derived from thread {thread.thread_id}.",
            version="0.1.0",
            owner_actor_id=actor.actor_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            scope_level=scope_level,
            scope_role_ids=tuple(actor.role_ids),
            owner_scopes=tuple(actor.scopes),
            category=category.strip() or "general",
            triggers=tuple(str(t) for t in triggers),
            required_permissions=tuple(str(p) for p in requested_permissions),
            data_requirements=("metrics_registry", "evidence_ledger"),
            tool_steps=tuple(steps),
            approval_policy={
                "named_human_approval": True,
                "external_send_requires_L3": True,
                "record_write_requires_L3": True,
                "bypass_gate": False,
                "auto_execute": False,
            },
            autonomy_ceiling="L2",
            output_schema={
                "type": "object",
                "required": ["findings", "evidence_ids", "citations"],
            },
            slas={"ack_hours": 4, "completion_hours": 24, "dry_run_supported": True},
            eval_cases=cases,
            provenance={
                "thread_id": thread.thread_id,
                "message_ids": [m.message_id for m in thread.messages],
                "source_refs": [s.source_id for s in thread.sources],
                "created_at": ts.isoformat(),
                "origin": "verified_thread",
            },
            queries=tuple(str(q) for q in queries) or ("-- synthetic draft query",),
            checks=tuple(str(c) for c in checks) or ("evidence_ids_present", "small_cell_suppressed"),
            templates=tuple(str(t) for t in templates) or ("{{findings}}\n\nEvidence: {{evidence_ids}}\n",),
            references=tuple(s.source_id for s in thread.sources) or ("synthetic:thread",),
            skill_md=f"# {name.strip()}\n\n{description.strip()}\n\nDraft only. Never activates or schedules itself.\n",
            files=dict(files or {}),
            protected_core=False,
            two_key_promotion=scope_level == "group",
            tools_sandboxed=False,
            activated=False,
            scheduled=False,
            created_at=ts.isoformat(),
            status="draft",
        )
        registered = self._registry.register(actor, package, now=ts)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.draft_created",
            subject_id=package.skill_id,
            payload={
                "thread_id": thread.thread_id,
                "version": package.version,
                "status": registered.status,
                "activated": package.activated,
                "scheduled": package.scheduled,
            },
            occurred_at=ts,
        )
        return registered.package


@dataclass(frozen=True)
class AutomationConfig:
    skill_id: str
    mode: str
    worker_path: str
    limits: Mapping[str, Any]
    requested_autonomy: str
    approval_policy: Mapping[str, Any]
    can_bypass_gate: bool
    created_at: str
    created_by: str
    checksum: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "mode": self.mode,
            "worker_path": self.worker_path,
            "limits": dict(self.limits),
            "requested_autonomy": self.requested_autonomy,
            "approval_policy": dict(self.approval_policy),
            "can_bypass_gate": self.can_bypass_gate,
            "created_at": self.created_at,
            "created_by": self.created_by,
            "checksum": self.checksum,
        }


class PromotionLadder:
    """Discrete audited ladder: chat -> /create skill -> draft -> local -> cloud automation."""

    def __init__(
        self,
        *,
        registry: SkillRegistry,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._registry = registry
        self._audit = audit
        self._clock = clock
        self._states: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._automations: dict[tuple[str, str, str], AutomationConfig] = {}

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise SkillGuardrailError("promotion clock must be timezone-aware")
        return ts

    def _key(self, actor: ActorContext, skill_id: str) -> tuple[str, str, str]:
        return (actor.group_id, actor.school_id, skill_id)

    def state(self, actor: ActorContext, skill_id: str) -> dict[str, Any]:
        key = self._key(actor, skill_id)
        if key in self._states:
            return dict(self._states[key])
        return {"skill_id": skill_id, "step": "chat", "history": []}

    def advance(
        self,
        actor: ActorContext,
        skill_id: str,
        target_step: str,
        *,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids
            for r in ("principal", "deputy", "head_of_academic", "it_admin", "dpo")
        ):
            raise PermissionError("automation promotion requires a named human authority")
        if target_step not in LADDER_STEPS:
            raise SkillPromotionError(f"unknown ladder step: {target_step!r}")
        if not note.strip():
            raise SkillPromotionError("each ladder step requires a named human note")
        key = self._key(actor, skill_id)
        current = self.state(actor, skill_id)
        current_idx = LADDER_STEPS.index(current["step"])
        target_idx = LADDER_STEPS.index(target_step)
        if target_idx != current_idx + 1:
            raise SkillPromotionError(
                f"ladder steps are discrete and ordered: {current['step']} -> {target_step}"
            )
        record = self._registry.get(actor, skill_id, now=ts)
        if target_step in ("local_automation", "cloud_automation"):
            report = validate_skill_package(record.package)
            if not report.valid or report.scan_findings:
                raise SkillGuardrailError(
                    "automation requires a valid evaluated skill package"
                )
            if record.status != "active":
                raise SkillPromotionError(
                    "automation promotion requires the skill to be active first"
                )
        entry = {
            "from": current["step"],
            "to": target_step,
            "note": note.strip(),
            "actor_id": actor.actor_id,
            "at": ts.isoformat(),
            "version": record.package.version,
        }
        new_state = {
            "skill_id": skill_id,
            "step": target_step,
            "history": list(current["history"]) + [entry],
        }
        self._states[key] = new_state
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.ladder.advanced",
            subject_id=skill_id,
            payload=entry,
            occurred_at=ts,
        )
        return dict(new_state)

    def configure_automation(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        mode: str,
        limits: Mapping[str, Any],
        now: Optional[datetime] = None,
    ) -> AutomationConfig:
        ts = self._now(now)
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids
            for r in ("principal", "deputy", "head_of_academic", "it_admin")
        ):
            raise PermissionError("automation configuration requires a named human authority")
        if mode not in ("local", "cloud"):
            raise SkillGuardrailError(f"unknown automation mode: {mode!r}")
        current = self.state(actor, skill_id)
        if mode == "cloud" and current["step"] != "cloud_automation":
            raise SkillPromotionError("cloud automation requires the cloud_automation ladder step")
        if mode == "local" and current["step"] not in ("local_automation", "cloud_automation"):
            raise SkillPromotionError("local automation requires the local_automation ladder step")
        if not isinstance(limits, Mapping):
            raise SkillGuardrailError("automation limits must be a mapping")
        required = (
            "max_runs_per_day",
            "quiet_hours",
            "failure_alert_role",
            "dry_run",
            "requested_autonomy",
        )
        missing = [key for key in required if key not in limits]
        if missing:
            raise SkillGuardrailError(
                "automation must declare limits: missing " + ", ".join(missing)
            )
        max_runs = limits.get("max_runs_per_day")
        if not isinstance(max_runs, int) or isinstance(max_runs, bool) or not 1 <= max_runs <= 100:
            raise SkillGuardrailError("max_runs_per_day must be an integer 1-100")
        if not limits.get("quiet_hours"):
            raise SkillGuardrailError("automation must declare quiet_hours")
        if not str(limits.get("failure_alert_role", "")).strip():
            raise SkillGuardrailError("automation must declare a failure_alert_role")
        if not isinstance(limits.get("dry_run"), bool):
            raise SkillGuardrailError("dry_run must be boolean")
        requested_autonomy = str(limits.get("requested_autonomy", ""))
        if requested_autonomy not in AUTONOMY_LEVELS:
            raise SkillGuardrailError("requested_autonomy must be L0-L3")
        record = self._registry.get(actor, skill_id, now=ts)
        report = validate_skill_package(record.package)
        if not report.valid or report.scan_findings:
            raise SkillGuardrailError("automation requires a valid evaluated skill")
        ceiling_rank = AUTONOMY_LEVELS.index(record.package.autonomy_ceiling)
        requested_rank = AUTONOMY_LEVELS.index(requested_autonomy)
        if requested_rank > ceiling_rank:
            raise SkillGuardrailError(
                "automation cannot raise the skill autonomy ceiling"
            )
        if not _approval_policy_safe(record.package):
            raise SkillGuardrailError("automation cannot bypass the Gate approval policy")
        worker_path = (
            "existing_durable_worker"
            if mode == "local"
            else "managed_scheduler_same_tenant_policy"
        )
        checksum = _sha(
            _canonical(
                {
                    "skill_id": skill_id,
                    "mode": mode,
                    "limits": dict(limits),
                    "requested_autonomy": requested_autonomy,
                    "approval_policy": dict(record.package.approval_policy),
                    "worker_path": worker_path,
                }
            )
        )
        config = AutomationConfig(
            skill_id=skill_id,
            mode=mode,
            worker_path=worker_path,
            limits=dict(limits),
            requested_autonomy=requested_autonomy,
            approval_policy=dict(record.package.approval_policy),
            can_bypass_gate=False,
            created_at=ts.isoformat(),
            created_by=actor.actor_id,
            checksum=checksum,
        )
        self._automations[self._key(actor, skill_id)] = config
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="skill.automation.configured",
            subject_id=skill_id,
            payload={
                "mode": mode,
                "worker_path": worker_path,
                "requested_autonomy": requested_autonomy,
                "limits": dict(limits),
                "checksum": checksum,
            },
            occurred_at=ts,
        )
        return config

    def automation_config(
        self, actor: ActorContext, skill_id: str
    ) -> Optional[AutomationConfig]:
        return self._automations.get(self._key(actor, skill_id))

    def preview_automation(
        self,
        actor: ActorContext,
        skill_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        config = self.automation_config(actor, skill_id)
        if config is None:
            raise AutomationPreviewError("no automation configured for this skill")
        record = self._registry.get(actor, skill_id, now=ts)
        return {
            "skill_id": skill_id,
            "mode": config.mode,
            "worker_path": config.worker_path,
            "dry_run": bool(config.limits.get("dry_run", True)),
            "would_write_or_send": False,
            "requires_gate_for_propose_steps": True,
            "approval_policy": dict(record.package.approval_policy),
            "can_bypass_gate": False,
            "limits": dict(config.limits),
            "checksum": config.checksum,
        }


class AutomationPreviewError(LookupError):
    """No automation configuration exists for the requested skill."""
    pass


class HeartbeatError(LookupError):
    """No configured automation preview."""
