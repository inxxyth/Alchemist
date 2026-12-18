"""Phase 5 P5.7 SIEM NDJSON export with deterministic per-tenant cursors.

Exports ``ent_audit_log`` rows for one authenticated tenant ordered by the
global ``seq`` cursor. Payloads/subjects are redacted before serialization;
hash-chain fields (``prev_hash``/``record_hash``) and event ordering are kept
intact. No network sink is built in; callers can pull pages or push them to
an injected callable.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

import psycopg
from psycopg.rows import dict_row

from alan_platform.tenancy import ActorContext
from app.db import tenant_cursor
from app.observability import redact_text, redact_value

SIEM_SCHEMA_VERSION = "siem.ndjson.v1"
CURSOR_PREFIX = "siem1:"
MAX_EXPORT_LIMIT = 1000


class SiemError(RuntimeError):
    """Safe SIEM export failure without raw row data, secrets or DSNs."""

    def __init__(self, message: str, *, code: str = "SIEM_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _require_int(value: Any, name: str, *, minimum: int, maximum: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SiemError(f"{name} must be an integer.", code="INVALID_CURSOR")
    if value < minimum or (maximum is not None and value > maximum):
        raise SiemError(f"{name} is outside the allowed range.", code="INVALID_CURSOR")
    return value


def encode_cursor(seq: int) -> str:
    value = _require_int(seq, "cursor", minimum=0)
    return f"{CURSOR_PREFIX}{value}"


def decode_cursor(cursor: Optional[str | int]) -> int:
    if cursor is None:
        return 0
    if isinstance(cursor, bool):
        raise SiemError("The SIEM cursor is invalid.", code="INVALID_CURSOR")
    if isinstance(cursor, int):
        return _require_int(cursor, "cursor", minimum=0)
    if not isinstance(cursor, str):
        raise SiemError("The SIEM cursor is invalid.", code="INVALID_CURSOR")
    candidate = cursor.strip()
    if not candidate:
        return 0
    if candidate.startswith(CURSOR_PREFIX):
        raw = candidate[len(CURSOR_PREFIX) :]
    else:
        raw = candidate
    if not raw.isdigit():
        raise SiemError("The SIEM cursor is invalid.", code="INVALID_CURSOR")
    return _require_int(int(raw), "cursor", minimum=0)


@dataclass(frozen=True)
class SiemExport:
    records: tuple[dict[str, Any], ...]
    ndjson: str
    cursor: str
    next_cursor: str
    last_seq: int
    limit: int

    def __repr__(self) -> str:
        return (
            f"SiemExport(count={len(self.records)}, cursor={self.cursor!r}, "
            f"next_cursor={self.next_cursor!r}, last_seq={self.last_seq})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SIEM_SCHEMA_VERSION,
            "events": [dict(record) for record in self.records],
            "cursor": self.cursor,
            "next_cursor": self.next_cursor,
            "last_seq": self.last_seq,
            "count": len(self.records),
        }


def _iso_time(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).isoformat()
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _redacted_event(
    row: Mapping[str, Any], *, extra_terms: Iterable[str] = ()
) -> dict[str, Any]:
    payload = row.get("payload_json")
    if isinstance(payload, (dict, list)):
        safe_payload = redact_value(payload, extra_terms=extra_terms)
    elif payload is None:
        safe_payload = {}
    else:
        safe_payload = redact_text(str(payload), extra_terms=extra_terms).text
    return {
        "schema_version": SIEM_SCHEMA_VERSION,
        "seq": int(row["seq"]),
        "event_id": redact_text(str(row["event_id"]), extra_terms=extra_terms).text,
        "occurred_at": _iso_time(row["occurred_at"]),
        "group_id": str(row["group_id"]),
        "school_id": str(row["school_id"]),
        "actor_id": redact_text(
            str(row["actor_id"] or ""), extra_terms=extra_terms
        ).text,
        "event_type": redact_text(
            str(row["event_type"] or ""), extra_terms=extra_terms
        ).text,
        "subject_id": redact_text(
            str(row["subject_id"] or ""), extra_terms=extra_terms
        ).text,
        "payload": safe_payload,
        "prev_hash": str(row["prev_hash"] or ""),
        "record_hash": str(row["record_hash"] or ""),
    }


def export_siem_events(
    conn: Any,
    actor: ActorContext,
    *,
    after_cursor: Optional[str | int] = None,
    after_seq: Optional[int] = None,
    limit: int = 100,
    extra_terms: Iterable[str] = (),
) -> SiemExport:
    """Return one deterministic NDJSON page for the actor's tenant."""
    cursor_seq = decode_cursor(after_cursor)
    if after_seq is not None:
        seq_value = _require_int(after_seq, "after_seq", minimum=0)
        if after_cursor is not None and seq_value != cursor_seq:
            raise SiemError(
                "The SIEM cursor parameters do not match.", code="INVALID_CURSOR"
            )
        cursor_seq = seq_value
    page_limit = _require_int(
        limit, "limit", minimum=1, maximum=MAX_EXPORT_LIMIT
    )
    terms = tuple(extra_terms)
    with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
        cur.row_factory = dict_row
        rows = cur.execute(
            "SELECT seq, event_id, occurred_at, group_id, school_id, actor_id, "
            "event_type, subject_id, payload_json, prev_hash, record_hash "
            "FROM ent_audit_log "
            "WHERE group_id = %s AND school_id = %s AND seq > %s "
            "ORDER BY seq ASC LIMIT %s",
            (actor.group_id, actor.school_id, cursor_seq, page_limit),
        ).fetchall()
    records: list[dict[str, Any]] = []
    last_seq = cursor_seq
    seen_event_ids: set[str] = set()
    for row in rows:
        if (
            str(row["group_id"]) != actor.group_id
            or str(row["school_id"]) != actor.school_id
        ):
            raise SiemError(
                "The audit export returned data outside the authenticated tenant.",
                code="TENANT_DENIED",
            )
        seq = int(row["seq"])
        if seq <= last_seq:
            raise SiemError(
                "The audit export cursor did not advance deterministically.",
                code="CURSOR_ERROR",
            )
        event_id = str(row["event_id"])
        if event_id in seen_event_ids:
            raise SiemError(
                "The audit export returned a duplicate event id.",
                code="CURSOR_ERROR",
            )
        seen_event_ids.add(event_id)
        last_seq = seq
        records.append(_redacted_event(row, extra_terms=terms))
    ndjson = "".join(
        json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
        for record in records
    )
    return SiemExport(
        records=tuple(records),
        ndjson=ndjson,
        cursor=encode_cursor(cursor_seq),
        next_cursor=encode_cursor(last_seq),
        last_seq=last_seq,
        limit=page_limit,
    )


