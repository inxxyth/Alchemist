"""Phase 1 P1.6 Alan Bridge enrolment, key rotation and signed receipts."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from alan_platform.tenancy import ActorContext, PrivilegeViolation
from gate.audit import AuditLog


class BridgeEnrollmentError(ValueError):
    """Bridge enrolment token or lifecycle failure."""


class BridgeReceiptError(ValueError):
    """Bridge signed receipt failed verification."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class BridgeEnrollment:
    enrollment_id: str
    connector_id: str
    group_id: str
    school_id: str
    entities: tuple[str, ...]
    token_hash: str
    key_id: str
    key_version: int
    created_at: datetime
    expires_at: datetime
    rotated_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None

    def active_for(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at


@dataclass(frozen=True)
class IssuedEnrolment:
    enrollment: BridgeEnrollment
    token: str


@dataclass(frozen=True)
class BridgeReceipt:
    receipt_id: str
    enrollment_id: str
    connector_id: str
    group_id: str
    school_id: str
    revision: int
    watermark: str
    row_count: int
    entities: tuple[str, ...]
    issued_at: str
    signature: str


class BridgeEnrollmentService:
    """Issue, authenticate, rotate and revoke scoped bridge enrolments."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = _utcnow,
        audit: Optional[AuditLog] = None,
    ) -> None:
        self._clock = clock
        self._audit = audit
        self._counter = 0
        self._enrollments: dict[tuple[str, str, str], BridgeEnrollment] = {}
        self._by_token_hash: dict[str, tuple[str, str, str]] = {}

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        return ts

    @staticmethod
    def _require_admin(actor: ActorContext) -> None:
        if actor.actor_type != "staff" or "it_admin" not in actor.role_ids:
            raise PrivilegeViolation("bridge enrolment requires an IT Admin session")

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _find(
        self, actor: ActorContext, enrollment_id: str
    ) -> tuple[tuple[str, str, str], BridgeEnrollment]:
        key = (actor.group_id, actor.school_id, enrollment_id)
        record = self._enrollments.get(key)
        if record is None:
            raise BridgeEnrollmentError("No bridge enrolment matches this tenant and id.")
        return key, record

    def enroll(
        self,
        actor: ActorContext,
        *,
        connector_id: str,
        entities: Sequence[str],
        ttl: timedelta = timedelta(days=90),
        now: Optional[datetime] = None,
    ) -> IssuedEnrolment:
        ts = self._now(now)
        self._require_admin(actor)
        if not isinstance(connector_id, str) or not connector_id.strip():
            raise BridgeEnrollmentError("connector_id is required")
        normalized_entities = tuple(
            sorted({str(item).strip() for item in entities if str(item).strip()})
        )
        if not normalized_entities:
            raise BridgeEnrollmentError("at least one read entity is required")
        if ttl <= timedelta(0):
            raise BridgeEnrollmentError("enrolment ttl must be positive")
        token = "brg_" + secrets.token_urlsafe(32)
        token_hash = self._token_hash(token)
        self._counter += 1
        enrollment_id = f"brg_{self._counter:04d}"
        enrollment = BridgeEnrollment(
            enrollment_id=enrollment_id,
            connector_id=connector_id.strip(),
            group_id=actor.group_id,
            school_id=actor.school_id,
            entities=normalized_entities,
            token_hash=token_hash,
            key_id="key-1",
            key_version=1,
            created_at=ts,
            expires_at=ts + ttl,
        )
        key = (actor.group_id, actor.school_id, enrollment_id)
        self._enrollments[key] = enrollment
        self._by_token_hash[token_hash] = key
        if self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="bridge.enrollment.created",
                subject_id=enrollment_id,
                payload={
                    "connector_id": enrollment.connector_id,
                    "entity_count": len(normalized_entities),
                    "key_id": enrollment.key_id,
                },
                occurred_at=ts,
            )
        return IssuedEnrolment(enrollment=enrollment, token=token)

    def authenticate(
        self, token: str, *, now: Optional[datetime] = None
    ) -> BridgeEnrollment:
        ts = self._now(now)
        if not isinstance(token, str) or not token.strip():
            raise BridgeEnrollmentError("Bridge enrolment token is required.")
        token_hash = self._token_hash(token)
        key = self._by_token_hash.get(token_hash)
        if key is None:
            raise BridgeEnrollmentError("Bridge enrolment token is not recognised.")
        enrollment = self._enrollments.get(key)
        if enrollment is None or enrollment.token_hash != token_hash:
            raise BridgeEnrollmentError("Bridge enrolment token is not recognised.")
        if enrollment.revoked_at is not None:
            raise BridgeEnrollmentError("This bridge enrolment has been revoked.")
        if ts >= enrollment.expires_at:
            raise BridgeEnrollmentError("This bridge enrolment has expired.")
        return enrollment

    def rotate_key(
        self, actor: ActorContext, enrollment_id: str, *, now: Optional[datetime] = None
    ) -> IssuedEnrolment:
        ts = self._now(now)
        self._require_admin(actor)
        key, enrollment = self._find(actor, enrollment_id)
        if enrollment.revoked_at is not None:
            raise BridgeEnrollmentError("This bridge enrolment has been revoked.")
        token = "brg_" + secrets.token_urlsafe(32)
        token_hash = self._token_hash(token)
        self._by_token_hash.pop(enrollment.token_hash, None)
        updated = replace(
            enrollment,
            token_hash=token_hash,
            key_id=f"key-{enrollment.key_version + 1}",
            key_version=enrollment.key_version + 1,
            rotated_at=ts,
        )
        self._enrollments[key] = updated
        self._by_token_hash[token_hash] = key
        if self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="bridge.enrollment.rotated",
                subject_id=enrollment_id,
                payload={"key_id": updated.key_id, "key_version": updated.key_version},
                occurred_at=ts,
            )
        return IssuedEnrolment(enrollment=updated, token=token)

    def revoke(
        self, actor: ActorContext, enrollment_id: str, *, now: Optional[datetime] = None
    ) -> BridgeEnrollment:
        ts = self._now(now)
        self._require_admin(actor)
        key, enrollment = self._find(actor, enrollment_id)
        if enrollment.revoked_at is not None:
            return enrollment
        self._by_token_hash.pop(enrollment.token_hash, None)
        updated = replace(enrollment, revoked_at=ts)
        self._enrollments[key] = updated
        if self._audit is not None:
            self._audit.append(
                group_id=actor.group_id,
                school_id=actor.school_id,
                actor_id=actor.actor_id,
                event_type="bridge.enrollment.revoked",
                subject_id=enrollment_id,
                payload={"connector_id": enrollment.connector_id},
                occurred_at=ts,
            )
        return updated

    def list_enrollments(self, actor: ActorContext) -> tuple[BridgeEnrollment, ...]:
        self._require_admin(actor)
        return tuple(
            sorted(
                (
                    item
                    for (group_id, school_id, _), item in self._enrollments.items()
                    if group_id == actor.group_id and school_id == actor.school_id
                ),
                key=lambda item: item.enrollment_id,
            )
        )


class SignedReceiptService:
    """HMAC-signed receipts for bridge sync batches."""

    def __init__(
        self,
        *,
        secret: str,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not isinstance(secret, str) or len(secret.encode("utf-8")) < 32:
            raise ValueError("receipt signing secret must be at least 32 bytes")
        self._secret = secret.encode("utf-8")
        self._clock = clock

    def _now(self, now: Optional[datetime]) -> datetime:
        ts = now if now is not None else self._clock()
        if ts.tzinfo is None:
            raise ValueError("clock must be timezone-aware")
        return ts

    @staticmethod
    def _canonical(body: Mapping[str, Any]) -> bytes:
        return json.dumps(
            body, sort_keys=True, separators=(",", ":"), default=str
        ).encode("utf-8")

    def _sign(self, body: Mapping[str, Any]) -> str:
        return hmac.new(
            self._secret, self._canonical(body), hashlib.sha256
        ).hexdigest()

    def issue(
        self,
        *,
        enrollment: BridgeEnrollment,
        revision: int,
        watermark: str,
        row_count: int,
        entities: Sequence[str],
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ts = self._now(now)
        if revision < 0 or row_count < 0:
            raise BridgeReceiptError("revision and row_count must be non-negative")
        if not isinstance(watermark, str) or not watermark.strip():
            raise BridgeReceiptError("watermark is required")
        normalized_entities = tuple(sorted({str(item) for item in entities}))
        if not normalized_entities:
            raise BridgeReceiptError("entities are required")
        body: dict[str, Any] = {
            "receipt_id": "",
            "enrollment_id": enrollment.enrollment_id,
            "connector_id": enrollment.connector_id,
            "group_id": enrollment.group_id,
            "school_id": enrollment.school_id,
            "revision": int(revision),
            "watermark": watermark,
            "row_count": int(row_count),
            "entities": list(normalized_entities),
            "issued_at": ts.isoformat(),
        }
        body["receipt_id"] = "rcpt_" + hashlib.sha256(self._canonical(body)).hexdigest()[:16]
        body["signature"] = self._sign(body)
        body["hash_algorithm"] = "hmac-sha256"
        return body

    def verify(
        self,
        receipt: Mapping[str, Any],
        *,
        expected_group_id: Optional[str] = None,
        expected_school_id: Optional[str] = None,
    ) -> BridgeReceipt:
        if not isinstance(receipt, Mapping):
            raise BridgeReceiptError("receipt must be an object")
        supplied = receipt.get("signature")
        if not isinstance(supplied, str) or not supplied:
            raise BridgeReceiptError("receipt signature is missing")
        if receipt.get("hash_algorithm", "hmac-sha256") != "hmac-sha256":
            raise BridgeReceiptError("unsupported receipt signature algorithm")
        body = {
            key: value
            for key, value in receipt.items()
            if key not in ("signature", "hash_algorithm")
        }
        expected = self._sign(body)
        if not hmac.compare_digest(supplied, expected):
            raise BridgeReceiptError("receipt signature could not be verified")
        required = (
            "receipt_id",
            "enrollment_id",
            "connector_id",
            "group_id",
            "school_id",
            "revision",
            "watermark",
            "row_count",
            "entities",
            "issued_at",
        )
        missing = [key for key in required if key not in body]
        if missing:
            raise BridgeReceiptError("receipt is missing fields: " + ", ".join(missing))
        if expected_group_id is not None and body["group_id"] != expected_group_id:
            raise BridgeReceiptError("receipt group does not match the expected tenant")
        if expected_school_id is not None and body["school_id"] != expected_school_id:
            raise BridgeReceiptError("receipt school does not match the expected tenant")
        try:
            revision = int(body["revision"])
            row_count = int(body["row_count"])
            entities = tuple(str(item) for item in body["entities"])
        except (TypeError, ValueError) as exc:
            raise BridgeReceiptError("receipt fields are invalid") from exc
        return BridgeReceipt(
            receipt_id=str(body["receipt_id"]),
            enrollment_id=str(body["enrollment_id"]),
            connector_id=str(body["connector_id"]),
            group_id=str(body["group_id"]),
            school_id=str(body["school_id"]),
            revision=revision,
            watermark=str(body["watermark"]),
            row_count=row_count,
            entities=entities,
            issued_at=str(body["issued_at"]),
            signature=supplied,
        )
