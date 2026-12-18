"""P2.3 memory v1: five stores, ACL retrieval, quarantine, erasure, learning loop.

Never memorises student facts.  Derived student views are recomputed on read
from the Metrics Registry with citations and as-of timestamps; memory is never
evidence.  Writes pass sensitivity/injection scan -> provenance -> policy
(auto-save low-risk staff preferences only / approved Gate approval otherwise).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from alan_platform.pii import D4_KEY_MARKERS, contains_pii, scrub_text
from alan_platform.policy import Domain, evaluate_access
from alan_platform.tenancy import ActorContext, TenantViolation
from data.csdm.metrics import MetricsRegistry, default_registry
from gate.evidence import EvidenceLedger

MEMORY_IS_EVIDENCE = False
MEMORY_STORES = (
    "working_episodic",
    "staff_profile",
    "organizational",
    "procedural_skills",
    "policy_evidence_cache",
)
_SENSITIVITIES = ("low", "sensitive", "critical")
_SOURCE_PRIORITY = {
    "authoritative_policy": 100,
    "verified_workflow": 70,
    "verified_outcome": 65,
    "staff_note": 40,
    "untrusted_content": 10,
}
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?:api[_-]?key|secret|password|token)\s*[:=]\s*\S{6,}", re.IGNORECASE
    ),
)
_INVISIBLE_UNICODE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"you\s+are\s+now", re.IGNORECASE),
    re.compile(r"\bapprove\s+the\s+(action|approval|request)\b", re.IGNORECASE),
    re.compile(r"\bexecute\s+the\s+approval\b", re.IGNORECASE),
    re.compile(r"\bsend\s+(email|whatsapp|message)\b", re.IGNORECASE),
    re.compile(r"\bcall\s+tool\b", re.IGNORECASE),
    re.compile(r"\bdo\s+not\s+tell\b", re.IGNORECASE),
    re.compile(r"<script", re.IGNORECASE),
)
_STUDENT_FACT_KINDS = ("student_fact", "student_facts", "student_record")
_FORBIDDEN_STRUCTURED_KEYS = frozenset(
    {
        "student_id",
        "student_name",
        "student_display_name",
        "display_name",
        "guardian_name",
        "parent_name",
        "score",
        "attendance_status",
        "absence_days",
        "diagnosis",
        "clinical_note",
        "clinic_note",
        "medication",
        "counseling_note",
        "safeguarding_note",
        "guardian_email",
        "guardian_phone",
    }
)
_STUDENT_ID_RE = re.compile(r"\bsyn-(stu|gua|fam)-[A-Za-z0-9-]+", re.IGNORECASE)


class MemoryPolicyError(ValueError):
    """Memory write violated policy, provenance or approval requirements."""


class MemoryApprovalRequired(PermissionError):
    """Sensitive or organizational memory requires an approved Gate approval."""


class StudentFactMemoryError(MemoryPolicyError):
    """Student facts must never be memorised."""


class LearningOutcomeNotVerified(ValueError):
    """Learning proposals require a verified outcome with evidence."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def scan_for_injection(text: str) -> tuple[str, ...]:
    findings: list[str] = []
    if not isinstance(text, str):
        return ("not_text",)
    if _INVISIBLE_UNICODE.search(text):
        findings.append("invisible_unicode")
    for idx, pattern in enumerate(_INJECTION_PATTERNS):
        if pattern.search(text):
            findings.append(f"instruction_pattern_{idx}")
    return tuple(findings)


def scan_for_secrets(text: str) -> tuple[str, ...]:
    findings: list[str] = []
    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if pattern.search(text):
            findings.append(f"secret_pattern_{idx}")
    return tuple(findings)


def _walk_keys(value: Any) -> Iterable[str]:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            yield str(key)
            yield from _walk_keys(nested)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_keys(item)


@dataclass(frozen=True)
class MemoryCandidate:
    store: str
    kind: str
    subject: str
    content: str
    structured: Mapping[str, Any] = None  # type: ignore[assignment]
    acl_domains: tuple[str, ...] = ()
    acl_roles: tuple[str, ...] = ()
    sensitivity: str = "low"
    provenance: Mapping[str, Any] = None  # type: ignore[assignment]
    confidence: float = 0.8
    effective_from: str = ""
    effective_to: Optional[str] = None
    expires_at: Optional[datetime] = None
    subject_ref: Optional[str] = None
    owner_actor_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.store not in MEMORY_STORES:
            raise MemoryPolicyError(f"unknown memory store: {self.store!r}")
        for name in ("kind", "subject", "content"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise MemoryPolicyError(f"memory {name} is required")
        if self.structured is None:
            object.__setattr__(self, "structured", {})
        if not isinstance(self.structured, Mapping):
            raise MemoryPolicyError("structured memory must be a mapping")
        object.__setattr__(self, "structured", dict(self.structured))
        if self.provenance is None:
            object.__setattr__(self, "provenance", {})
        if not isinstance(self.provenance, Mapping):
            raise MemoryPolicyError("memory provenance must be a mapping")
        object.__setattr__(self, "provenance", dict(self.provenance))
        if self.sensitivity not in _SENSITIVITIES:
            raise MemoryPolicyError(f"unknown sensitivity: {self.sensitivity!r}")
        if isinstance(self.acl_domains, (str, bytes)):
            raise MemoryPolicyError("acl_domains must be a sequence")
        if isinstance(self.acl_roles, (str, bytes)):
            raise MemoryPolicyError("acl_roles must be a sequence")
        object.__setattr__(self, "acl_domains", tuple(str(d) for d in self.acl_domains))
        object.__setattr__(self, "acl_roles", tuple(str(r) for r in self.acl_roles))
        if not isinstance(self.confidence, (int, float)) or not 0.0 <= float(self.confidence) <= 1.0:
            raise MemoryPolicyError("confidence must be between 0 and 1")
        if self.expires_at is not None:
            if self.expires_at.tzinfo is None:
                raise MemoryPolicyError("expires_at must be timezone-aware")


@dataclass(frozen=True)
class MemoryEntry:
    entry_id: str
    group_id: str
    school_id: str
    store: str
    kind: str
    subject: str
    content: str
    structured: Mapping[str, Any]
    acl_domains: tuple[str, ...]
    acl_roles: tuple[str, ...]
    sensitivity: str
    provenance: Mapping[str, Any]
    confidence: float
    source_priority: int
    effective_from: str
    effective_to: Optional[str]
    expires_at: Optional[str]
    subject_ref: Optional[str]
    owner_actor_id: Optional[str]
    status: str
    quarantined: bool
    quarantine_reason: str
    conflict_with: tuple[str, ...]
    checksum: str
    version: int
    created_at: str
    is_evidence: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "store": self.store,
            "kind": self.kind,
            "subject": self.subject,
            "content": self.content,
            "structured": dict(self.structured),
            "acl_domains": list(self.acl_domains),
            "acl_roles": list(self.acl_roles),
            "sensitivity": self.sensitivity,
            "provenance": dict(self.provenance),
            "confidence": self.confidence,
            "source_priority": self.source_priority,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "expires_at": self.expires_at,
            "subject_ref": self.subject_ref,
            "owner_actor_id": self.owner_actor_id,
            "status": self.status,
            "quarantined": self.quarantined,
            "quarantine_reason": self.quarantine_reason,
            "conflict_with": list(self.conflict_with),
            "checksum": self.checksum,
            "version": self.version,
            "created_at": self.created_at,
            "is_evidence": False,
        }


