"""Phase 5 P5.7 encrypted tenant backup/restore and restore-drill metadata.

Exports a tenant's logical rows from the first-slice additive migrations
(0001/0002/0005) into an integrity-checked archive encrypted with the existing
``alan_platform.deployment`` SyntheticKms/ByokKeyManager contract. This is an
explicitly synthetic/local encryption adapter for drills and tests, not a
production HSM. Restore only inserts rows (never DROP/TRUNCATE) inside a
tenant-scoped RLS transaction and verifies manifest counts/hashes afterwards.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from uuid import UUID

import psycopg
from psycopg.rows import dict_row, tuple_row
from psycopg.sql import Identifier, SQL
from psycopg.types.json import Jsonb

from alan_platform.deployment import (
    ByokKeyManager,
    DeploymentError,
    SyntheticKms,
    WrappedEnvelope,
)
from alan_platform.resilience import DESIGN_TARGETS
from alan_platform.tenancy import ActorContext
from app.db import tenant_cursor
from gate.audit import AuditLog

BACKUP_FORMAT_VERSION = "alan.backup.v1"
SCHEMA_VERSION = "phase5-first-slice-0001-0002-0005"
DEFAULT_KEY_REF = "backup-key"
_TYPE_TAG = "__alan_archive_type__"


class BackupError(RuntimeError):
    """Safe backup/restore failure without archive contents, secrets or DSNs."""

    def __init__(self, message: str, *, code: str = "BACKUP_ERROR") -> None:
        super().__init__(message)
        self.code = code


class BackupIntegrityError(BackupError):
    def __init__(
        self,
        message: str = "Backup archive failed integrity verification.",
        *,
        code: str = "INTEGRITY_FAILED",
    ) -> None:
        super().__init__(message, code=code)


class BackupTenantError(BackupError):
    def __init__(
        self,
        message: str = "Backup archive belongs to another tenant.",
        *,
        code: str = "TENANT_MISMATCH",
    ) -> None:
        super().__init__(message, code=code)


@dataclass(frozen=True)
class TableSpec:
    name: str
    scope: str  # group | school | group_or_school


# Ordered to satisfy foreign keys during restore. Only tables from the
# first-slice migrations 0001/0002/0005 are backed up; later packages add
# their own tables additively.
TENANT_TABLES: tuple[TableSpec, ...] = (
    TableSpec("ent_group", "group"),
    TableSpec("ent_school", "school"),
    TableSpec("ent_identity", "school"),
    TableSpec("ent_role_assignment", "school"),
    TableSpec("ent_session", "school"),
    TableSpec("ent_scim_identity", "school"),
    TableSpec("ent_service_identity", "school"),
    TableSpec("ent_approval_action", "school"),
    TableSpec("ent_approval_decision", "school"),
    TableSpec("ent_approval_token", "school"),
    TableSpec("ent_action_outbox", "school"),
    TableSpec("ent_audit_log", "school"),
    TableSpec("ent_evidence_item", "school"),
    TableSpec("ent_csdm_entity", "school"),
    TableSpec("ent_csdm_bronze_batch", "school"),
    TableSpec("ent_csdm_watermark", "school"),
    TableSpec("ent_data_health", "school"),
    TableSpec("ent_metric_definition", "school"),
    TableSpec("ent_metric_result", "school"),
    TableSpec("ent_skill", "school"),
    TableSpec("ent_skill_registry_state", "school"),
    TableSpec("ent_skill_eval", "school"),
    TableSpec("ent_skill_telemetry", "school"),
    TableSpec("ent_marketplace_pack", "group_or_school"),
    TableSpec("ent_proactive_signal", "school"),
    TableSpec("ent_proactive_case", "school"),
    TableSpec("ent_case_decision", "school"),
    TableSpec("ent_today_brief", "school"),
    TableSpec("ent_proactive_task", "school"),
    TableSpec("ent_worker_job", "school"),
    TableSpec("ent_scheduler_run", "school"),
    TableSpec("ent_worker_heartbeat", "school"),
)
TABLE_NAMES = tuple(spec.name for spec in TENANT_TABLES)
_SERIAL_COLUMNS = (
    ("ent_role_assignment", "assignment_id"),
    ("ent_audit_log", "seq"),
    ("ent_skill_telemetry", "telemetry_id"),
    ("ent_case_decision", "decision_id"),
)
_CORE_MANIFEST_KEYS = (
    "format",
    "schema_version",
    "created_at",
    "tenant",
    "tables",
    "total_rows",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(ts: Optional[datetime], clock: Callable[[], datetime]) -> datetime:
    value = ts if ts is not None else clock()
    if value.tzinfo is None:
        raise BackupError(
            "Backup timestamps must be timezone-aware.", code="TIME_ERROR"
        )
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _encode_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        return {_TYPE_TAG: "timestamptz", "value": value.isoformat()}
    if isinstance(value, date):
        return {_TYPE_TAG: "date", "value": value.isoformat()}
    if isinstance(value, time):
        return {_TYPE_TAG: "time", "value": value.isoformat()}
    if isinstance(value, Decimal):
        return {_TYPE_TAG: "decimal", "value": str(value)}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {
            _TYPE_TAG: "bytes",
            "value": base64.b64encode(bytes(value)).decode("ascii"),
        }
    if isinstance(value, UUID):
        return {_TYPE_TAG: "uuid", "value": str(value)}
    if isinstance(value, Mapping):
        return {
            str(key): _encode_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_encode_value(item) for item in value]
    raise BackupError(
        "The backup contains an unsupported column value type.", code="ENCODING_ERROR"
    )


def _decode_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        tag = value.get(_TYPE_TAG)
        if isinstance(tag, str) and set(value.keys()) <= {_TYPE_TAG, "value"}:
            raw = value.get("value")
            try:
                if tag == "timestamptz":
                    return datetime.fromisoformat(str(raw))
                if tag == "date":
                    return date.fromisoformat(str(raw))
                if tag == "time":
                    return time.fromisoformat(str(raw))
                if tag == "decimal":
                    return Decimal(str(raw))
                if tag == "bytes":
                    return base64.b64decode(str(raw).encode("ascii"), validate=True)
                if tag == "uuid":
                    return UUID(str(raw))
            except (ValueError, TypeError):
                raise BackupIntegrityError(
                    "Backup archive contains an invalid typed value."
                ) from None
            raise BackupIntegrityError(
                "Backup archive contains an unknown typed value."
            )
        return {str(key): _decode_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode_value(item) for item in value]
    return value


def _table_hash(encoded_rows: list[Mapping[str, Any]]) -> str:
    canonical_rows = sorted(_canonical_json(row) for row in encoded_rows)
    return hashlib.sha256("\n".join(canonical_rows).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class BackupArchive:
    format_version: str
    manifest: Mapping[str, Any] = field(repr=False)
    envelope: Mapping[str, Any] = field(repr=False)

    def __repr__(self) -> str:
        tenant = self.manifest.get("tenant") if isinstance(self.manifest, Mapping) else {}
        return (
            f"BackupArchive(format={self.format_version!r}, "
            f"tenant={tenant!r}, envelope=<encrypted>)"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format_version,
            "manifest": dict(self.manifest),
            "envelope": dict(self.envelope),
        }

    def to_json(self) -> str:
        return _canonical_json(self.to_dict())

    def write_file(self, path: str | Path) -> None:
        target = Path(path)
        target.write_text(self.to_json(), encoding="utf-8")
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BackupArchive":
        if not isinstance(data, Mapping):
            raise BackupIntegrityError("Backup archive must be an object.")
        format_version = data.get("format")
        manifest = data.get("manifest")
        envelope = data.get("envelope")
        if (
            format_version != BACKUP_FORMAT_VERSION
            or not isinstance(manifest, Mapping)
            or not isinstance(envelope, Mapping)
        ):
            raise BackupIntegrityError("Backup archive envelope is malformed.")
        return cls(
            format_version=str(format_version),
            manifest=dict(manifest),
            envelope=dict(envelope),
        )

    @classmethod
    def from_json(cls, payload: str) -> "BackupArchive":
        try:
            data = json.loads(payload)
        except (TypeError, json.JSONDecodeError):
            raise BackupIntegrityError("Backup archive is not valid JSON.") from None
        return cls.from_dict(data)


def _scope_filter(
    spec: TableSpec, group_id: str, school_id: str
) -> tuple[str, tuple[Any, ...]]:
    if spec.scope == "group":
        return "group_id = %s", (group_id,)
    if spec.scope == "school":
        return "group_id = %s AND school_id = %s", (group_id, school_id)
    if spec.scope == "group_or_school":
        return (
            "group_id = %s AND (school_id = %s OR school_id IS NULL)",
            (group_id, school_id),
        )
    raise BackupError("Unknown backup table scope.", code="CONFIG_ERROR")


def _table_columns(cur: Any, conn: Any, table: str) -> tuple[list[str], dict[str, str]]:
    cur.row_factory = dict_row
    rows = cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
        (table,),
    ).fetchall()
    if not rows:
        raise BackupError(
            "A required tenant table is missing from the database schema.",
            code="SCHEMA_MISMATCH",
        )
    columns = [str(row["column_name"]) for row in rows]
    types = {str(row["column_name"]): str(row["data_type"]) for row in rows}
    return columns, types


def _primary_key_columns(cur: Any, conn: Any, table: str) -> list[str]:
    cur.row_factory = dict_row
    rows = cur.execute(
        "SELECT a.attname AS column_name "
        "FROM pg_index i "
        "JOIN pg_class c ON c.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
        "WHERE n.nspname = 'public' AND c.relname = %s AND i.indisprimary "
        "ORDER BY array_position(i.indkey, a.attnum)",
        (table,),
    ).fetchall()
    return [str(row["column_name"]) for row in rows]


def _snapshot_tenant(
    conn: Any, group_id: str, school_id: str
) -> dict[str, Any]:
    tables: dict[str, list[dict[str, Any]]] = {}
    metadata: list[dict[str, Any]] = []
    total_rows = 0
    with tenant_cursor(conn, group_id, school_id) as cur:
        for spec in TENANT_TABLES:
            columns, _types = _table_columns(cur, conn, spec.name)
            pk_columns = _primary_key_columns(cur, conn, spec.name)
            order_columns = pk_columns if pk_columns else columns
            where, params = _scope_filter(spec, group_id, school_id)
            col_sql = ", ".join(Identifier(column).as_string(conn) for column in columns)
            table_sql = Identifier(spec.name).as_string(conn)
            order_sql = ", ".join(
                Identifier(column).as_string(conn) for column in order_columns
            )
            cur.row_factory = dict_row
            rows = cur.execute(
                f"SELECT {col_sql} FROM {table_sql} WHERE {where} ORDER BY {order_sql}",
                params,
            ).fetchall()
            encoded_rows = [
                {column: _encode_value(row[column]) for column in columns}
                for row in rows
            ]
            tables[spec.name] = encoded_rows
            count = len(encoded_rows)
            total_rows += count
            metadata.append(
                {
                    "table": spec.name,
                    "scope": spec.scope,
                    "columns": columns,
                    "row_count": count,
                    "content_hash": _table_hash(encoded_rows),
                }
            )
    return {
        "tables": tables,
        "metadata": metadata,
        "total_rows": total_rows,
    }


def _ensure_backup_key(
    key_manager: ByokKeyManager,
    actor: ActorContext,
    *,
    key_ref: str,
    now: datetime,
) -> None:
    try:
        key_manager.register_key(actor, key_ref=key_ref, now=now)
    except DeploymentError as exc:
        if getattr(exc, "code", "") == "ALREADY_EXISTS":
            return
        raise BackupError(
            "The synthetic backup key could not be registered for this tenant.",
            code="KEY_ERROR",
        ) from None


def _ensure_key_version(
    key_manager: ByokKeyManager,
    actor: ActorContext,
    *,
    key_ref: str,
    key_version: int,
    now: datetime,
) -> None:
    """Register/rotate the synthetic key so an archive remains readable."""
    _ensure_backup_key(key_manager, actor, key_ref=key_ref, now=now)
    active = {
        str(item.get("key_ref")): int(item.get("active_version", 0))
        for item in key_manager.inventory(actor)
    }.get(key_ref, 0)
    while active < key_version:
        try:
            rotated = key_manager.rotate_key(actor, key_ref=key_ref, now=now)
        except DeploymentError:
            raise BackupError(
                "The backup key version required by the archive is not available.",
                code="KEY_ERROR",
            ) from None
        active = int(rotated.active_version)
    if active < key_version:
        raise BackupError(
            "The backup key version required by the archive is not available.",
            code="KEY_ERROR",
        )


def export_tenant_backup(
    conn: Any,
    actor: ActorContext,
    *,
    key_manager: ByokKeyManager,
    key_ref: str = DEFAULT_KEY_REF,
    now: Optional[datetime] = None,
    nonce: Optional[bytes] = None,
    clock: Callable[[], datetime] = _utcnow,
) -> BackupArchive:
    """Create an encrypted, integrity-manifested tenant backup archive."""
    ts = _aware(now, clock)
    if not isinstance(actor, ActorContext):
        raise BackupError("A tenant actor is required for backup.", code="INVALID_INPUT")
    if not isinstance(key_ref, str) or not key_ref.strip():
        raise BackupError("A backup key reference is required.", code="INVALID_INPUT")
    snapshot = _snapshot_tenant(conn, actor.group_id, actor.school_id)
    core: dict[str, Any] = {
        "format": BACKUP_FORMAT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "created_at": ts.isoformat(),
        "tenant": {"group_id": actor.group_id, "school_id": actor.school_id},
        "tables": snapshot["metadata"],
        "total_rows": snapshot["total_rows"],
    }
    manifest_sha256 = _sha256_text(_canonical_json(core))
    plaintext = _canonical_json(
        {
            "manifest_sha256": manifest_sha256,
            "manifest": core,
            "tables": snapshot["tables"],
        }
    ).encode("utf-8")
    payload_sha256 = hashlib.sha256(plaintext).hexdigest()
    _ensure_backup_key(key_manager, actor, key_ref=key_ref, now=ts)
    try:
        envelope = key_manager.wrap(
            actor,
            key_ref=key_ref,
            plaintext=plaintext,
            nonce=nonce,
            now=ts,
        )
    except DeploymentError:
        raise BackupError(
            "The backup could not be encrypted with the synthetic key.",
            code="ENCRYPTION_FAILED",
        ) from None
    manifest = dict(core)
    manifest["manifest_sha256"] = manifest_sha256
    manifest["payload_sha256"] = payload_sha256
    manifest["encryption"] = {
        "provider": "SyntheticKms",
        "contract": "ByokKeyManager",
        "synthetic_local": True,
        "production_hsm": False,
        "key_ref": key_ref,
        "tenant_key": envelope.tenant_key,
        "key_version": envelope.key_version,
    }
    return BackupArchive(
        format_version=BACKUP_FORMAT_VERSION,
        manifest=manifest,
        envelope=envelope.to_dict(),
    )


def _coerce_archive(archive: BackupArchive | Mapping[str, Any] | str) -> BackupArchive:
    if isinstance(archive, BackupArchive):
        return archive
    if isinstance(archive, str):
        return BackupArchive.from_json(archive)
    if isinstance(archive, Mapping):
        return BackupArchive.from_dict(archive)
    raise BackupIntegrityError("Backup archive input is malformed.")


def _envelope_from_dict(data: Mapping[str, Any]) -> WrappedEnvelope:
    required = ("tenant_key", "key_ref", "key_version", "nonce", "ciphertext", "tag")
    if set(data.keys()) != set(required):
        raise BackupIntegrityError("Backup archive envelope is malformed.")
    try:
        return WrappedEnvelope(
            tenant_key=str(data["tenant_key"]),
            key_ref=str(data["key_ref"]),
            key_version=int(data["key_version"]),
            nonce=str(data["nonce"]),
            ciphertext=str(data["ciphertext"]),
            tag=str(data["tag"]),
        )
    except (TypeError, ValueError):
        raise BackupIntegrityError("Backup archive envelope is malformed.") from None


def _validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    tenant = manifest.get("tenant")
    if not isinstance(tenant, Mapping):
        raise BackupIntegrityError("Backup manifest tenant is missing.")
    group_id = tenant.get("group_id")
    school_id = tenant.get("school_id")
    if not isinstance(group_id, str) or not isinstance(school_id, str):
        raise BackupIntegrityError("Backup manifest tenant is malformed.")
    tables = manifest.get("tables")
    if not isinstance(tables, list):
        raise BackupIntegrityError("Backup manifest table list is malformed.")
    meta_by_name: dict[str, Mapping[str, Any]] = {}
    for item in tables:
        if not isinstance(item, Mapping):
            raise BackupIntegrityError("Backup manifest table entry is malformed.")
        name = item.get("table")
        if not isinstance(name, str) or name not in TABLE_NAMES:
            raise BackupIntegrityError("Backup archive contains an unknown table.")
        if name in meta_by_name:
            raise BackupIntegrityError("Backup manifest contains duplicate tables.")
        columns = item.get("columns")
        if not isinstance(columns, list) or not columns:
            raise BackupIntegrityError("Backup manifest columns are malformed.")
        row_count = item.get("row_count")
        content_hash = item.get("content_hash")
        if (
            isinstance(row_count, bool)
            or not isinstance(row_count, int)
            or row_count < 0
            or not isinstance(content_hash, str)
            or len(content_hash) != 64
        ):
            raise BackupIntegrityError("Backup manifest table metadata is malformed.")
        meta_by_name[name] = item
    if set(meta_by_name) != set(TABLE_NAMES):
        raise BackupIntegrityError("Backup manifest does not cover the tenant tables.")
    total_rows = manifest.get("total_rows")
    if isinstance(total_rows, bool) or not isinstance(total_rows, int):
        raise BackupIntegrityError("Backup manifest total row count is malformed.")
    return meta_by_name


def _sync_sequences(cur: Any) -> None:
    cur.row_factory = tuple_row
    for table, column in _SERIAL_COLUMNS:
        seq_name = cur.execute(
            "SELECT pg_get_serial_sequence(%s, %s)", (f"public.{table}", column)
        ).fetchone()
        if not seq_name or seq_name[0] is None:
            continue
        max_row = cur.execute(
            SQL("SELECT max({}) FROM {}").format(
                Identifier(column), Identifier(table)
            )
        ).fetchone()
        if max_row is not None and max_row[0] is not None:
            cur.execute(
                "SELECT setval(%s::regclass, %s, true)",
                (str(seq_name[0]), int(max_row[0])),
            )


def restore_tenant_backup(
    conn: Any,
    actor: ActorContext,
    archive: BackupArchive | Mapping[str, Any] | str,
    *,
    key_manager: ByokKeyManager,
    now: Optional[datetime] = None,
    clock: Callable[[], datetime] = _utcnow,
) -> dict[str, Any]:
    """Verify and restore an archive into the caller's fresh tenant database."""
    parsed = _coerce_archive(archive)
    manifest = parsed.manifest
    if not isinstance(actor, ActorContext):
        raise BackupError("A tenant actor is required for restore.", code="INVALID_INPUT")
    if manifest.get("format") != BACKUP_FORMAT_VERSION:
        raise BackupIntegrityError("Backup archive format is not supported.")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise BackupIntegrityError("Backup archive schema version is not supported.")
    tenant = manifest.get("tenant")
    if not isinstance(tenant, Mapping):
        raise BackupIntegrityError("Backup manifest tenant is missing.")
    if (
        tenant.get("group_id") != actor.group_id
        or tenant.get("school_id") != actor.school_id
    ):
        raise BackupTenantError("Backup archive belongs to another tenant.")
    envelope = _envelope_from_dict(parsed.envelope)
    if envelope.key_version < 1:
        raise BackupIntegrityError("Backup archive key version is malformed.")
    expected_tenant_key = f"{actor.group_id}/{actor.school_id}"
    if envelope.tenant_key != expected_tenant_key:
        raise BackupTenantError("Backup archive belongs to another tenant.")
    encryption = manifest.get("encryption")
    if (
        not isinstance(encryption, Mapping)
        or encryption.get("provider") != "SyntheticKms"
        or encryption.get("synthetic_local") is not True
        or encryption.get("production_hsm") is not False
        or encryption.get("key_ref") != envelope.key_ref
        or encryption.get("tenant_key") != envelope.tenant_key
        or encryption.get("key_version") != envelope.key_version
    ):
        raise BackupIntegrityError("Backup encryption metadata is malformed.")
    ts = _aware(now, clock)
    _ensure_key_version(
        key_manager,
        actor,
        key_ref=envelope.key_ref,
        key_version=envelope.key_version,
        now=ts,
    )
    try:
        plaintext = key_manager.unwrap(actor, envelope)
    except DeploymentError as exc:
        code = getattr(exc, "code", "")
        if code == "TENANT_DENIED":
            raise BackupTenantError("Backup archive belongs to another tenant.") from None
        if code == "TAMPERED":
            raise BackupIntegrityError(
                "Backup archive failed integrity verification."
            ) from None
        raise BackupIntegrityError(
            "Backup archive could not be decrypted."
        ) from None
    if hashlib.sha256(plaintext).hexdigest() != manifest.get("payload_sha256"):
        raise BackupIntegrityError("Backup archive payload digest does not match.")
    try:
        payload = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BackupIntegrityError("Backup archive payload is malformed.") from None
    if not isinstance(payload, Mapping):
        raise BackupIntegrityError("Backup archive payload is malformed.")
    if payload.get("manifest_sha256") != manifest.get("manifest_sha256"):
        raise BackupIntegrityError("Backup manifest digest does not match.")
    core_from_outer = {key: manifest.get(key) for key in _CORE_MANIFEST_KEYS}
    if _sha256_text(_canonical_json(core_from_outer)) != manifest.get("manifest_sha256"):
        raise BackupIntegrityError("Backup manifest failed integrity verification.")
    payload_core = payload.get("manifest")
    if not isinstance(payload_core, Mapping) or _canonical_json(
        payload_core
    ) != _canonical_json(core_from_outer):
        raise BackupIntegrityError(
            "Backup manifest does not match the encrypted payload."
        )
    meta_by_name = _validate_manifest(manifest)
    tables_payload = payload.get("tables")
    if not isinstance(tables_payload, Mapping) or set(tables_payload) != set(TABLE_NAMES):
        raise BackupIntegrityError("Backup payload table set is malformed.")
    total = 0
    for spec in TENANT_TABLES:
        rows = tables_payload[spec.name]
        meta = meta_by_name[spec.name]
        if not isinstance(rows, list):
            raise BackupIntegrityError("Backup payload table rows are malformed.")
        if len(rows) != meta["row_count"]:
            raise BackupIntegrityError("Backup table row count does not match manifest.")
        if _table_hash(rows) != meta["content_hash"]:
            raise BackupIntegrityError("Backup table content hash does not match manifest.")
        total += len(rows)
    if total != manifest.get("total_rows"):
        raise BackupIntegrityError("Backup total row count does not match manifest.")

    with tenant_cursor(conn, actor.group_id, actor.school_id) as cur:
        for spec in TENANT_TABLES:
            meta = meta_by_name[spec.name]
            actual_columns, column_types = _table_columns(cur, conn, spec.name)
            if list(meta["columns"]) != actual_columns:
                raise BackupIntegrityError(
                    "Backup archive does not match the current database schema."
                )
            rows = tables_payload[spec.name]
            if not rows:
                continue
            columns = actual_columns
            insert_sql = SQL(
                "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING"
            ).format(
                Identifier(spec.name),
                SQL(", ").join(Identifier(column) for column in columns),
                SQL(", ").join(SQL("%s") for _ in columns),
            )
            for row in rows:
                if not isinstance(row, Mapping) or set(row.keys()) != set(columns):
                    raise BackupIntegrityError("Backup row columns are malformed.")
                values: list[Any] = []
                for column in columns:
                    value = _decode_value(row[column])
                    if column_types[column] in ("jsonb", "json"):
                        value = Jsonb(value)
                    values.append(value)
                cur.execute(insert_sql, tuple(values))
        _sync_sequences(cur)

    restored_snapshot = _snapshot_tenant(conn, actor.group_id, actor.school_id)
    restored_by_name = {
        item["table"]: item for item in restored_snapshot["metadata"]
    }
    for spec in TENANT_TABLES:
        expected = meta_by_name[spec.name]
        actual = restored_by_name[spec.name]
        if (
            actual["row_count"] != expected["row_count"]
            or actual["content_hash"] != expected["content_hash"]
        ):
            raise BackupIntegrityError(
                "Restored data does not match the backup manifest."
            )
    return {
        "verified": True,
        "tables": {spec.name: int(meta_by_name[spec.name]["row_count"]) for spec in TENANT_TABLES},
        "total_rows": total,
        "manifest_sha256": manifest["manifest_sha256"],
        "tenant": {"group_id": actor.group_id, "school_id": actor.school_id},
    }


