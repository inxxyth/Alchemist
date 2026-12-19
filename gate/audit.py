"""Append-only, hash-chained audit log on synthetic storage."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

GENESIS_HASH = "0" * 64


class AuditError(ValueError):
    """Audit chain or input validation failure."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class AuditEvent:
    seq: int
    event_id: str
    occurred_at: datetime
    group_id: str
    school_id: str
    actor_id: str
    event_type: str
    subject_id: str
    payload_json: str
    prev_hash: str
    record_hash: str

    @property
    def payload(self) -> dict[str, Any]:
        return json.loads(self.payload_json)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "event_id": self.event_id,
            "occurred_at": self.occurred_at.isoformat(),
            "group_id": self.group_id,
            "school_id": self.school_id,
            "actor_id": self.actor_id,
            "event_type": self.event_type,
            "subject_id": self.subject_id,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
            "record_hash": self.record_hash,
        }


def _hash_event(
    *,
    seq: int,
    event_id: str,
    occurred_at: datetime,
    group_id: str,
    school_id: str,
    actor_id: str,
    event_type: str,
    subject_id: str,
    payload_json: str,
    prev_hash: str,
) -> str:
    canonical = "|".join(
        (
            str(seq),
            event_id,
            occurred_at.isoformat(),
            group_id,
            school_id,
            actor_id,
            event_type,
            subject_id,
            payload_json,
            prev_hash,
        )
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditLog:
    """In-memory append-only audit log for the Phase 0 spike.

    Exposes no update/delete method; every append links to the previous hash.
    """

    def __init__(self, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._clock = clock
        self._events: list[AuditEvent] = []

    def append(
        self,
        *,
        group_id: str,
        school_id: str,
        actor_id: str,
        event_type: str,
        subject_id: str = "",
        payload: Optional[Mapping[str, Any]] = None,
        occurred_at: Optional[datetime] = None,
    ) -> AuditEvent:
        if not group_id or not school_id:
            raise AuditError("audit events require group_id and school_id")
        if not actor_id or not event_type:
            raise AuditError("audit events require actor_id and event_type")
        ts = occurred_at if occurred_at is not None else self._clock()
        if ts.tzinfo is None:
            raise AuditError("audit timestamp must be timezone-aware")
        seq = len(self._events) + 1
        event_id = f"aud_{seq:06d}"
        payload_json = json.dumps(
            dict(payload or {}), sort_keys=True, separators=(",", ":"), default=str
        )
        prev_hash = self._events[-1].record_hash if self._events else GENESIS_HASH
        record_hash = _hash_event(
            seq=seq,
            event_id=event_id,
            occurred_at=ts,
            group_id=group_id,
            school_id=school_id,
            actor_id=actor_id,
            event_type=event_type,
            subject_id=subject_id,
            payload_json=payload_json,
            prev_hash=prev_hash,
        )
        event = AuditEvent(
            seq=seq,
            event_id=event_id,
            occurred_at=ts,
            group_id=group_id,
            school_id=school_id,
            actor_id=actor_id,
            event_type=event_type,
            subject_id=subject_id,
            payload_json=payload_json,
            prev_hash=prev_hash,
            record_hash=record_hash,
        )
        self._events.append(event)
        return event

    def events(self) -> tuple[AuditEvent, ...]:
        return tuple(self._events)

    def for_tenant(self, group_id: str, school_id: str) -> tuple[AuditEvent, ...]:
        return tuple(
            e
            for e in self._events
            if e.group_id == group_id and e.school_id == school_id
        )

    def find(
        self,
        *,
        group_id: str,
        school_id: str,
        event_type: str,
    ) -> tuple[AuditEvent, ...]:
        return tuple(
            e
            for e in self._events
            if e.group_id == group_id
            and e.school_id == school_id
            and e.event_type == event_type
        )

    def count(self, event_type: Optional[str] = None) -> int:
        if event_type is None:
            return len(self._events)
        return sum(1 for e in self._events if e.event_type == event_type)

    def verify_chain(
        self, *, group_id: Optional[str] = None, school_id: Optional[str] = None
    ) -> bool:
        _ = (group_id, school_id)
        prev = GENESIS_HASH
        for idx, event in enumerate(self._events, start=1):
            if event.seq != idx or event.prev_hash != prev:
                return False
            expected = _hash_event(
                seq=event.seq,
                event_id=event.event_id,
                occurred_at=event.occurred_at,
                group_id=event.group_id,
                school_id=event.school_id,
                actor_id=event.actor_id,
                event_type=event.event_type,
                subject_id=event.subject_id,
                payload_json=event.payload_json,
                prev_hash=event.prev_hash,
            )
            if expected != event.record_hash:
                return False
            prev = event.record_hash
        return True
