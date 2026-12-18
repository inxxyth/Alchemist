"""Production Policy MCP runtime: env-name config, persistent snapshots, refresh.

Secrets are read from environment variables only at request time.  The runtime
never stores credential values in config objects, snapshots, events or task
payloads.  Missing or invalid configuration fails closed as an unavailable
Policy MCP (no policy content invented).
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.gcc import (
    GccError,
    RegulatorConnector,
    RegulatorPolicyRouter,
)
from alan_platform.tenancy import ActorContext
from domain_engines.knowledge.policy_mcp import (
    PolicyAuthError,
    PolicyHttpTransport,
    PolicyMCPClient,
    PolicyPublishedEvent,
    PolicySnapshot,
    SnapshotStore,
)
from gate.audit import AuditLog

POLICY_URL_ENV = "MSOE_POLICY_MCP_URL"
POLICY_TOKEN_ENV = "MSOE_POLICY_MCP_TOKEN"
GCC_REGULATOR_ENDPOINTS: dict[str, tuple[str, str, str, str, tuple[str, ...]]] = {
    "moe-ae": ("AE", "UAE MOE", "MSOE_REGULATOR_MOE_AE_URL", "MSOE_REGULATOR_MOE_AE_TOKEN", ("moe-ae",)),
    "moe-sa": ("SA", "Saudi MOE", "MSOE_REGULATOR_MOE_SA_URL", "MSOE_REGULATOR_MOE_SA_TOKEN", ("moe-sa",)),
    "moe-qa": ("QA", "Qatar MOE", "MSOE_REGULATOR_MOE_QA_URL", "MSOE_REGULATOR_MOE_QA_TOKEN", ("moe-qa",)),
    "moe-kw": ("KW", "Kuwait MOE", "MSOE_REGULATOR_MOE_KW_URL", "MSOE_REGULATOR_MOE_KW_TOKEN", ("moe-kw",)),
    "moe-bh": ("BH", "Bahrain MOE", "MSOE_REGULATOR_MOE_BH_URL", "MSOE_REGULATOR_MOE_BH_TOKEN", ("moe-bh",)),
    "moe-om": ("OM", "Oman MOE", "MSOE_REGULATOR_MOE_OM_URL", "MSOE_REGULATOR_MOE_OM_TOKEN", ("moe-om",)),
}


class PolicyRuntimeError(ValueError):
    def __init__(self, message: str, *, code: str = "POLICY_RUNTIME_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _env_name(value: str, label: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned or any(ch in cleaned for ch in " \t\n=:/") or cleaned.startswith(("sk-", "eyJ")):
        raise PolicyRuntimeError(f"{label} must be an env variable name", code="CONFIG_ERROR")
    return cleaned


class PersistentSnapshotStore(SnapshotStore):
    """Append-only immutable policy snapshots persisted atomically as JSON."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        super().__init__()
        self._path = Path(path)
        if self._path.exists():
            self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PolicyRuntimeError("policy snapshot store could not be read", code="STORE_CORRUPT") from exc
        if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("snapshots"), list):
            raise PolicyRuntimeError("policy snapshot store is malformed", code="STORE_CORRUPT")
        from domain_engines.knowledge.policy_mcp import PolicyClause

        for item in raw["snapshots"]:
            if not isinstance(item, Mapping):
                raise PolicyRuntimeError("policy snapshot entry is malformed", code="STORE_CORRUPT")
            try:
                snapshot = PolicySnapshot(
                    snapshot_id=str(item["snapshot_id"]),
                    document_id=str(item["document_id"]),
                    title=str(item["title"]),
                    source=str(item["source"]),
                    revision=str(item["revision"]),
                    effective_date=str(item["effective_date"]),
                    content=str(item["content"]),
                    content_hash=str(item["content_hash"]),
                    clauses=tuple(
                        PolicyClause(
                            clause_id=str(clause["clause_id"]),
                            heading=str(clause.get("heading", "")),
                            text=str(clause["text"]),
                        )
                        for clause in item["clauses"]
                    ),
                    fetched_at=datetime.fromisoformat(str(item["fetched_at"])),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise PolicyRuntimeError("policy snapshot store has invalid fields", code="STORE_CORRUPT") from exc
            super().put(snapshot)

    def _persist(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"version": 1, "snapshots": [snap.to_dict() for snap in self.snapshots()]},
            sort_keys=True,
            separators=(",", ":"),
        )
        fd, temp_name = tempfile.mkstemp(prefix=".policy-snapshots-", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._path)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def put(self, snapshot: PolicySnapshot) -> PolicySnapshot:
        stored = super().put(snapshot)
        self._persist()
        return stored


class _UnconfiguredTransport:
    def __init__(self, reason: str) -> None:
        self._reason = reason

    def fetch(self, document_id: str, *, timeout: float) -> Optional[Mapping[str, Any]]:
        raise PolicyAuthError(self._reason)


def build_policy_change_task(event: PolicyPublishedEvent) -> dict[str, Any]:
    return {
        "task_type": "policy_change_review",
        "source_event": event.event_type,
        "document_id": event.document_id,
        "snapshot_id": event.snapshot_id,
        "revision": event.revision,
        "effective_date": event.effective_date,
        "content_hash": event.content_hash,
        "previous_snapshot_id": event.previous_snapshot_id,
        "requires_human_review": True,
        "autonomous_apply_allowed": False,
    }


