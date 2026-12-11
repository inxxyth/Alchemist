"""Per-person connector accounts (ALAN-1 Day 14).

A connection belongs to the authenticated staff member, not to a school
mailbox.  The row in ``connector_accounts`` carries the person and a
``token_ref`` — never a token — while the Composio session is derived from
``alchemist-<school>-<person>`` (see :mod:`composio_mcp`).

Rules enforced here:

* connect/revoke are scoped by ``school_id`` **and** ``person_id``; one staff
  member cannot revoke or read another's account;
* only Gmail and Google Calendar are connectable on Day 14;
* ``external_account`` is a deterministic digest, not an email address;
* health is per person and names the exact missing input (``NOT_CONNECTED``,
  ``REVOKED``, a missing Composio session or a missing fixture);
* the inbox and calendar reads are read-only and PII-scrubbed by the connector
  before anything reaches this module.

Nothing in this module sends, drafts, approves or writes school data.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

import audit_log
import psycopg2

from . import connectors, constants
from .chat_service import _execute, _one, _rows

#: Day 14 shipped Gmail and Calendar; Day 16 adds Teams as a third per-person
#: connector. WhatsApp stays a school-level business account, not a personal one.
DAY14_CONNECTORS: tuple[str, ...] = ("gmail", "calendar")
PERSONAL_CONNECTORS: tuple[str, ...] = constants.PERSONAL_CONNECTORS

LABELS = {"gmail": "Gmail", "calendar": "Google Calendar",
          "teams": "Microsoft Teams"}

#: A *reference* to the server-side session, never a token.
TOKEN_REF = "composio:session"

MAX_INBOX_ITEMS = 20


class ConnectorAccountError(ValueError):
    """The account operation is invalid for this person or connector."""


class ConnectorAccountNotFound(ConnectorAccountError):
    """No active account belongs to this person for the connector."""


#: The read-only Google Classroom integration connector.  It is a school-level
#: per-tenant integration (see ``connectors.INTEGRATION_REGISTRY``), not one
#: of the per-person connectors above, so it is never added to
#: ``PERSONAL_CONNECTORS``.
CLASSROOM_CONNECTOR = "google_classroom"


class ClassroomNotConnected(ConnectorAccountError):
    """No encrypted Classroom token bundle is stored for this person."""


def resolve_token_ref(token_ref: str, school_id: str,
                      person_id: Optional[str] = None) -> str:
    """Resolve a stored ``token_ref`` to a Google access token.

    Fails closed today — deliberately.  The only ``token_ref`` this module
    issues is the fixed ``composio:session`` pointer, which resolves to a
    per-person Composio session (see :mod:`composio_mcp`); that session is
    not a Google Classroom access token and this process never holds one.
    Classroom bundles are resolved separately by
    :func:`classroom_token_provider` through the encrypted token vault
    (:mod:`alan.token_vault`); this ``composio:session`` reference still
    resolves to nothing here — never store a raw token in a
    ``connector_accounts`` row or log it.
    """
    raise ClassroomNotConnected(
        "Classroom is not connected for this school. The stored token_ref "
        "resolves only to a per-person Composio session, and no server-side "
        "secret store is configured to resolve it to a Google Classroom "
        "access token. Connect the school's Google Workspace account "
        "through the approved OAuth/token-storage path, then retry; no "
        "records were read."
    )


def classroom_token_provider(school_id: str,
                             person_id: Optional[str] = None):
    """The ``token_provider`` seam for ``GoogleClassroomConnector``.

    Returns a callable the connector invokes per request.  It resolves the
    current access token from the encrypted token vault
    (:mod:`alan.token_vault`), keyed by this school **and** this staff
    member, refreshing near expiry.  A missing vault key, a missing OAuth
    client configuration or no stored bundle fails closed with
    :class:`ClassroomNotConnected` and no upstream read is attempted.
    """
    def provider(requested_school_id: Optional[str] = None) -> str:
        if not person_id:
            raise ClassroomNotConnected(
                "Classroom is not connected for this school. No staff "
                "member is signed in, so no per-person Google connection "
                "can be resolved. Sign in and connect Classroom, then "
                "retry; no records were read."
            )
        # Deferred import: token_vault pulls the DB/tenant stack, and this
        # module is imported by chat-path modules that must stay light.
        from . import token_vault

        try:
            return token_vault.access_token_provider(school_id, person_id)
        except token_vault.VaultNotConfiguredError as exc:
            raise ClassroomNotConnected(
                f"Classroom is not connected for this school. {exc} "
                "No records were read."
            ) from None
        except token_vault.VaultNotConnectedError:
            raise ClassroomNotConnected(
                "Classroom is not connected for this school. No Google "
                "Workspace connection is stored for this staff member. "
                "Connect Classroom, then retry; no records were read."
            ) from None

    return provider


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _clean_person(person_id: Optional[str]) -> str:
    text = str(person_id or "")
    if not text or len(text) > 128 or any(ord(ch) < 32 for ch in text):
        raise ConnectorAccountError("person_id must be 1..128 printable characters")
    return text


def _clean_connector(connector: str) -> str:
    key = str(connector or "").lower()
    if key not in PERSONAL_CONNECTORS:
        raise ConnectorAccountError(
            f"connector must be one of {list(PERSONAL_CONNECTORS)}; "
            f"got {connector!r}"
        )
    return key


def _scopes_for(connector: str) -> list[str]:
    """Scopes for a connector, without importing ``alan.teams`` eagerly."""
    registry = connectors.connector_registry()
    if connector in registry:
        return list(registry[connector].scopes)
    return list(constants.CONNECTOR_SCOPES.get(connector, ()))


def _account_ref(school_id: str, person_id: str, connector: str) -> str:
    """A deterministic, non-PII account key (never an email address)."""
    digest = hashlib.sha256(
        f"{school_id}|{person_id}|{connector}".encode("utf-8")
    ).hexdigest()[:24]
    return f"composio:{digest}"


def _store_ready() -> bool:
    try:
        row = _one("SELECT to_regclass('public.connector_accounts') AS reg")
    except psycopg2.Error:
        return False
    return bool(row and row.get("reg"))


def _public(row: dict[str, Any]) -> dict[str, Any]:
    scopes = row.get("scopes")
    return {
        "connector": str(row.get("connector") or ""),
        "status": str(row.get("status") or ""),
        "scopes": list(scopes) if isinstance(scopes, (list, tuple)) else [],
        "account_ref": str(row.get("external_account") or ""),
        "token_ref": str(row.get("token_ref") or ""),
        "last_sync_at": _iso(row.get("last_sync_at")),
        "created_at": _iso(row.get("created_at")),
    }


def list_accounts(school_id: str, person_id: Optional[str]) -> list[dict[str, Any]]:
    """Accounts owned by this person only; never a school-wide directory."""
    if not person_id or not _store_ready():
        return []
    person = _clean_person(person_id)
    rows = _rows(
        """
        SELECT * FROM connector_accounts
        WHERE school_id = %s AND person_id = %s
        ORDER BY connector
        """,
        (school_id, person),
    )
    return [_public(row) for row in rows]


def account_for(school_id: str, person_id: Optional[str],
                connector: str) -> Optional[dict[str, Any]]:
    if not person_id or not _store_ready():
        return None
    person = _clean_person(person_id)
    key = _clean_connector(connector)
    row = _one(
        """
        SELECT * FROM connector_accounts
        WHERE school_id = %s AND connector = %s AND person_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (school_id, key, person),
    )
    return _public(row) if row else None


