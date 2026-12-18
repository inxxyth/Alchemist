"""Seed the full simulated ERP roster/data into the bench PostgreSQL CSDM tables."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from typing import Any, Iterable

import psycopg
from psycopg.types.json import Jsonb

from app.db import apply_migrations, tenant_cursor
from app.seed import seed_database
from simulated_erp.generator import DEFAULT_SEED, SimulationConfig, generate_erp_dataset

SOURCE_SYSTEM = "simulated_erp"

ENTITY_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("Student", "students", "student_id", "D3"),
    ("Staff", "staff", "staff_id", "D3"),
    ("Guardian", "guardians", "guardian_id", "D3"),
    ("Family", "families", "family_id", "D2"),
    ("Section", "sections", "section_id", "D1"),
    ("Enrollment", "enrollments", "enrollment_id", "D2"),
    ("AttendanceSession", "attendance_sessions", "session_id", "D2"),
    ("AttendanceEvent", "attendance_events", "event_id", "D2"),
    ("Assessment", "assessments", "assessment_id", "D2"),
    ("Grade", "grades", "grade_id", "D3"),
    ("ClinicVisit", "clinic_visits", "visit_id", "D4"),
    ("Consent", "consents", "consent_id", "D2"),
    ("FeeInvoice", "fee_invoices", "invoice_id", "D2"),
    ("Document", "documents", "document_id", "D2"),
)


def _hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _entity_rows(erp: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entity_type, collection, id_field, data_class in ENTITY_SPECS:
        for item in erp[collection]:
            entity_id = f"sim-erp-{entity_type.lower()}-{item[id_field]}"
            updated_at = item.get("updated_at") or erp["as_of"]
            rows.append(
                {
                    "entity_id": entity_id,
                    "group_id": item.get("group_id", erp["group_id"]),
                    "school_id": item["school_id"],
                    "entity_type": entity_type,
                    "source_system": SOURCE_SYSTEM,
                    "source_id": str(item[id_field]),
                    "data_class": data_class,
                    "payload": item,
                    "effective_from": updated_at,
                    "source_updated_at": updated_at,
                    "ingested_at": erp["as_of"],
                    "content_hash": _hash(item),
                }
            )
    return rows


def seed_erp_postgres(
    dsn: str,
    *,
    profile: str = "standard",
    seed: int = DEFAULT_SEED,
    reset: bool = False,
    base_seed: bool = True,
) -> dict[str, Any]:
    if not dsn or not dsn.strip():
        raise ValueError("MSOE_DATABASE_URL is required for bench seeding.")
    apply_migrations(dsn)
    if base_seed:
        seed_database(dsn)
    erp = generate_erp_dataset(SimulationConfig(profile=profile, seed=seed))
    rows = _entity_rows(erp)
    group_id = erp["group_id"]
    schools = {row["school_id"]: row for row in erp["schools"]}
    sql = (
        "INSERT INTO ent_csdm_entity "
        "(entity_id, group_id, school_id, entity_type, source_system, source_id, "
        "data_class, payload, effective_from, source_updated_at, ingested_at, content_hash) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT DO NOTHING"
    )
    counts: Counter[str] = Counter()
    planned_counts: Counter[str] = Counter(row["entity_type"] for row in rows)
    with psycopg.connect(dsn, connect_timeout=10) as conn:
        if not reset:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM ent_csdm_entity WHERE source_system = %s",
                    (SOURCE_SYSTEM,),
                )
                existing = int(cur.fetchone()[0])
            if existing >= len(rows):
                return {
                    "profile": profile,
                    "seed": seed,
                    "group_id": group_id,
                    "dataset_hash": erp.get("dataset_hash"),
                    "inserted_counts": dict(sorted(planned_counts.items())),
                    "total_rows": sum(planned_counts.values()),
                    "reset": False,
                    "skipped": True,
                    "existing_rows": existing,
                }
        for school_id in sorted(schools):
            with tenant_cursor(conn, group_id, school_id) as cur:
                if reset:
                    cur.execute(
                        "DELETE FROM ent_csdm_entity WHERE group_id = %s AND school_id = %s "
                        "AND source_system = %s",
                        (group_id, school_id, SOURCE_SYSTEM),
                    )
                    cur.execute(
                        "DELETE FROM ent_csdm_bronze_batch WHERE group_id = %s AND school_id = %s "
                        "AND source_system = %s",
                        (group_id, school_id, SOURCE_SYSTEM),
                    )
                    cur.execute(
                        "DELETE FROM ent_data_health WHERE group_id = %s AND school_id = %s "
                        "AND health_id = %s",
                        (group_id, school_id, f"syn-bench-health-{school_id}"),
                    )
                school_rows = [row for row in rows if row["school_id"] == school_id]
                params = [
                    (
                        row["entity_id"],
                        row["group_id"],
                        row["school_id"],
                        row["entity_type"],
                        row["source_system"],
                        row["source_id"],
                        row["data_class"],
                        Jsonb(row["payload"]),
                        row["effective_from"],
                        row["source_updated_at"],
                        row["ingested_at"],
                        row["content_hash"],
                    )
                    for row in school_rows
                ]
                if params:
                    cur.executemany(sql, params)
                for row in school_rows:
                    counts[row["entity_type"]] += 1
                total = len(school_rows)
                batch_id = f"syn-bench-erp-{school_id}"
                cur.execute(
                    "INSERT INTO ent_csdm_bronze_batch "
                    "(batch_id, group_id, school_id, source_system, entity_type, received_at, "
                    "watermark, row_count, skipped_count, content_hash, status, metadata) "
                    "VALUES (%s, %s, %s, %s, 'All', %s, %s, %s, 0, %s, 'RECEIVED', %s) "
                    "ON CONFLICT DO NOTHING",
                    (
                        batch_id,
                        group_id,
                        school_id,
                        SOURCE_SYSTEM,
                        erp["as_of"],
                        str(erp.get("dataset_hash", ""))[:32],
                        total,
                        _hash(school_rows),
                        Jsonb({"profile": profile, "seed": seed, "synthetic": True}),
                    ),
                )
                cur.execute(
                    "INSERT INTO ent_csdm_watermark "
                    "(group_id, school_id, source_system, entity_type, watermark, last_digest, "
                    "revision, last_success_at, updated_at) "
                    "VALUES (%s, %s, %s, 'All', %s, %s, '1', %s, %s) "
                    "ON CONFLICT DO NOTHING",
                    (
                        group_id,
                        school_id,
                        SOURCE_SYSTEM,
                        str(erp.get("dataset_hash", ""))[:32],
                        _hash(school_rows),
                        erp["as_of"],
                        erp["as_of"],
                    ),
                )
                cur.execute(
                    "INSERT INTO ent_data_health "
                    "(health_id, group_id, school_id, dataset, score, grade, reasons, remediation, "
                    "freshness_minutes, checked_at) "
                    "VALUES (%s, %s, %s, 'simulated_erp_roster', 1.0, 'A', '[]'::jsonb, "
                    "'[]'::jsonb, 0, %s) ON CONFLICT DO NOTHING",
                    (f"syn-bench-health-{school_id}", group_id, school_id, erp["as_of"]),
                )
        conn.commit()
    return {
        "profile": profile,
        "seed": seed,
        "group_id": group_id,
        "dataset_hash": erp.get("dataset_hash"),
        "inserted_counts": dict(sorted(counts.items())),
        "total_rows": sum(counts.values()),
        "reset": reset,
    }


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed ERP synthetic data into bench PostgreSQL")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--profile", choices=("compact", "standard"), default="standard")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--no-base-seed", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    dsn = args.database_url or os.environ.get("MSOE_DATABASE_URL")
    if not dsn:
        raise SystemExit("MSOE_DATABASE_URL or --database-url is required.")
    result = seed_erp_postgres(
        dsn,
        profile=args.profile,
        seed=args.seed,
        reset=args.reset,
        base_seed=not args.no_base_seed,
    )
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