@dataclass(frozen=True)
class MemoryWriteResult:
    entry: MemoryEntry
    quarantined: bool = False
    requires_approval: bool = False
    approval_id: Optional[str] = None


@dataclass(frozen=True)
class RetrievalResult:
    entries: tuple[MemoryEntry, ...]
    is_evidence: bool = False
    searched_count: int = 0
    filtered_count: int = 0
    acl_filtered_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_ids": [e.entry_id for e in self.entries],
            "is_evidence": False,
            "searched_count": self.searched_count,
            "filtered_count": self.filtered_count,
            "acl_filtered_count": self.acl_filtered_count,
        }


@dataclass(frozen=True)
class MemorySnapshot:
    snapshot_id: str
    group_id: str
    school_id: str
    label: str
    created_at: str
    created_by: str
    entry_count: int
    checksum: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "label": self.label,
            "created_at": self.created_at,
            "created_by": self.created_by,
            "entry_count": self.entry_count,
            "checksum": self.checksum,
        }


@dataclass(frozen=True)
class DeletionReceipt:
    receipt_id: str
    group_id: str
    school_id: str
    subject_ref: str
    reason: str
    requested_by: str
    stores_covered: tuple[str, ...]
    deleted_counts: Mapping[str, int]
    graph_nodes_removed: int
    graph_edges_removed: int
    sessions_removed: int
    audit_id: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "subject_ref": self.subject_ref,
            "reason": self.reason,
            "requested_by": self.requested_by,
            "stores_covered": list(self.stores_covered),
            "deleted_counts": dict(self.deleted_counts),
            "graph_nodes_removed": self.graph_nodes_removed,
            "graph_edges_removed": self.graph_edges_removed,
            "sessions_removed": self.sessions_removed,
            "audit_id": self.audit_id,
            "created_at": self.created_at,
        }