class PolicyRuntime:
    """Configured Policy MCP client with scheduled refresh task proposals."""

    def __init__(
        self,
        *,
        env: Mapping[str, str],
        store: Optional[SnapshotStore] = None,
        request_json: Optional[Callable[..., Any]] = None,
        clock: Callable[[], datetime] = _utcnow,
        ttl_seconds: int = 3600,
        url_env: str = POLICY_URL_ENV,
        token_env: str = POLICY_TOKEN_ENV,
    ) -> None:
        self._clock = clock
        self._url_env = _env_name(url_env, "url_env")
        self._token_env = _env_name(token_env, "token_env")
        base_url = str(env.get(self._url_env, "")).strip()
        configured_token = bool(str(env.get(self._token_env, "")).strip())
        self._events: list[PolicyPublishedEvent] = []
        self._tasks: list[dict[str, Any]] = []
        self._seen_revisions: dict[str, str] = {}
        self._configured = False
        self._problem: Optional[str] = None

        transport: Any
        if not base_url:
            self._problem = f"{self._url_env} is not configured"
            transport = _UnconfiguredTransport(self._problem)
        elif not base_url.startswith("https://"):
            self._problem = f"{self._url_env} must use https"
            transport = _UnconfiguredTransport(self._problem)
        elif not configured_token:
            self._problem = f"{self._token_env} is not configured"
            transport = _UnconfiguredTransport(self._problem)
        else:
            self._configured = True

            def token_provider() -> str:
                token = str(env.get(self._token_env, "")).strip()
                if not token:
                    raise PolicyAuthError("Policy MCP authentication is not configured.")
                return token

            transport = PolicyHttpTransport(
                base_url=base_url,
                token_provider=token_provider,
                request_json=request_json,
            )

        self._client = PolicyMCPClient(
            transport,
            store=store or SnapshotStore(),
            ttl_seconds=ttl_seconds,
            timeout_seconds=10.0,
            clock=clock,
            on_published=self._on_published,
        )

    def __repr__(self) -> str:
        return f"PolicyRuntime(configured={self._configured}, url_env={self._url_env!r})"

    @property
    def client(self) -> PolicyMCPClient:
        return self._client

    @property
    def events(self) -> tuple[PolicyPublishedEvent, ...]:
        return tuple(self._events)

    @property
    def tasks(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._tasks)

    def source_status(self) -> dict[str, Any]:
        # Env variable names only; never values.
        return {
            "configured": self._configured,
            "url_env": self._url_env,
            "token_env": self._token_env,
            "problem": self._problem,
            "credential_values_included": False,
        }

    def _on_published(self, event: PolicyPublishedEvent) -> None:
        self._events.append(event)
        task = build_policy_change_task(event)
        self._tasks.append(task)

    def refresh(self, document_ids: Sequence[str], *, now: Optional[datetime] = None) -> tuple[dict[str, Any], ...]:
        results: list[dict[str, Any]] = []
        for document_id in document_ids:
            before = len(self._events)
            lookup = self._client.get(document_id, now=now)
            created = len(self._events) > before
            results.append(
                {
                    "document_id": document_id,
                    "status": lookup.status,
                    "snapshot_id": lookup.snapshot.snapshot_id if lookup.snapshot else None,
                    "revision": lookup.snapshot.revision if lookup.snapshot else None,
                    "as_of": lookup.as_of,
                    "caveat": lookup.caveat,
                    "policy_change_task_created": created,
                    "refusal": lookup.refusal.to_dict() if lookup.refusal is not None else None,
                }
            )
        return tuple(results)


def configured_regulator_connectors(env: Mapping[str, str]) -> tuple[RegulatorConnector, ...]:
    connectors: list[RegulatorConnector] = []
    for regulator_id, (country, display_name, url_env, _token_env, namespaces) in sorted(
        GCC_REGULATOR_ENDPOINTS.items()
    ):
        base_url = str(env.get(url_env, "")).strip()
        if not base_url:
            continue
        try:
            connectors.append(
                RegulatorConnector(
                    regulator_id=regulator_id,
                    country_code=country,
                    display_name=display_name,
                    base_url=base_url,
                    token_env_name=_token_env,
                    document_namespaces=namespaces,
                )
            )
        except GccError as exc:
            raise PolicyRuntimeError(
                f"Regulator connector configuration for {regulator_id} is invalid.",
                code=exc.code,
            ) from exc
    return tuple(connectors)


def regulator_credentials_from_env(
    env: Mapping[str, str],
) -> dict[str, Callable[[], str]]:
    credentials: dict[str, Callable[[], str]] = {}
    for _country, _name, _url_env, token_env, _ns in GCC_REGULATOR_ENDPOINTS.values():
        def provider(name: str = token_env) -> str:
            return str(env.get(name, "")).strip()

        credentials[token_env] = provider
    return credentials


def build_gcc_regulator_router(
    actor: ActorContext,
    *,
    env: Mapping[str, str],
    audit: AuditLog,
    request_json: Optional[Callable[..., Any]] = None,
    clock: Callable[[], datetime] = _utcnow,
) -> RegulatorPolicyRouter:
    router = RegulatorPolicyRouter(
        audit=audit,
        credentials=regulator_credentials_from_env(env),
        request_json=request_json,
        clock=clock,
    )
    for connector in configured_regulator_connectors(env):
        router.register(actor, connector)
    return router


def regulator_environment_status(env: Mapping[str, str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for regulator_id, (country, _name, url_env, token_env, _ns) in sorted(GCC_REGULATOR_ENDPOINTS.items()):
        rows.append(
            {
                "regulator_id": regulator_id,
                "country_code": country,
                "url_env": url_env,
                "token_env": token_env,
                "configured": bool(str(env.get(url_env, "")).strip())
                and bool(str(env.get(token_env, "")).strip()),
                "provisioned": False,
                "credential_values_included": False,
            }
        )
    return rows