def _audit(action: str, outcome: str, school_id: str, person_id: str,
           detail: dict[str, Any]) -> None:
    audit_log.record(
        audit_log.EVENT_AUTH,
        action=action,
        outcome=outcome,
        actor=person_id,
        school_id=school_id,
        detail=detail,
    )


def connect(school_id: str, person_id: Optional[str], connector: str) -> dict[str, Any]:
    """Activate this person's own account for Gmail or Calendar.

    The client sends no token and no email address.  ``token_ref`` is a fixed
    reference; the real Composio session is per person and server-side.
    """
    person = _clean_person(person_id)
    key = _clean_connector(connector)
    if not _store_ready():
        raise ConnectorAccountError("connector account store is not initialised")

    scopes = _scopes_for(key)
    external_account = _account_ref(school_id, person, key)
    row = _execute(
        """
        INSERT INTO connector_accounts
            (school_id, connector, external_account, scopes, token_ref,
             status, person_id, created_by, last_sync_at)
        VALUES (%s, %s, %s, %s::jsonb, %s, 'ACTIVE', %s, %s, NULL)
        ON CONFLICT (school_id, connector, external_account)
        DO UPDATE SET
            scopes = EXCLUDED.scopes,
            token_ref = EXCLUDED.token_ref,
            status = 'ACTIVE',
            person_id = EXCLUDED.person_id,
            created_by = EXCLUDED.created_by,
            last_sync_at = NULL
        RETURNING *
        """,
        (school_id, key, external_account, json.dumps(scopes),
         TOKEN_REF, person, person),
    )
    if row is None:
        raise ConnectorAccountError("account could not be recorded")
    _audit("connector.connect", "OK", school_id, person, {
        "connector": key,
        "account_ref": external_account,
        "token_ref": TOKEN_REF,
        "scopes": scopes,
    })
    return _public(row)