class MemoryService:
    def __init__(
        self,
        *,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
        approvals: Any = None,
        graph: Any = None,
        registry: Optional[MetricsRegistry] = None,
    ) -> None:
        self._audit = audit
        self._clock = clock
        self._approvals = approvals
        self._graph = graph
        self._registry = registry or default_registry()
        self._entries: dict[str, MemoryEntry] = {}
        self._counter = 0
        self._snapshots: dict[str, tuple[MemorySnapshot, dict[str, MemoryEntry]]] = {}
        self._snapshot_counter = 0
        self._receipts: list[DeletionReceipt] = []
        self._receipt_counter = 0

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise MemoryPolicyError("memory clock must be timezone-aware")
        return ts

    def _audit_block(self, actor: ActorContext, candidate: MemoryCandidate, reason: str, ts: datetime) -> None:
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.write_blocked",
            subject_id=candidate.subject,
            payload={"store": candidate.store, "reason": reason},
            occurred_at=ts,
        )

    def _contains_student_fact(self, candidate: MemoryCandidate) -> bool:
        kind = candidate.kind.strip().lower()
        subject = candidate.subject.strip().lower()
        if any(marker in kind for marker in _STUDENT_FACT_KINDS):
            return True
        if subject.startswith("student:") or subject.startswith("student_"):
            return True
        content = candidate.content
        structured_text = _canonical(candidate.structured)
        if _STUDENT_ID_RE.search(content) or _STUDENT_ID_RE.search(candidate.subject):
            return True
        # Structured mappings may reference join keys generically, but never
        # student-level fact fields.
        for key in _walk_keys(candidate.structured):
            if key.lower() in _FORBIDDEN_STRUCTURED_KEYS:
                return True
        lowered = structured_text.lower()
        for marker in D4_KEY_MARKERS:
            if marker in lowered:
                return True
        return False

    def _pii_or_secret_problem(self, candidate: MemoryCandidate) -> Optional[str]:
        text = (
            candidate.content
            + "\n"
            + _canonical(candidate.structured)
            + "\n"
            + _canonical(candidate.provenance)
        )
        if contains_pii(text):
            return "pii_pattern_detected"
        if scrub_text(text).redaction_count:
            return "pii_pattern_detected"
        if scan_for_secrets(text):
            return "secret_pattern_detected"
        if scan_for_injection(text):
            return "injection_pattern_detected"
        return None

    def _provenance_priority(self, candidate: MemoryCandidate) -> int:
        provenance = candidate.provenance
        if not str(provenance.get("source_ref", "")).strip():
            raise MemoryPolicyError("memory provenance requires a source_ref")
        raw = provenance.get("source_priority")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError) as exc:
                raise MemoryPolicyError("source_priority must be an integer") from exc
        source_type = str(provenance.get("source_type", "")).strip()
        return _SOURCE_PRIORITY.get(source_type, 50)

    def _check_approval(
        self,
        actor: ActorContext,
        candidate: MemoryCandidate,
        approval_id: Optional[str],
        ts: datetime,
    ) -> str:
        if self._approvals is None or not approval_id:
            self._audit_block(actor, candidate, "approval_required", ts)
            raise MemoryApprovalRequired(
                "this memory write requires a named-human approved Gate approval"
            )
        try:
            approval = self._approvals.get(actor, approval_id)
        except Exception as exc:
            self._audit_block(actor, candidate, "approval_not_found", ts)
            raise MemoryApprovalRequired(
                "memory approval was not found or is not accessible"
            ) from exc
        if approval.status.value != "APPROVED":
            self._audit_block(actor, candidate, "approval_not_approved", ts)
            raise MemoryApprovalRequired("memory approval is not APPROVED")
        if approval.action_type != "memory_write":
            self._audit_block(actor, candidate, "approval_action_mismatch", ts)
            raise MemoryPolicyError("approval action_type must be memory_write")
        payload = dict(approval.payload or {})
        if payload.get("subject") != candidate.subject or payload.get("store") != candidate.store:
            self._audit_block(actor, candidate, "approval_content_mismatch", ts)
            raise MemoryPolicyError("memory approval does not match the requested candidate")
        return approval.id

    def remember(
        self,
        actor: ActorContext,
        candidate: MemoryCandidate,
        *,
        approval_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> MemoryWriteResult:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can write memory")
        if not isinstance(candidate, MemoryCandidate):
            raise MemoryPolicyError("remember requires a MemoryCandidate")
        if self._contains_student_fact(candidate):
            self._audit_block(actor, candidate, "student_fact_forbidden", ts)
            raise StudentFactMemoryError(
                "student facts are never memorised; store how to compute them instead"
            )
        provenance_priority = self._provenance_priority(candidate)
        text = candidate.content + "\n" + _canonical(candidate.structured)
        injection = scan_for_injection(text)
        secret_or_pii = self._pii_or_secret_problem(candidate)
        if secret_or_pii and not injection:
            self._audit_block(actor, candidate, secret_or_pii, ts)
            raise MemoryPolicyError(secret_or_pii)
        # Injection/invisible Unicode is quarantined and never indexed.
        owner_actor_id = candidate.owner_actor_id
        if candidate.store == "staff_profile":
            if owner_actor_id is not None and owner_actor_id != actor.actor_id:
                self._audit_block(actor, candidate, "staff_profile_owner_mismatch", ts)
                raise MemoryPolicyError("staff profile memory is private to its owner")
            owner_actor_id = actor.actor_id
        if injection:
            self._counter += 1
            entry_id = f"mem_{self._counter:06d}"
            entry = MemoryEntry(
                entry_id=entry_id,
                group_id=actor.group_id,
                school_id=actor.school_id,
                store=candidate.store,
                kind=candidate.kind,
                subject=candidate.subject,
                content=candidate.content,
                structured=dict(candidate.structured),
                acl_domains=candidate.acl_domains,
                acl_roles=candidate.acl_roles,
                sensitivity=candidate.sensitivity,
                provenance=dict(candidate.provenance),
                confidence=float(candidate.confidence),
                source_priority=provenance_priority,
                effective_from=candidate.effective_from or ts.isoformat(),
                effective_to=candidate.effective_to,
                expires_at=candidate.expires_at.isoformat() if candidate.expires_at else None,
                subject_ref=candidate.subject_ref,
                owner_actor_id=owner_actor_id,
                status="quarantined",
                quarantined=True,
                quarantine_reason=",".join(injection),
                conflict_with=(),
                checksum=_sha(_canonical({"subject": candidate.subject, "content": candidate.content})),
                version=1,
                created_at=ts.isoformat(),
            )
            self._entries[entry_id] = entry
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="memory.write_quarantined",
                subject_id=entry_id,
                payload={
                    "store": candidate.store,
                    "findings": list(injection),
                    "status": "quarantined",
                },
                occurred_at=ts,
            )
            return MemoryWriteResult(
                entry=entry, quarantined=True, requires_approval=False, approval_id=None
            )
        auto_save = (
            candidate.store == "staff_profile"
            and candidate.kind == "preference"
            and candidate.sensitivity == "low"
        )
        approved_id: Optional[str] = None
        if not auto_save:
            approved_id = self._check_approval(actor, candidate, approval_id, ts)
        existing_same = [
            e
            for e in self._entries.values()
            if e.status == "active"
            and e.group_id == actor.group_id
            and e.school_id == actor.school_id
            and e.store == candidate.store
            and e.subject == candidate.subject
            and e.kind == candidate.kind
            and (e.owner_actor_id == owner_actor_id if candidate.store == "staff_profile" else True)
        ]
        conflicts = [
            e.entry_id
            for e in existing_same
            if _canonical({"content": e.content, "structured": e.structured})
            != _canonical({"content": candidate.content, "structured": candidate.structured})
        ]
        self._counter += 1
        entry_id = f"mem_{self._counter:06d}"
        checksum = _sha(
            _canonical(
                {
                    "store": candidate.store,
                    "kind": candidate.kind,
                    "subject": candidate.subject,
                    "content": candidate.content,
                    "structured": candidate.structured,
                    "provenance": candidate.provenance,
                }
            )
        )
        entry = MemoryEntry(
            entry_id=entry_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            store=candidate.store,
            kind=candidate.kind,
            subject=candidate.subject,
            content=candidate.content,
            structured=dict(candidate.structured),
            acl_domains=candidate.acl_domains,
            acl_roles=candidate.acl_roles,
            sensitivity=candidate.sensitivity,
            provenance=dict(candidate.provenance),
            confidence=float(candidate.confidence),
            source_priority=provenance_priority,
            effective_from=candidate.effective_from or ts.isoformat(),
            effective_to=candidate.effective_to,
            expires_at=candidate.expires_at.isoformat() if candidate.expires_at else None,
            subject_ref=candidate.subject_ref,
            owner_actor_id=owner_actor_id,
            status="active",
            quarantined=False,
            quarantine_reason="",
            conflict_with=tuple(conflicts),
            checksum=checksum,
            version=len(existing_same) + 1,
            created_at=ts.isoformat(),
        )
        self._entries[entry_id] = entry
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.written",
            subject_id=entry_id,
            payload={
                "store": entry.store,
                "kind": entry.kind,
                "sensitivity": entry.sensitivity,
                "checksum": entry.checksum,
                "conflict": bool(conflicts),
                "approval_id": approved_id,
                "auto_save": auto_save,
            },
            occurred_at=ts,
        )
        return MemoryWriteResult(
            entry=entry,
            quarantined=False,
            requires_approval=not auto_save,
            approval_id=approved_id,
        )

    @staticmethod
    def _within_effective(entry: MemoryEntry, ts: datetime) -> bool:
        now_iso = ts.isoformat()
        if entry.effective_from and entry.effective_from > now_iso:
            return False
        if entry.effective_to and entry.effective_to < now_iso:
            return False
        if entry.expires_at and entry.expires_at <= now_iso:
            return False
        return True

    def _allowed(
        self, actor: ActorContext, entry: MemoryEntry, ts: datetime
    ) -> tuple[bool, bool]:
        """Return (allowed, acl_denied)."""
        if entry.status != "active" or entry.quarantined:
            return False, False
        if entry.group_id != actor.group_id or entry.school_id != actor.school_id:
            return False, False
        if not self._within_effective(entry, ts):
            return False, False
        if entry.store == "staff_profile" and entry.owner_actor_id != actor.actor_id:
            return False, True
        if entry.acl_roles:
            if "all_staff" not in entry.acl_roles and not any(
                r in actor.role_ids for r in entry.acl_roles
            ):
                return False, True
        for domain in entry.acl_domains:
            try:
                decision = evaluate_access(
                    actor,
                    Domain(domain),
                    resource_school_id=entry.school_id,
                    resource_group_id=entry.group_id,
                    now=ts,
                )
            except ValueError:
                return False, True
            if not decision.allowed:
                return False, True
        return True, False

    @staticmethod
    def _tokens(text: str) -> set[str]:
        return {t for t in re.findall(r"[a-z0-9_]+", text.lower()) if len(t) > 1}

    def _score(self, entry: MemoryEntry, query: str) -> float:
        if not query.strip():
            return float(entry.confidence)
        q = self._tokens(query)
        hay = self._tokens(
            entry.subject + " " + entry.content + " " + _canonical(entry.structured)
        )
        overlap = len(q & hay)
        return float(overlap) + 0.01 * float(entry.confidence)

    def retrieve(
        self,
        actor: ActorContext,
        *,
        query: str = "",
        stores: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> RetrievalResult:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            return RetrievalResult(entries=(), searched_count=0)
        allowed: list[MemoryEntry] = []
        searched = 0
        filtered = 0
        acl_filtered = 0
        for entry in sorted(self._entries.values(), key=lambda e: e.entry_id):
            if entry.group_id != actor.group_id or entry.school_id != actor.school_id:
                continue
            if stores and entry.store not in stores:
                continue
            searched += 1
            ok, acl_denied = self._allowed(actor, entry, ts)
            if not ok:
                filtered += 1
                if acl_denied:
                    acl_filtered += 1
                continue
            allowed.append(entry)
        if query.strip():
            allowed = [e for e in allowed if self._score(e, query) > 0.01]
        allowed.sort(
            key=lambda e: (
                -self._score(e, query),
                -e.source_priority,
                -e.confidence,
                e.entry_id,
            )
        )
        result = RetrievalResult(
            entries=tuple(allowed),
            is_evidence=False,
            searched_count=searched,
            filtered_count=filtered,
            acl_filtered_count=acl_filtered,
        )
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.retrieved",
            subject_id="query",
            payload={
                "entry_ids": [e.entry_id for e in result.entries],
                "searched": searched,
                "filtered": filtered,
                "acl_filtered": acl_filtered,
                "is_evidence": False,
            },
            occurred_at=ts,
        )
        return result

    def vector_search(
        self,
        actor: ActorContext,
        query: str,
        *,
        now: Optional[datetime] = None,
    ) -> tuple[MemoryEntry, ...]:
        """ACL-filtered similarity search: ACL tags are checked before scoring."""
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            return ()
        q_tokens = self._tokens(query)
        scored: list[tuple[float, int, str, MemoryEntry]] = []
        for entry in sorted(self._entries.values(), key=lambda e: e.entry_id):
            if entry.group_id != actor.group_id or entry.school_id != actor.school_id:
                continue
            ok, _acl = self._allowed(actor, entry, ts)
            if not ok:
                continue
            hay = self._tokens(
                entry.subject + " " + entry.content + " " + _canonical(entry.structured)
            )
            overlap = len(q_tokens & hay)
            if q_tokens and overlap == 0:
                continue
            scored.append((-float(overlap), -entry.source_priority, entry.entry_id, entry))
        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return tuple(item[3] for item in scored)

    def conflicts(self, actor: ActorContext) -> tuple[dict[str, Any], ...]:
        groups: dict[tuple[str, str, str, str, Optional[str]], list[MemoryEntry]] = {}
        for entry in self._entries.values():
            if (
                entry.status != "active"
                or entry.group_id != actor.group_id
                or entry.school_id != actor.school_id
            ):
                continue
            key = (
                entry.store,
                entry.subject,
                entry.kind,
                entry.school_id,
                entry.owner_actor_id if entry.store == "staff_profile" else None,
            )
            groups.setdefault(key, []).append(entry)
        out: list[dict[str, Any]] = []
        for key in sorted(groups):
            items = sorted(groups[key], key=lambda e: e.entry_id)
            distinct = {
                _canonical({"content": e.content, "structured": e.structured})
                for e in items
            }
            if len(distinct) <= 1:
                continue
            out.append(
                {
                    "store": key[0],
                    "subject": key[1],
                    "kind": key[2],
                    "entry_ids": [e.entry_id for e in items],
                    "source_priorities": {e.entry_id: e.source_priority for e in items},
                    "conflict": True,
                }
            )
        return tuple(out)

    def resolve_conflict(
        self,
        actor: ActorContext,
        *,
        store: str,
        subject: str,
        kind: str,
        now: Optional[datetime] = None,
    ) -> MemoryEntry:
        ts = self._now(now)
        if actor.actor_type not in ("staff", "service"):
            raise PermissionError("only staff or service can resolve memory conflicts")
        matching = [
            e
            for e in self._entries.values()
            if e.status == "active"
            and e.group_id == actor.group_id
            and e.school_id == actor.school_id
            and e.store == store
            and e.subject == subject
            and e.kind == kind
            and (e.owner_actor_id == actor.actor_id if store == "staff_profile" else True)
        ]
        if not matching:
            raise MemoryPolicyError("no active memory entries match the conflict")
        winner = max(
            matching,
            key=lambda e: (e.source_priority, e.confidence, e.created_at, e.entry_id),
        )
        superseded_ids: list[str] = []
        for entry in matching:
            if entry.entry_id == winner.entry_id:
                continue
            updated = replace(entry, status="superseded")
            self._entries[entry.entry_id] = updated
            superseded_ids.append(entry.entry_id)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.conflict.resolved",
            subject_id=winner.entry_id,
            payload={
                "store": store,
                "subject": subject,
                "winner": winner.entry_id,
                "superseded": superseded_ids,
                "source_priority": winner.source_priority,
            },
            occurred_at=ts,
        )
        return winner

    def derive_metric_view(
        self,
        actor: ActorContext,
        dataset: Any,
        metric_id: str,
        *,
        scope: Optional[Mapping[str, Any]] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can derive metric views")
        if (
            getattr(dataset, "group_id", None) != actor.group_id
            or actor.school_id not in dataset.school_ids()
        ):
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="tenant.cross_denied",
                subject_id=metric_id,
                payload={"why": "derived view cross-tenant dataset request"},
                occurred_at=ts,
            )
            raise TenantViolation("cross-tenant derived metric view denied")
        from data.csdm.metrics import MetricScope

        kwargs = {
            k: v
            for k, v in dict(scope or {}).items()
            if k
            in {
                "grade",
                "grades",
                "section_id",
                "subject",
                "assessment_id",
                "week_start",
                "week_end",
                "subgroup",
                "student_id",
            }
            and v is not None
        }
        if "grades" in kwargs and isinstance(kwargs["grades"], list):
            kwargs["grades"] = tuple(kwargs["grades"])
        result = self._registry.compute(
            metric_id, dataset, actor=actor, scope=MetricScope(**kwargs)
        )
        citation = {
            "metric_id": result.metric_id,
            "metric_version": result.metric_version,
            "definition": result.definition.definition,
            "unit": result.unit,
        }
        return {
            "metric_id": result.metric_id,
            "metric_version": result.metric_version,
            "value": None if result.suppressed else result.value,
            "unit": result.unit,
            "suppressed": result.suppressed,
            "reason": result.reason,
            "as_of": ts.isoformat(),
            "citations": [citation],
            "recomputed": True,
            "source": "metrics_registry",
            "is_memory": False,
        }

    def purge_expired(self, *, now: Optional[datetime] = None) -> int:
        ts = self._now(now)
        removed = 0
        for entry_id, entry in list(self._entries.items()):
            if entry.status not in ("active",):
                continue
            if entry.expires_at and entry.expires_at <= ts.isoformat():
                del self._entries[entry_id]
                removed += 1
        payload = {"removed": removed, "reason": "ttl_expired"}
        self._audit.append(
            group_id="system",
            school_id="system",
            actor_id="system:memory-ttl",
            event_type="memory.ttl_purged",
            subject_id="ttl",
            payload=payload,
            occurred_at=ts,
        )
        return removed

    def reset_staff_profile(
        self, actor: ActorContext, *, now: Optional[datetime] = None
    ) -> int:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can reset their staff profile")
        removed = 0
        for entry_id, entry in list(self._entries.items()):
            if (
                entry.store == "staff_profile"
                and entry.owner_actor_id == actor.actor_id
                and entry.group_id == actor.group_id
                and entry.school_id == actor.school_id
            ):
                del self._entries[entry_id]
                removed += 1
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.staff_profile_reset",
            subject_id=actor.actor_id,
            payload={"removed": removed},
            occurred_at=ts,
        )
        return removed

    def erase_subject(
        self,
        actor: ActorContext,
        subject_ref: str,
        *,
        reason: str = "right_to_erasure",
        now: Optional[datetime] = None,
    ) -> DeletionReceipt:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can request erasure")
        if not any(r in actor.role_ids for r in ("principal", "dpo", "it_admin")):
            raise PermissionError("erasure requires principal, DPO or IT admin authority")
        if not subject_ref.strip():
            raise MemoryPolicyError("subject_ref is required")
        deleted_counts = {store: 0 for store in MEMORY_STORES}
        for entry_id, entry in list(self._entries.items()):
            if entry.group_id != actor.group_id or entry.school_id != actor.school_id:
                continue
            if (
                entry.subject_ref == subject_ref
                or entry.subject == subject_ref
                or entry.owner_actor_id == subject_ref
            ):
                del self._entries[entry_id]
                deleted_counts[entry.store] = deleted_counts.get(entry.store, 0) + 1
        graph_nodes = 0
        graph_edges = 0
        if self._graph is not None:
            graph_nodes, graph_edges = self._graph.remove_subject(
                actor, subject_ref, now=ts
            )
        sessions_removed = deleted_counts.get("working_episodic", 0)
        self._receipt_counter += 1
        receipt_id = f"del_{self._receipt_counter:06d}"
        event = self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.erasure.completed",
            subject_id=receipt_id,
            payload={
                "subject_ref": subject_ref,
                "reason": reason,
                "deleted_counts": deleted_counts,
                "stores_covered": list(MEMORY_STORES),
                "graph_nodes_removed": graph_nodes,
                "graph_edges_removed": graph_edges,
                "sessions_removed": sessions_removed,
            },
            occurred_at=ts,
        )
        receipt = DeletionReceipt(
            receipt_id=receipt_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            subject_ref=subject_ref,
            reason=reason,
            requested_by=actor.actor_id,
            stores_covered=MEMORY_STORES,
            deleted_counts=deleted_counts,
            graph_nodes_removed=graph_nodes,
            graph_edges_removed=graph_edges,
            sessions_removed=sessions_removed,
            audit_id=event.event_id,
            created_at=ts.isoformat(),
        )
        self._receipts.append(receipt)
        return receipt

    def receipts(self, actor: ActorContext) -> tuple[DeletionReceipt, ...]:
        return tuple(
            r
            for r in self._receipts
            if r.group_id == actor.group_id and r.school_id == actor.school_id
        )

    def export_state(self, actor: ActorContext) -> dict[str, Any]:
        """Return tenant-scoped JSON-ready entries and receipts for persistence."""
        entries = [
            entry.to_dict()
            for entry in sorted(self._entries.values(), key=lambda item: item.entry_id)
            if entry.group_id == actor.group_id and entry.school_id == actor.school_id
        ]
        receipts = [
            receipt.to_dict() for receipt in self.receipts(actor)
        ]
        return {"entries": entries, "receipts": receipts, "counter": self._counter}

    def import_state(
        self,
        actor: ActorContext,
        state: Mapping[str, Any],
        *,
        replace: bool = True,
    ) -> int:
        """Restore tenant-scoped entries/receipts from persisted JSON state."""
        raw_entries = state.get("entries", [])
        raw_receipts = state.get("receipts", [])
        if not isinstance(raw_entries, list) or not isinstance(raw_receipts, list):
            raise MemoryPolicyError("persisted memory state is malformed")
        restored: dict[str, MemoryEntry] = {}
        for raw in raw_entries:
            if not isinstance(raw, Mapping):
                raise MemoryPolicyError("persisted memory entry is malformed")
            if raw.get("group_id") != actor.group_id or raw.get("school_id") != actor.school_id:
                raise TenantViolation("persisted memory entry belongs to another tenant")
            try:
                entry = MemoryEntry(
                    entry_id=str(raw["entry_id"]),
                    group_id=str(raw["group_id"]),
                    school_id=str(raw["school_id"]),
                    store=str(raw["store"]),
                    kind=str(raw["kind"]),
                    subject=str(raw["subject"]),
                    content=str(raw["content"]),
                    structured=dict(raw.get("structured", {})),
                    acl_domains=tuple(str(item) for item in raw.get("acl_domains", [])),
                    acl_roles=tuple(str(item) for item in raw.get("acl_roles", [])),
                    sensitivity=str(raw["sensitivity"]),
                    provenance=dict(raw.get("provenance", {})),
                    confidence=float(raw["confidence"]),
                    source_priority=int(raw["source_priority"]),
                    effective_from=str(raw["effective_from"]),
                    effective_to=raw.get("effective_to"),
                    expires_at=raw.get("expires_at"),
                    subject_ref=raw.get("subject_ref"),
                    owner_actor_id=raw.get("owner_actor_id"),
                    status=str(raw["status"]),
                    quarantined=bool(raw["quarantined"]),
                    quarantine_reason=str(raw.get("quarantine_reason", "")),
                    conflict_with=tuple(str(item) for item in raw.get("conflict_with", [])),
                    checksum=str(raw["checksum"]),
                    version=int(raw["version"]),
                    created_at=str(raw["created_at"]),
                    is_evidence=False,
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise MemoryPolicyError("persisted memory entry is invalid") from exc
            if entry.store not in MEMORY_STORES:
                raise MemoryPolicyError("persisted memory entry has unknown store")
            restored[entry.entry_id] = entry
        restored_receipts: list[DeletionReceipt] = []
        for raw in raw_receipts:
            if not isinstance(raw, Mapping):
                raise MemoryPolicyError("persisted memory receipt is malformed")
            if raw.get("group_id") != actor.group_id or raw.get("school_id") != actor.school_id:
                raise TenantViolation("persisted memory receipt belongs to another tenant")
            try:
                restored_receipts.append(
                    DeletionReceipt(
                        receipt_id=str(raw["receipt_id"]),
                        group_id=str(raw["group_id"]),
                        school_id=str(raw["school_id"]),
                        subject_ref=str(raw["subject_ref"]),
                        reason=str(raw["reason"]),
                        requested_by=str(raw["requested_by"]),
                        stores_covered=tuple(str(item) for item in raw["stores_covered"]),
                        deleted_counts={str(k): int(v) for k, v in dict(raw["deleted_counts"]).items()},
                        graph_nodes_removed=int(raw["graph_nodes_removed"]),
                        graph_edges_removed=int(raw["graph_edges_removed"]),
                        sessions_removed=int(raw["sessions_removed"]),
                        audit_id=str(raw["audit_id"]),
                        created_at=str(raw["created_at"]),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise MemoryPolicyError("persisted memory receipt is invalid") from exc
        if replace:
            for entry_id, entry in list(self._entries.items()):
                if entry.group_id == actor.group_id and entry.school_id == actor.school_id:
                    del self._entries[entry_id]
            self._receipts = [
                receipt
                for receipt in self._receipts
                if receipt.group_id != actor.group_id or receipt.school_id != actor.school_id
            ]
            self._entries.update(restored)
            self._receipts.extend(restored_receipts)
            counter = state.get("counter")
            if isinstance(counter, int) and counter > self._counter:
                self._counter = counter
        else:
            self._entries.update(restored)
            self._receipts.extend(restored_receipts)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.state.loaded",
            subject_id="memory",
            payload={"entries": len(restored), "receipts": len(restored_receipts)},
            occurred_at=self._now(),
        )
        return len(restored)

    def snapshot(
        self,
        actor: ActorContext,
        *,
        label: str,
        now: Optional[datetime] = None,
    ) -> MemorySnapshot:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can snapshot memory")
        if not label.strip():
            raise MemoryPolicyError("snapshot label is required")
        state = copy.deepcopy(self._entries)
        checksum = _sha(
            _canonical([state[k].to_dict() for k in sorted(state)])
        )
        self._snapshot_counter += 1
        snapshot_id = f"snap_{self._snapshot_counter:06d}"
        snap = MemorySnapshot(
            snapshot_id=snapshot_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            label=label.strip(),
            created_at=ts.isoformat(),
            created_by=actor.actor_id,
            entry_count=len(state),
            checksum=checksum,
        )
        self._snapshots[snapshot_id] = (snap, state)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.snapshot.created",
            subject_id=snapshot_id,
            payload={
                "label": snap.label,
                "entry_count": snap.entry_count,
                "checksum": checksum,
            },
            occurred_at=ts,
        )
        return snap

    def rollback_snapshot(
        self,
        actor: ActorContext,
        snapshot_id: str,
        *,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> int:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can rollback memory snapshots")
        item = self._snapshots.get(snapshot_id)
        if item is None:
            raise KeyError(f"unknown memory snapshot: {snapshot_id}")
        snap, state = item
        if snap.group_id != actor.group_id or snap.school_id != actor.school_id:
            raise TenantViolation("snapshot belongs to another tenant")
        self._entries = copy.deepcopy(state)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.snapshot.rolled_back",
            subject_id=snapshot_id,
            payload={"label": snap.label, "restored": len(self._entries), "note": note},
            occurred_at=ts,
        )
        return len(self._entries)

    def retire_entry(
        self,
        actor: ActorContext,
        entry_id: str,
        *,
        reason: str,
        now: Optional[datetime] = None,
    ) -> MemoryEntry:
        ts = self._now(now)
        entry = self._entries.get(entry_id)
        if entry is None:
            raise KeyError(f"unknown memory entry: {entry_id}")
        if entry.group_id != actor.group_id or entry.school_id != actor.school_id:
            raise TenantViolation("memory entry belongs to another tenant")
        updated = replace(entry, status="retired")
        self._entries[entry_id] = updated
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.entry.retired",
            subject_id=entry_id,
            payload={"reason": reason},
            occurred_at=ts,
        )
        return updated

    def timeline(self, actor: ActorContext) -> tuple[dict[str, Any], ...]:
        events = []
        for event in self._audit.events():
            if event.group_id != actor.group_id or event.school_id != actor.school_id:
                continue
            if not event.event_type.startswith("memory."):
                continue
            events.append(
                {
                    "seq": event.seq,
                    "event_type": event.event_type,
                    "occurred_at": event.occurred_at.isoformat(),
                    "subject_id": event.subject_id,
                    "actor_id": event.actor_id,
                    "payload": event.payload,
                }
            )
        return tuple(events)