def run_restore_drill(
    source_conn: Any,
    target_conn: Any,
    actor: ActorContext,
    *,
    key_manager: ByokKeyManager,
    key_ref: str = DEFAULT_KEY_REF,
    clock: Callable[[], datetime] = _utcnow,
    nonce: Optional[bytes] = None,
) -> dict[str, Any]:
    """Export, restore into a fresh target and return RPO/RTO drill metadata."""
    backup_time = _aware(None, clock)
    archive = export_tenant_backup(
        source_conn,
        actor,
        key_manager=key_manager,
        key_ref=key_ref,
        now=backup_time,
        nonce=nonce,
    )
    restore_started = _aware(None, clock)
    summary = restore_tenant_backup(
        target_conn, actor, archive, key_manager=key_manager
    )
    restore_completed = _aware(None, clock)
    backup_created = datetime.fromisoformat(str(archive.manifest["created_at"]))
    observed_rpo_minutes = max(
        0.0, round((restore_started - backup_created).total_seconds() / 60.0, 4)
    )
    observed_rto_seconds = max(
        0.0, round((restore_completed - restore_started).total_seconds(), 4)
    )
    within_rpo = observed_rpo_minutes <= float(DESIGN_TARGETS.rpo_minutes)
    within_rto = observed_rto_seconds <= float(DESIGN_TARGETS.rto_hours) * 3600.0
    return {
        "drill_version": "alan.restore-drill.v1",
        "synthetic": True,
        "actor_id": actor.actor_id,
        "tenant": {"group_id": actor.group_id, "school_id": actor.school_id},
        "backup_created_at": archive.manifest["created_at"],
        "restore_started_at": restore_started.isoformat(),
        "restore_completed_at": restore_completed.isoformat(),
        "observed_rpo_minutes": observed_rpo_minutes,
        "observed_rto_seconds": observed_rto_seconds,
        "rpo_target_minutes": DESIGN_TARGETS.rpo_minutes,
        "rto_target_hours": DESIGN_TARGETS.rto_hours,
        "within_rpo": within_rpo,
        "within_rto": within_rto,
        "tables_verified": len(summary["tables"]),
        "row_counts_match": bool(summary["verified"]),
        "hashes_match": bool(summary["verified"]),
        "verified": bool(summary["verified"]),
        "manifest_sha256": archive.manifest["manifest_sha256"],
        "encryption": {
            "provider": "SyntheticKms",
            "synthetic_local": True,
            "production_hsm": False,
        },
    }