export_siem_ndjson = export_siem_events


def parse_siem_ndjson(payload: str) -> tuple[dict[str, Any], ...]:
    """Parse an NDJSON export body; rejects malformed lines."""
    if not isinstance(payload, str):
        raise SiemError("The SIEM export body must be text.", code="INVALID_EXPORT")
    records: list[dict[str, Any]] = []
    for line in payload.splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            raise SiemError(
                "The SIEM export contains a malformed line.", code="INVALID_EXPORT"
            ) from None
        if not isinstance(parsed, dict):
            raise SiemError(
                "The SIEM export contained an unexpected record.", code="INVALID_EXPORT"
            )
        records.append(parsed)
    return tuple(records)


def verify_siem_chain(
    records: Sequence[Mapping[str, Any]],
    *,
    expected_prev_hash: Optional[str] = None,
) -> bool:
    """Verify cursor order, unique event ids and hash-chain linkage."""
    prev_hash = expected_prev_hash
    previous_seq: Optional[int] = None
    seen_event_ids: set[str] = set()
    for record in records:
        try:
            seq = record["seq"]
            event_id = str(record["event_id"])
            row_prev = str(record["prev_hash"])
            row_hash = str(record["record_hash"])
        except (KeyError, TypeError):
            return False
        if isinstance(seq, bool) or not isinstance(seq, int):
            return False
        if previous_seq is not None and seq <= previous_seq:
            return False
        if event_id in seen_event_ids:
            return False
        if not row_hash:
            return False
        if prev_hash is not None and row_prev != prev_hash:
            return False
        seen_event_ids.add(event_id)
        prev_hash = row_hash
        previous_seq = seq
    return True


class PostgresSiemExporter:
    """Pull/push cursor reader over Postgres ``ent_audit_log``."""

    def __init__(self, dsn: str, *, connect_timeout: int = 5) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise SiemError("A PostgreSQL URL is required for SIEM export.", code="CONFIG_ERROR")
        self._dsn = dsn
        self._connect_timeout = int(connect_timeout)

    def __repr__(self) -> str:
        return "<PostgresSiemExporter dsn=<redacted>>"

    def pull(
        self,
        actor: ActorContext,
        *,
        after_cursor: Optional[str | int] = None,
        after_seq: Optional[int] = None,
        limit: int = 100,
        extra_terms: Iterable[str] = (),
    ) -> SiemExport:
        try:
            with psycopg.connect(self._dsn, connect_timeout=self._connect_timeout) as conn:
                return export_siem_events(
                    conn,
                    actor,
                    after_cursor=after_cursor,
                    after_seq=after_seq,
                    limit=limit,
                    extra_terms=extra_terms,
                )
        except SiemError:
            raise
        except psycopg.Error:
            raise SiemError(
                "The audit export store is temporarily unavailable.",
                code="STORE_UNAVAILABLE",
            ) from None

    def iter_pages(
        self,
        actor: ActorContext,
        *,
        after_cursor: Optional[str | int] = None,
        limit: int = 100,
        max_pages: int = 100,
        extra_terms: Iterable[str] = (),
    ) -> Iterator[SiemExport]:
        if max_pages < 1:
            raise SiemError("max_pages must be positive.", code="INVALID_REQUEST")
        cursor = after_cursor
        for _ in range(max_pages):
            page = self.pull(
                actor,
                after_cursor=cursor,
                limit=limit,
                extra_terms=extra_terms,
            )
            yield page
            if not page.records:
                return
            cursor = page.next_cursor

    def push(
        self,
        actor: ActorContext,
        sink: Callable[[SiemExport], Any],
        *,
        after_cursor: Optional[str | int] = None,
        limit: int = 100,
        max_batches: int = 100,
        extra_terms: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Push pages to an injected callable sink (no built-in network client)."""
        total_events = 0
        batches = 0
        next_cursor = encode_cursor(decode_cursor(after_cursor))
        for page in self.iter_pages(
            actor,
            after_cursor=after_cursor,
            limit=limit,
            max_pages=max_batches,
            extra_terms=extra_terms,
        ):
            if not page.records:
                next_cursor = page.next_cursor
                break
            sink(page)
            batches += 1
            total_events += len(page.records)
            next_cursor = page.next_cursor
        return {
            "batches": batches,
            "events": total_events,
            "next_cursor": next_cursor,
        }


SiemExporter = PostgresSiemExporter
