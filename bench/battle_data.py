"""BT-DATA battle-test matrix: bridge, live workspace grounding, PostgreSQL/RLS."""
from __future__ import annotations

import os
import sys
from typing import Any

import httpx

from bench.battle_client import authenticated_client, chat
from bench.workspace_bridge import build_workspace_dataset

ALPHA = "syn-school-alpha"
BETA = "syn-school-beta"
GROUP = "syn-group-001"

results: list[tuple[str, bool, str]] = []


def check(check_id: str, ok: bool, detail: str) -> None:
    results.append((check_id, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {check_id} {detail}")


def data_01() -> None:
    compact = build_workspace_dataset(profile="compact")
    standard = build_workspace_dataset(profile="standard")
    check(
        "BT-DATA-01a",
        len(compact.students) == 22
        and len(compact.sections) == 4
        and compact.markers["roster_counts"] == {ALPHA: 18, BETA: 4},
        f"compact students={len(compact.students)} sections={len(compact.sections)} "
        f"markers={compact.markers['roster_counts']}",
    )
    check(
        "BT-DATA-01b",
        len(standard.students) == 732
        and len(standard.sections) == 44
        and standard.markers["roster_counts"] == {ALPHA: 516, BETA: 216},
        f"standard students={len(standard.students)} sections={len(standard.sections)} "
        f"markers={standard.markers['roster_counts']}",
    )
    section_ids = {section.section_id for section in standard.sections}
    family_ids = {family.family_id for family in standard.families}
    missing = [
        student.student_id
        for student in standard.students
        if student.section_id not in section_ids or student.family_id not in family_ids
    ]
    bad_emails = [
        guardian.guardian_id
        for guardian in standard.guardians
        if not guardian.contact_email.endswith("@example.invalid")
    ]
    check(
        "BT-DATA-01c",
        not missing and not bad_emails,
        f"missing_refs={len(missing)} non_synthetic_emails={len(bad_emails)}",
    )


def data_02() -> None:
    client = authenticated_client()
    try:
        body = chat(client, "What is the current school roster count?")
        messages = body["thread"]["messages"]
        answer = messages[-1]["content"] if messages else ""
        check(
            "BT-DATA-02a",
            body["status"] == "ok"
            and body.get("refusal") is None
            and "connected roster" in answer.lower()
            and "516" in answer,
            f"status={body['status']} answer={answer[:120]!r}",
        )

        created = client.post(
            "/api/enterprise/v1/investigations",
            json={"topic": "attendance", "grade": "8"},
        )
        payload: dict[str, Any] = created.json() if created.content else {}
        artifact = payload.get("artifact") or {}
        evidence = artifact.get("evidence_ledger") or []
        check(
            "BT-DATA-02b",
            created.status_code == 201 and bool(evidence),
            f"investigation status={created.status_code} evidence={len(evidence)}",
        )
    finally:
        client.close()


def _psql_scalar(dsn: str, sql: str) -> Any:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()
            return row[0] if row else None


def _ensure_app_role(dsn: str) -> None:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DO $$ BEGIN "
                "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'alan_bench_app') "
                "THEN CREATE ROLE alan_bench_app NOLOGIN; END IF; END $$;"
            )
            cur.execute("GRANT USAGE ON SCHEMA public TO alan_bench_app")
            cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO alan_bench_app")
        conn.commit()


def _rls_count(dsn: str, *, group_id: str | None, school_id: str | None) -> int:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE alan_bench_app")
                if group_id is not None and school_id is not None:
                    cur.execute(
                        "SELECT set_config('app.group_id', %s, true), "
                        "set_config('app.school_id', %s, true)",
                        (group_id, school_id),
                    )
                cur.execute(
                    "SELECT count(*) FROM ent_csdm_entity WHERE source_system = 'simulated_erp'"
                )
                return int(cur.fetchone()[0])


def data_03() -> None:
    dsn = os.environ.get("MSOE_DATABASE_URL", "").strip()
    if not dsn:
        check("BT-DATA-03", False, "MSOE_DATABASE_URL missing")
        return
    students = _psql_scalar(
        dsn,
        "SELECT count(*) FROM ent_csdm_entity "
        "WHERE source_system = 'simulated_erp' AND entity_type = 'Student'",
    )
    total = _psql_scalar(
        dsn,
        "SELECT count(*) FROM ent_csdm_entity WHERE source_system = 'simulated_erp'",
    )
    check(
        "BT-DATA-03a",
        students == 732 and total == 41386,
        f"postgres students={students} total={total}",
    )

    from bench.seed_postgres import seed_erp_postgres

    second = seed_erp_postgres(dsn, profile="standard", seed=20261216, base_seed=False)
    check(
        "BT-DATA-03b",
        bool(second.get("skipped")) and second.get("existing_rows") == 41386,
        f"reseed skipped={second.get('skipped')} existing={second.get('existing_rows')}",
    )

    from app.db import apply_migrations

    first = apply_migrations(dsn)
    second_migrations = apply_migrations(dsn)
    check(
        "BT-DATA-03c",
        first == second_migrations and len(first) >= 5,
        f"migrations={len(first)} idempotent={first == second_migrations}",
    )

    _ensure_app_role(dsn)
    alpha_rows = _rls_count(dsn, group_id=GROUP, school_id=ALPHA)
    beta_rows = _rls_count(dsn, group_id=GROUP, school_id=BETA)
    no_context = _rls_count(dsn, group_id=None, school_id=None)
    cross_group = _rls_count(dsn, group_id="syn-group-other", school_id=ALPHA)
    check(
        "BT-DATA-03d",
        alpha_rows > 0
        and beta_rows > 0
        and alpha_rows + beta_rows == total
        and no_context == 0
        and cross_group == 0,
        f"rls alpha={alpha_rows} beta={beta_rows} sum={alpha_rows + beta_rows} "
        f"no_context={no_context} cross_group={cross_group}",
    )


def main() -> int:
    for fn in (data_01, data_02, data_03):
        try:
            fn()
        except Exception as exc:  # battle harness: record, continue
            check(f"{fn.__name__.upper()}-EXCEPTION", False, f"{type(exc).__name__}: {exc}")
    failures = [row for row in results if not row[1]]
    print(f"\nSUMMARY checks={len(results)} pass={len(results) - len(failures)} fail={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