def _cli_actor(group_id: str, school_id: str) -> ActorContext:
    return ActorContext(
        actor_id="system:backup-cli",
        actor_type="staff",
        role_ids=("it_admin",),
        group_id=group_id,
        school_id=school_id,
        scopes=("backup",),
        session_id="backup-cli",
    )


def _cli_key_manager() -> ByokKeyManager:
    secret = os.environ.get("MSOE_SESSION_SECRET", "")
    if len(secret) < 32:
        raise BackupError(
            "MSOE_SESSION_SECRET must be configured for synthetic backup encryption.",
            code="CONFIG_ERROR",
        )
    return ByokKeyManager(kms=SyntheticKms(root_secret=secret), audit=AuditLog())


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.backup",
        description="Encrypted synthetic tenant backup/restore helper (local KMS contract).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    export_parser = sub.add_parser("export", help="Export one tenant archive")
    export_parser.add_argument("--group-id", required=True)
    export_parser.add_argument("--school-id", required=True)
    export_parser.add_argument("--out", required=True)
    export_parser.add_argument("--key-ref", default=DEFAULT_KEY_REF)
    restore_parser = sub.add_parser("restore", help="Restore one tenant archive")
    restore_parser.add_argument("--group-id", required=True)
    restore_parser.add_argument("--school-id", required=True)
    restore_parser.add_argument("--in", dest="in_path", required=True)
    restore_parser.add_argument("--key-ref", default=DEFAULT_KEY_REF)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    dsn = os.environ.get("MSOE_DATABASE_URL", "").strip()
    if not dsn:
        print("MSOE_DATABASE_URL is required to run backup/restore.", file=sys.stderr)
        return 2
    try:
        actor = _cli_actor(args.group_id, args.school_id)
        key_manager = _cli_key_manager()
        if args.command == "export":
            with psycopg.connect(dsn, connect_timeout=5) as conn:
                archive = export_tenant_backup(
                    conn, actor, key_manager=key_manager, key_ref=args.key_ref
                )
            archive.write_file(args.out)
            total_rows = sum(
                int(item["row_count"]) for item in archive.manifest["tables"]
            )
            print(
                f"backup exported: tables={len(archive.manifest['tables'])} "
                f"rows={total_rows}"
            )
            return 0
        if args.command == "restore":
            archive = BackupArchive.from_json(Path(args.in_path).read_text(encoding="utf-8"))
            with psycopg.connect(dsn, connect_timeout=5) as conn:
                summary = restore_tenant_backup(
                    conn, actor, archive, key_manager=key_manager
                )
            print(
                f"restore verified: tables={len(summary['tables'])} "
                f"rows={summary['total_rows']}"
            )
            return 0
    except BackupError as exc:
        print(f"backup operation failed: {exc}", file=sys.stderr)
        return 1
    except psycopg.Error:
        print("backup operation failed: database error.", file=sys.stderr)
        return 1
    except OSError:
        print("backup operation failed: file access error.", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