def revoke(school_id: str, person_id: Optional[str], connector: str) -> dict[str, Any]:
    """Revoke this person's own account; another person's row is invisible."""
    person = _clean_person(person_id)
    key = _clean_connector(connector)
    if not _store_ready():
        raise ConnectorAccountError("connector account store is not initialised")
    row = _execute(
        """
        UPDATE connector_accounts
           SET status = 'REVOKED'
         WHERE school_id = %s AND connector = %s AND person_id = %s
           AND status = 'ACTIVE'
        RETURNING *
        """,
        (school_id, key, person),
    )
    if row is None:
        _audit("connector.revoke", "NOT_FOUND", school_id, person, {
            "connector": key,
        })
        raise ConnectorAccountNotFound(
            f"no active {key} account belongs to this staff member"
        )
    _audit("connector.revoke", "OK", school_id, person, {
        "connector": key,
        "account_ref": row.get("external_account"),
    })
    return _public(row)


def _not_connected(connector: str, reason: str = "NOT_CONNECTED") -> dict[str, Any]:
    label = LABELS[connector]
    detail = (
        f"Connect {label} for this staff member; no school-wide mailbox is read."
        if reason == "NOT_CONNECTED"
        else f"This {label} account is revoked; reconnect to read it."
    )
    return {"status": "BLOCKED", "reason": reason, "detail": detail}


