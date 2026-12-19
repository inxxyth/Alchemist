"""Live Policy MCP client with validation and immutable snapshot cache.

No policy text is bundled here: policy content comes only from the injected
transport, is validated for source/revision/effective date/content hash, stored
as an immutable snapshot, and cited with exact source and revision.  When the
source is unavailable the last-known snapshot is returned with an explicit
as-of timestamp and caveat; without any snapshot a justified refusal is
returned.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence, runtime_checkable
from urllib.parse import quote

from agent_core.refusal import RefusalEnvelope, refuse

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PolicyValidationError(ValueError):
    """Transport response failed contract validation."""


class PolicyAuthError(ValueError):
    """Policy MCP authentication was not configured or was rejected."""


@dataclass(frozen=True)
class PolicyClause:
    clause_id: str
    heading: str
    text: str

    def to_dict(self) -> dict[str, str]:
        return {
            "clause_id": self.clause_id,
            "heading": self.heading,
            "text": self.text,
        }


@dataclass(frozen=True)
class PolicySnapshot:
    snapshot_id: str
    document_id: str
    title: str
    source: str
    revision: str
    effective_date: str
    content: str
    content_hash: str
    clauses: tuple[PolicyClause, ...]
    fetched_at: datetime
    immutable: bool = True

    def clause(self, clause_id: str) -> Optional[PolicyClause]:
        for item in self.clauses:
            if item.clause_id == clause_id:
                return item
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "document_id": self.document_id,
            "title": self.title,
            "source": self.source,
            "revision": self.revision,
            "effective_date": self.effective_date,
            "content": self.content,
            "content_hash": self.content_hash,
            "clauses": [c.to_dict() for c in self.clauses],
            "fetched_at": self.fetched_at.isoformat(),
            "immutable": self.immutable,
        }


@dataclass(frozen=True)
class Citation:
    source: str
    revision: str
    effective_date: str
    document_id: str
    clause_id: str
    content_hash: str
    snapshot_id: str

    def to_dict(self) -> dict[str, str]:
        return {
            "source": self.source,
            "revision": self.revision,
            "effective_date": self.effective_date,
            "document_id": self.document_id,
            "clause_id": self.clause_id,
            "content_hash": self.content_hash,
            "snapshot_id": self.snapshot_id,
        }


@dataclass(frozen=True)
class PolicyLookup:
    document_id: str
    status: str  # live | cache_fresh | cache_stale | unavailable | not_found
    snapshot: Optional[PolicySnapshot]
    live: bool
    from_cache: bool
    as_of: str
    caveat: Optional[str] = None
    refusal: Optional[RefusalEnvelope] = None

    @property
    def available(self) -> bool:
        return self.snapshot is not None and self.refusal is None


@dataclass(frozen=True)
class PolicyAnswer:
    lookup: PolicyLookup
    clause: Optional[PolicyClause]
    citation: Optional[Citation]
    refusal: Optional[RefusalEnvelope]
    caveat: Optional[str]
    as_of: str

    @property
    def available(self) -> bool:
        return self.clause is not None and self.refusal is None


@dataclass(frozen=True)
class PolicyPublishedEvent:
    event_type: str
    document_id: str
    snapshot_id: str
    revision: str
    effective_date: str
    content_hash: str
    previous_snapshot_id: Optional[str]
    published_at: datetime


@runtime_checkable
class PolicyTransport(Protocol):
    def fetch(
        self, document_id: str, *, timeout: float
    ) -> Optional[Mapping[str, Any]]: ...


class SnapshotStore:
    """Append-only immutable snapshot history."""

    def __init__(self) -> None:
        self._by_id: dict[str, PolicySnapshot] = {}
        self._by_doc: dict[str, list[str]] = {}

    def put(self, snapshot: PolicySnapshot) -> PolicySnapshot:
        existing = self._by_id.get(snapshot.snapshot_id)
        if existing is not None:
            if existing != snapshot:
                raise PolicyValidationError(
                    "immutable snapshot id collision with different content"
                )
            return existing
        self._by_id[snapshot.snapshot_id] = snapshot
        self._by_doc.setdefault(snapshot.document_id, []).append(snapshot.snapshot_id)
        return snapshot

    def latest(self, document_id: str) -> Optional[PolicySnapshot]:
        ids = self._by_doc.get(document_id, [])
        if not ids:
            return None
        return self._by_id[ids[-1]]

    def history(self, document_id: str) -> tuple[PolicySnapshot, ...]:
        return tuple(self._by_id[i] for i in self._by_doc.get(document_id, []))

    def snapshots(self) -> tuple[PolicySnapshot, ...]:
        return tuple(
            self._by_id[i]
            for doc in sorted(self._by_doc)
            for i in self._by_doc[doc]
        )


def _canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_policy_response(
    requested_document_id: str,
    raw: Any,
    *,
    fetched_at: datetime,
) -> PolicySnapshot:
    if not isinstance(raw, Mapping):
        raise PolicyValidationError("policy response must be a mapping")
    for field in ("document_id", "title", "source", "revision", "effective_date", "content"):
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip():
            raise PolicyValidationError(f"policy field {field} must be non-empty")
    if raw["document_id"] != requested_document_id:
        raise PolicyValidationError(
            "policy response document_id does not match requested document"
        )
    effective = raw["effective_date"]
    if not _DATE_RE.match(effective):
        raise PolicyValidationError("effective_date must be YYYY-MM-DD")
    try:
        date.fromisoformat(effective)
    except ValueError as exc:
        raise PolicyValidationError("effective_date is not a valid date") from exc
    content = raw["content"]
    content_hash = _sha256(content)
    supplied_hash = raw.get("content_hash")
    if supplied_hash is not None:
        if not isinstance(supplied_hash, str) or supplied_hash.lower() != content_hash:
            raise PolicyValidationError("policy content_hash does not match content")
    clauses_raw = raw.get("clauses")
    if not isinstance(clauses_raw, (list, tuple)) or not clauses_raw:
        raise PolicyValidationError("policy clauses must be a non-empty list")
    clauses: list[PolicyClause] = []
    seen: set[str] = set()
    for item in clauses_raw:
        if not isinstance(item, Mapping):
            raise PolicyValidationError("policy clause must be a mapping")
        clause_id = item.get("clause_id")
        text = item.get("text")
        heading = item.get("heading", "")
        if not isinstance(clause_id, str) or not clause_id.strip():
            raise PolicyValidationError("policy clause_id must be non-empty")
        if not isinstance(text, str) or not text.strip():
            raise PolicyValidationError("policy clause text must be non-empty")
        if not isinstance(heading, str):
            raise PolicyValidationError("policy clause heading must be a string")
        if clause_id in seen:
            raise PolicyValidationError("duplicate policy clause_id")
        seen.add(clause_id)
        clauses.append(
            PolicyClause(clause_id=clause_id, heading=heading, text=text)
        )
    snapshot_seed = _canonical(
        {
            "document_id": raw["document_id"],
            "source": raw["source"],
            "revision": raw["revision"],
            "effective_date": effective,
            "content_hash": content_hash,
            "fetched_at": fetched_at.isoformat(),
        }
    )
    return PolicySnapshot(
        snapshot_id=f"snap_{_sha256(snapshot_seed)[:24]}",
        document_id=raw["document_id"],
        title=raw["title"],
        source=raw["source"],
        revision=raw["revision"],
        effective_date=effective,
        content=content,
        content_hash=content_hash,
        clauses=tuple(clauses),
        fetched_at=fetched_at,
    )


class PolicyMCPClient:
    def __init__(
        self,
        transport: PolicyTransport,
        *,
        store: Optional[SnapshotStore] = None,
        ttl_seconds: int = 3600,
        timeout_seconds: float = 5.0,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        on_published: Optional[Callable[[PolicyPublishedEvent], None]] = None,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be >= 0")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._transport = transport
        self._store = store or SnapshotStore()
        self._ttl = int(ttl_seconds)
        self._timeout = float(timeout_seconds)
        self._clock = clock
        self._on_published = on_published

    @property
    def store(self) -> SnapshotStore:
        return self._store

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        return ts

    def _fresh(self, snapshot: PolicySnapshot, now: datetime) -> bool:
        if self._ttl <= 0:
            return False
        age = (now - snapshot.fetched_at).total_seconds()
        return 0 <= age < self._ttl

    def get(
        self, document_id: str, *, now: Optional[datetime] = None
    ) -> PolicyLookup:
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("document_id is required")
        ts = self._now(now)
        cached = self._store.latest(document_id)
        if cached is not None and self._fresh(cached, ts):
            return PolicyLookup(
                document_id=document_id,
                status="cache_fresh",
                snapshot=cached,
                live=False,
                from_cache=True,
                as_of=cached.fetched_at.isoformat(),
            )

        failure_reason: Optional[str] = None
        raw: Optional[Mapping[str, Any]] = None
        try:
            raw = self._transport.fetch(document_id, timeout=self._timeout)
        except Exception as exc:  # boundary maps transport failure to fallback/refusal
            failure_reason = f"transport error: {type(exc).__name__}"
        else:
            if raw is None:
                failure_reason = "document not found"

        if raw is not None:
            try:
                snapshot = validate_policy_response(
                    document_id, raw, fetched_at=ts
                )
            except PolicyValidationError:
                failure_reason = "policy response failed validation"
            else:
                previous = cached
                stored = self._store.put(snapshot)
                if self._on_published is not None and (
                    previous is None
                    or previous.revision != stored.revision
                    or previous.content_hash != stored.content_hash
                ):
                    self._on_published(
                        PolicyPublishedEvent(
                            event_type="policy.published",
                            document_id=stored.document_id,
                            snapshot_id=stored.snapshot_id,
                            revision=stored.revision,
                            effective_date=stored.effective_date,
                            content_hash=stored.content_hash,
                            previous_snapshot_id=(
                                previous.snapshot_id if previous is not None else None
                            ),
                            published_at=ts,
                        )
                    )
                return PolicyLookup(
                    document_id=document_id,
                    status="live",
                    snapshot=stored,
                    live=True,
                    from_cache=False,
                    as_of=ts.isoformat(),
                )

        if cached is not None:
            caveat = (
                f"Live Policy MCP is unavailable ({failure_reason}); using the "
                f"last-known policy snapshot as of {cached.fetched_at.isoformat()} "
                f"(effective {cached.effective_date}, source {cached.source}, "
                f"revision {cached.revision}). The policy may have changed."
            )
            return PolicyLookup(
                document_id=document_id,
                status="cache_stale",
                snapshot=cached,
                live=False,
                from_cache=True,
                as_of=cached.fetched_at.isoformat(),
                caveat=caveat,
            )

        if failure_reason == "document not found":
            refusal = refuse(
                "POLICY_NOT_FOUND",
                missing=[f"a live policy document for {document_id}"],
                next_steps=[
                    "Check the policy document reference or ask the policy owner to publish it",
                ],
            )
            return PolicyLookup(
                document_id=document_id,
                status="not_found",
                snapshot=None,
                live=False,
                from_cache=False,
                as_of=ts.isoformat(),
                refusal=refusal,
            )
        refusal = refuse(
            "POLICY_MCP_UNAVAILABLE",
            missing=[
                f"a valid live policy response for {document_id}",
                "a cached policy snapshot for this document",
            ],
            next_steps=[
                "Retry when the live Policy MCP is reachable",
                "Ask the policy owner to confirm the current policy revision",
            ],
        )
        return PolicyLookup(
            document_id=document_id,
            status="unavailable",
            snapshot=None,
            live=False,
            from_cache=False,
            as_of=ts.isoformat(),
            refusal=refusal,
        )

    def answer(
        self,
        document_id: str,
        clause_id: str,
        *,
        now: Optional[datetime] = None,
    ) -> PolicyAnswer:
        lookup = self.get(document_id, now=now)
        if lookup.refusal is not None or lookup.snapshot is None:
            return PolicyAnswer(
                lookup=lookup,
                clause=None,
                citation=None,
                refusal=lookup.refusal,
                caveat=lookup.caveat,
                as_of=lookup.as_of,
            )
        clause = lookup.snapshot.clause(clause_id)
        if clause is None:
            refusal = refuse(
                "POLICY_NOT_FOUND",
                missing=[
                    f"clause {clause_id} in policy document {document_id} "
                    f"(revision {lookup.snapshot.revision})"
                ],
                next_steps=["Verify the clause reference with the policy owner"],
            )
            return PolicyAnswer(
                lookup=lookup,
                clause=None,
                citation=None,
                refusal=refusal,
                caveat=lookup.caveat,
                as_of=lookup.as_of,
            )
        citation = Citation(
            source=lookup.snapshot.source,
            revision=lookup.snapshot.revision,
            effective_date=lookup.snapshot.effective_date,
            document_id=lookup.snapshot.document_id,
            clause_id=clause.clause_id,
            content_hash=lookup.snapshot.content_hash,
            snapshot_id=lookup.snapshot.snapshot_id,
        )
        return PolicyAnswer(
            lookup=lookup,
            clause=clause,
            citation=citation,
            refusal=None,
            caveat=lookup.caveat,
            as_of=lookup.as_of,
        )


def _default_request_json(
    url: str, headers: Mapping[str, str], timeout: float
) -> Optional[Mapping[str, Any]]:
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise RuntimeError(f"Policy MCP returned HTTP {exc.code}") from exc
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, Mapping):
        raise PolicyValidationError("policy response must be a mapping")
    return data


class PolicyHttpTransport:
    """Outbound HTTPS transport for the live Policy MCP with injected auth.

    Credentials are supplied by the owner-provided ``token_provider`` at request
    time and are never logged, stored in snapshots or included in errors.
    """

    def __init__(
        self,
        *,
        base_url: str,
        token_provider: Callable[[], str],
        request_json: Optional[
            Callable[[str, Mapping[str, str], float], Optional[Mapping[str, Any]]]
        ] = None,
    ) -> None:
        loopback_http = isinstance(base_url, str) and (
            base_url.startswith("http://127.0.0.1:")
            or base_url.startswith("http://localhost:")
        )
        if not isinstance(base_url, str) or not (
            base_url.startswith("https://") or loopback_http
        ):
            raise ValueError("Policy MCP base_url must use https (loopback http allowed)")
        if not callable(token_provider):
            raise ValueError("token_provider must be callable")
        self._base_url = base_url.rstrip("/")
        self._token_provider = token_provider
        self._request_json = request_json or _default_request_json

    def fetch(
        self, document_id: str, *, timeout: float
    ) -> Optional[Mapping[str, Any]]:
        if not isinstance(document_id, str) or not document_id.strip():
            raise PolicyValidationError("document_id is required")
        token = self._token_provider()
        if not isinstance(token, str) or not token.strip():
            raise PolicyAuthError("Policy MCP authentication is not configured.")
        url = f"{self._base_url}/policies/{quote(document_id.strip(), safe='')}"
        headers = {
            "Authorization": f"Bearer {token.strip()}",
            "Accept": "application/json",
        }
        return self._request_json(url, headers, timeout)