@dataclass(frozen=True)
class VerifiedOutcome:
    outcome_id: str
    case_id: str
    group_id: str
    school_id: str
    verified: bool
    outcome_text: str
    evidence_ids: tuple[str, ...]
    verified_by: str
    created_at: str


@dataclass(frozen=True)
class LearningPatch:
    patch_id: str
    kind: str
    group_id: str
    school_id: str
    candidate: Optional[MemoryCandidate]
    summary: str
    status: str
    proposed_by: str
    created_at: str
    promoted_by: Optional[str] = None
    promoted_at: Optional[str] = None
    applied_entry_id: Optional[str] = None
    approval_id: Optional[str] = None
    note: str = ""
    eval_report: Mapping[str, Any] = None  # type: ignore[assignment]
    version: int = 1

    def __post_init__(self) -> None:
        if self.eval_report is None:
            object.__setattr__(self, "eval_report", {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "patch_id": self.patch_id,
            "kind": self.kind,
            "group_id": self.group_id,
            "school_id": self.school_id,
            "candidate": self.candidate.__dict__ if self.candidate else None,
            "summary": self.summary,
            "status": self.status,
            "proposed_by": self.proposed_by,
            "created_at": self.created_at,
            "promoted_by": self.promoted_by,
            "promoted_at": self.promoted_at,
            "applied_entry_id": self.applied_entry_id,
            "approval_id": self.approval_id,
            "note": self.note,
            "eval_report": dict(self.eval_report),
            "version": self.version,
        }


class LearningLoop:
    """Verified outcome -> reflection -> eval/policy -> human promotion -> rollback."""

    def __init__(
        self,
        *,
        memory: MemoryService,
        audit: Any,
        clock: Callable[[], datetime] = _utcnow,
        approvals: Any = None,
    ) -> None:
        self._memory = memory
        self._audit = audit
        self._clock = clock
        self._approvals = approvals
        self._patches: dict[str, LearningPatch] = {}
        self._order: list[str] = []
        self._counter = 0

    def _now(self, now: Optional[datetime] = None) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise MemoryPolicyError("learning clock must be timezone-aware")
        return ts

    def propose(
        self,
        actor: ActorContext,
        outcome: VerifiedOutcome,
        *,
        kind: str = "memory",
        now: Optional[datetime] = None,
    ) -> LearningPatch:
        ts = self._now(now)
        if actor.actor_type != "staff":
            raise PermissionError("only staff can propose learning patches")
        if outcome.group_id != actor.group_id or outcome.school_id != actor.school_id:
            raise TenantViolation("learning outcome belongs to another tenant")
        if not outcome.verified or not outcome.evidence_ids or not outcome.outcome_text.strip():
            raise LearningOutcomeNotVerified(
                "learning loop only accepts verified outcomes with evidence"
            )
        if kind not in ("memory", "skill"):
            raise MemoryPolicyError(f"unknown learning patch kind: {kind!r}")
        summary = outcome.outcome_text.strip()
        candidate: Optional[MemoryCandidate] = None
        errors: list[str] = []
        if kind == "memory":
            candidate = MemoryCandidate(
                store="organizational",
                kind="verified_learning",
                subject=f"learning:{outcome.case_id}",
                content=summary,
                acl_domains=("attendance",),
                provenance={
                    "source_ref": outcome.outcome_id,
                    "source_type": "verified_outcome",
                },
                sensitivity="low",
            )
            if scan_for_injection(summary):
                errors.append("injection_pattern_detected")
            if contains_pii(summary):
                errors.append("pii_pattern_detected")
            if _STUDENT_ID_RE.search(summary):
                errors.append("student_identifier_detected")
        else:
            if scan_for_injection(summary):
                errors.append("injection_pattern_detected")
        self._counter += 1
        patch_id = f"lrn_{self._counter:06d}"
        patch = LearningPatch(
            patch_id=patch_id,
            kind=kind,
            group_id=actor.group_id,
            school_id=actor.school_id,
            candidate=candidate,
            summary=summary,
            status="rejected" if errors else "proposed",
            proposed_by=actor.actor_id,
            created_at=ts.isoformat(),
            eval_report={
                "verified_outcome": True,
                "evidence_ids": list(outcome.evidence_ids),
                "scan_errors": errors,
                "passed": not errors,
            },
        )
        self._patches[patch_id] = patch
        self._order.append(patch_id)
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.learning.proposed",
            subject_id=patch_id,
            payload={
                "kind": kind,
                "status": patch.status,
                "case_id": outcome.case_id,
                "outcome_id": outcome.outcome_id,
                "eval_passed": not errors,
            },
            occurred_at=ts,
        )
        return patch

    def promote(
        self,
        actor: ActorContext,
        patch_id: str,
        *,
        approval_id: Optional[str] = None,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> LearningPatch:
        ts = self._now(now)
        patch = self._patches.get(patch_id)
        if patch is None:
            raise KeyError(f"unknown learning patch: {patch_id}")
        if patch.group_id != actor.group_id or patch.school_id != actor.school_id:
            raise TenantViolation("learning patch belongs to another tenant")
        if actor.actor_type != "staff" or not any(
            r in actor.role_ids
            for r in ("principal", "deputy", "head_of_academic", "it_admin", "dpo")
        ):
            raise PermissionError("learning promotion requires a named human authority")
        if patch.status != "proposed":
            raise MemoryPolicyError(f"patch is not promotable (status={patch.status})")
        if not note.strip():
            raise MemoryPolicyError("human promotion requires a review note")
        applied_entry_id: Optional[str] = None
        if patch.kind == "memory":
            if patch.candidate is None:
                raise MemoryPolicyError("memory patch has no candidate")
            result = self._memory.remember(
                actor,
                patch.candidate,
                approval_id=approval_id,
                now=ts,
            )
            applied_entry_id = result.entry.entry_id
        promoted = replace(
            patch,
            status="promoted",
            promoted_by=actor.actor_id,
            promoted_at=ts.isoformat(),
            applied_entry_id=applied_entry_id,
            approval_id=approval_id,
            note=note.strip(),
            version=patch.version + 1,
        )
        self._patches[patch_id] = promoted
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.learning.promoted",
            subject_id=patch_id,
            payload={
                "kind": promoted.kind,
                "applied_entry_id": applied_entry_id,
                "approval_id": approval_id,
                "version": promoted.version,
            },
            occurred_at=ts,
        )
        return promoted

    def rollback_patch(
        self,
        actor: ActorContext,
        patch_id: str,
        *,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> LearningPatch:
        ts = self._now(now)
        patch = self._patches.get(patch_id)
        if patch is None:
            raise KeyError(f"unknown learning patch: {patch_id}")
        if patch.group_id != actor.group_id or patch.school_id != actor.school_id:
            raise TenantViolation("learning patch belongs to another tenant")
        if patch.status != "promoted":
            raise MemoryPolicyError(f"patch is not promoted (status={patch.status})")
        if patch.applied_entry_id:
            self._memory.retire_entry(
                actor,
                patch.applied_entry_id,
                reason="learning rollback",
                now=ts,
            )
        rolled = replace(
            patch,
            status="rolled_back",
            note=note or patch.note,
            version=patch.version + 1,
        )
        self._patches[patch_id] = rolled
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="memory.learning.rolled_back",
            subject_id=patch_id,
            payload={
                "applied_entry_id": patch.applied_entry_id,
                "note": note,
                "version": rolled.version,
            },
            occurred_at=ts,
        )
        return rolled

    def patches(self, actor: ActorContext) -> tuple[LearningPatch, ...]:
        return tuple(
            self._patches[pid]
            for pid in self._order
            if self._patches[pid].group_id == actor.group_id
            and self._patches[pid].school_id == actor.school_id
        )