def health(school_id: str, person_id: Optional[str],
           *, probe: bool = False) -> dict[str, Any]:
    """Per-person health for Gmail and Calendar, with the exact missing input."""
    person = _clean_person(person_id) if person_id else ""
    accounts = {row["connector"]: row for row in list_accounts(school_id, person)}
    registry = connectors.connector_registry()
    rows: list[dict[str, Any]] = []
    for key in PERSONAL_CONNECTORS:
        if key not in registry:
            # Teams owns its own Composio toolkit in ``alan.teams``; the import
            # is deferred so the two modules cannot form a cycle.
            from . import teams as teams_service
            rows.append(teams_service.health(school_id, person, probe=probe))
            continue
        connector = registry[key]
        base: dict[str, Any] = {
            "connector": key,
            "label": LABELS[key],
            "scopes": list(connector.scopes),
            "account": accounts.get(key),
        }
        account = accounts.get(key)
        if account is None:
            rows.append({**base, **_not_connected(key)})
            continue
        if account["status"] != "ACTIVE":
            rows.append({**base, **_not_connected(key, account["status"])})
            continue
        try:
            live = connector.health(school_id, person_id=person, probe=probe)
        except Exception as exc:
            rows.append({
                **base,
                "status": "ERROR",
                "reason": "HEALTH_CHECK_FAILED",
                "detail": str(exc)[:200],
            })
            continue
        status = str(live.get("status") or "BLOCKED")
        detail = live.get("detail") or live.get("note") or live.get("env") or ""
        rows.append({
            **base,
            **{k: v for k, v in live.items()
               if k not in {"connector", "school_id", "scopes"}},
            "status": status,
            "source": "composio" if live.get("provider") == "composio" else "fixture",
            "detail": str(detail)[:300],
        })
    return {
        "status": "OK",
        "school_id": school_id,
        "as_of": _now(),
        "connectors": rows,
        "alan_can_write": False,
    }


def _blocked_read(school_id: str, connector: str, reason: str,
                  detail: str) -> dict[str, Any]:
    return {
        "status": "BLOCKED",
        "school_id": school_id,
        "connector": connector,
        "reason": reason,
        "detail": detail,
        "as_of": _now(),
        "source": None,
        "row_count": 0,
        "items": [],
        "alan_can_write": False,
    }


def _read(school_id: str, person_id: Optional[str], connector: str,
          limit: int) -> dict[str, Any]:
    key = _clean_connector(connector)
    account = account_for(school_id, person_id, key)
    if account is None:
        return _blocked_read(school_id, key, "NOT_CONNECTED",
                             _not_connected(key)["detail"])
    if account["status"] != "ACTIVE":
        return _blocked_read(school_id, key, account["status"],
                             _not_connected(key, account["status"])["detail"])
    capped = max(1, min(int(limit or 5), MAX_INBOX_ITEMS))
    registry = connectors.connector_registry()
    try:
        result = registry[key].read(
            school_id,
            connectors.ConnectorQuery(limit=capped),
            person_id=_clean_person(person_id),
        )
    except connectors.ConnectorError as exc:
        return _blocked_read(school_id, key, "CONNECTOR_BLOCKED", str(exc)[:300])
    return {
        "status": "OK",
        "school_id": school_id,
        "connector": key,
        "source": result.source,
        "as_of": result.fetched_at,
        "row_count": len(result.items),
        "pii_redactions": int(result.evidence.get("pii_redactions") or 0),
        "items": [
            {
                "external_id": item.external_id,
                "summary": item.summary,
                "occurred_at": item.occurred_at,
                "labels": list(item.labels),
                "pii_scrubbed": item.pii_scrubbed,
            }
            for item in result.items
        ],
        "evidence": dict(result.evidence),
        "alan_can_write": False,
    }


def inbox(school_id: str, person_id: Optional[str],
          limit: int = 5) -> dict[str, Any]:
    """The caller's own Gmail preview.  Read-only and PII-scrubbed."""
    return _read(school_id, person_id, "gmail", limit)


def calendar(school_id: str, person_id: Optional[str],
             limit: int = 5) -> dict[str, Any]:
    """The caller's own Calendar preview.  Read-only; creation needs approval."""
    return _read(school_id, person_id, "calendar", limit)


__all__ = [
    "CLASSROOM_CONNECTOR",
    "ClassroomNotConnected",
    "ConnectorAccountError",
    "ConnectorAccountNotFound",
    "classroom_token_provider",
    "resolve_token_ref",
    "DAY14_CONNECTORS",
    "LABELS",
    "MAX_INBOX_ITEMS",
    "TOKEN_REF",
    "account_for",
    "calendar",
    "connect",
    "health",
    "inbox",
    "list_accounts",
    "revoke",
]
