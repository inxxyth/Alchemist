"""BT-ERP battle-test matrix against the live simulated ERP (synthetic data only).

Run with the bench up:  python3 -m bench.battle_erp
Prints one PASS/FAIL line per check and exits non-zero on any FAIL.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

import httpx

BASE = os.environ.get("MSOE_SIM_ERP_URL", "http://127.0.0.1:8100").rstrip("/")
GROUP = os.environ.get("MSOE_SIM_ERP_KEY_GROUP", "sim-erp-group-read")
ALPHA = os.environ.get("MSOE_SIM_ERP_KEY_ALPHA", "sim-erp-alpha-read")
BETA = os.environ.get("MSOE_SIM_ERP_KEY_BETA", "sim-erp-beta-read")

ALPHA_SCHOOL = "syn-school-alpha"
BETA_SCHOOL = "syn-school-beta"

results: list[tuple[str, bool, str]] = []


def check(check_id: str, ok: bool, detail: str) -> None:
    results.append((check_id, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} {check_id} {detail}")


def client(key: str | None) -> httpx.Client:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return httpx.Client(base_url=BASE, headers=headers, timeout=20.0)


def get(key: str | None, path: str, **params: Any) -> httpx.Response:
    with client(key) as http:
        return http.get(path, params={k: v for k, v in params.items() if v is not None})


def page_all(key: str, collection: str, limit: int = 50) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = None
    seen: set[str] = set()
    while True:
        response = get(key, f"/api/v1/{collection}", limit=limit, cursor=cursor)
        response.raise_for_status()
        body = response.json()
        items.extend(body["items"])
        cursor = body.get("next_cursor")
        if not cursor:
            return items
        if cursor in seen:
            raise AssertionError(f"cursor loop in {collection}")
        seen.add(cursor)


def erp_01() -> None:
    meta = get(GROUP, "/api/v1/meta")
    body = meta.json() if meta.status_code == 200 else {}
    counts = body.get("roster_counts", {})
    check(
        "BT-ERP-01a",
        meta.status_code == 200 and counts == {ALPHA_SCHOOL: 516, BETA_SCHOOL: 216},
        f"meta={meta.status_code} roster_counts={counts}",
    )
    health = httpx.get(f"{BASE}/health", timeout=10.0)
    check(
        "BT-ERP-01b",
        health.status_code == 200 and health.json().get("status") == "ok",
        f"health={health.status_code} status={health.json().get('status')}",
    )
    root = httpx.get(f"{BASE}/", timeout=10.0)
    check("BT-ERP-01c", root.status_code == 404, f"GET / -> {root.status_code} (API-only)")


def erp_02() -> None:
    students = page_all(GROUP, "students", limit=50)
    ids = [row["student_id"] for row in students]
    check(
        "BT-ERP-02a",
        len(ids) == 732 and len(set(ids)) == 732,
        f"paginated students={len(ids)} unique={len(set(ids))}",
    )
    small = get(GROUP, "/api/v1/students", limit=5).json()
    check(
        "BT-ERP-02b",
        small["count"] == 5 and small["total"] == 732 and bool(small.get("next_cursor")),
        f"limit=5 count={small['count']} total={small['total']} next={bool(small.get('next_cursor'))}",
    )
    bad_cursor = get(GROUP, "/api/v1/students", cursor="not-a-cursor")
    code = bad_cursor.json().get("error", {}).get("code") if bad_cursor.headers.get("content-type", "").startswith("application/json") else None
    check(
        "BT-ERP-02c",
        bad_cursor.status_code == 400 and code == "INVALID_CURSOR",
        f"invalid cursor -> {bad_cursor.status_code} code={code}",
    )
    bad_limit = get(GROUP, "/api/v1/students", limit=0)
    code = bad_limit.json().get("error", {}).get("code") if bad_limit.status_code == 400 else None
    check(
        "BT-ERP-02d",
        bad_limit.status_code == 400 and code == "INVALID_LIMIT",
        f"limit=0 -> {bad_limit.status_code} code={code}",
    )
    huge_limit = get(GROUP, "/api/v1/students", limit=10_000)
    check(
        "BT-ERP-02e",
        huge_limit.status_code == 400,
        f"limit=10000 -> {huge_limit.status_code}",
    )


def erp_03() -> None:
    no_key = get(None, "/api/v1/students")
    check(
        "BT-ERP-03a",
        no_key.status_code == 401 and no_key.json()["error"]["code"] == "AUTH_REQUIRED",
        f"no key -> {no_key.status_code} {no_key.json().get('error', {}).get('code')}",
    )
    bad_key = get("wrong-key", "/api/v1/students")
    check(
        "BT-ERP-03b",
        bad_key.status_code == 401 and bad_key.json()["error"]["code"] == "AUTH_INVALID",
        f"bad key -> {bad_key.status_code} {bad_key.json().get('error', {}).get('code')}",
    )
    alpha_students = page_all(ALPHA, "students", limit=200)
    alpha_schools = {row["school_id"] for row in alpha_students}
    check(
        "BT-ERP-03c",
        len(alpha_students) == 516 and alpha_schools == {ALPHA_SCHOOL},
        f"alpha key students={len(alpha_students)} schools={sorted(alpha_schools)}",
    )
    beta_students = page_all(BETA, "students", limit=200)
    beta_schools = {row["school_id"] for row in beta_students}
    check(
        "BT-ERP-03d",
        len(beta_students) == 216 and beta_schools == {BETA_SCHOOL},
        f"beta key students={len(beta_students)} schools={sorted(beta_schools)}",
    )
    forbidden = get(ALPHA, "/api/v1/students", school_id=BETA_SCHOOL)
    check(
        "BT-ERP-03e",
        forbidden.status_code == 403 and forbidden.json()["error"]["code"] == "TENANT_FORBIDDEN",
        f"alpha->beta school_id -> {forbidden.status_code} {forbidden.json().get('error', {}).get('code')}",
    )
    beta_student_id = beta_students[0]["student_id"]
    cross_detail = get(ALPHA, f"/api/v1/students/{beta_student_id}")
    check(
        "BT-ERP-03f",
        cross_detail.status_code == 404,
        f"alpha detail of beta student -> {cross_detail.status_code}",
    )
    alpha_audit = get(ALPHA, "/__sim/requests")
    group_audit = get(GROUP, "/__sim/requests", limit=5)
    check(
        "BT-ERP-03g",
        alpha_audit.status_code == 403 and group_audit.status_code == 200,
        f"audit alpha={alpha_audit.status_code} group={group_audit.status_code}",
    )


def erp_04() -> None:
    statuses = []
    with client(GROUP) as http:
        for method, path in (
            ("POST", "/api/v1/students"),
            ("PUT", "/api/v1/students"),
            ("PATCH", "/api/v1/attendance"),
            ("DELETE", "/api/v1/consents"),
        ):
            response = http.request(method, path, json={"synthetic": True})
            body = response.json() if response.content else {}
            statuses.append((method, response.status_code, body.get("error", {}).get("code")))
    ok = all(status == 405 and code == "READ_ONLY_SIMULATION" for _m, status, code in statuses)
    check("BT-ERP-04a", ok, f"write attempts -> {statuses}")

    audit = get(GROUP, "/__sim/requests", limit=200).json()
    rows = audit.get("items", [])
    write_rows = [row for row in rows if row["method"] in ("POST", "PUT", "PATCH", "DELETE")]
    leaked = [row for row in rows if GROUP in json.dumps(row) or ALPHA in json.dumps(row)]
    check(
        "BT-ERP-04b",
        len(write_rows) >= 4 and all(row["status"] == 405 for row in write_rows) and not leaked,
        f"audited writes={len(write_rows)} leaked_tokens={len(leaked)}",
    )


def erp_05() -> None:
    modules = (
        "schools",
        "terms",
        "calendar",
        "staff",
        "sections",
        "classes",
        "students",
        "guardians",
        "families",
        "enrollments",
        "timetable",
        "attendance",
        "attendance/sessions",
        "assessments",
        "grades",
        "clinic/visits",
        "consents",
        "finance/invoices",
        "documents",
        "staff-absences",
    )
    empty = []
    for module in modules:
        response = get(GROUP, f"/api/v1/{module}", limit=1)
        if response.status_code != 200 or response.json().get("total", 0) < 1:
            empty.append((module, response.status_code))
    check("BT-ERP-05a", not empty, f"modules with data={len(modules) - len(empty)}/{len(modules)} empty={empty}")

    bad_emails: list[str] = []
    bad_phones: list[str] = []
    for module in ("staff", "guardians", "students", "families"):
        for row in page_all(GROUP, module, limit=200):
            for field, value in row.items():
                if not isinstance(value, str):
                    continue
                if "email" in field and "@" in value and not value.endswith("@example.invalid"):
                    bad_emails.append(f"{module}.{field}={value}")
                if "phone" in field and value.startswith("+") and not value.startswith("+9715"):
                    bad_phones.append(f"{module}.{field}={value}")
    check(
        "BT-ERP-05b",
        not bad_emails and not bad_phones,
        f"non-synthetic emails={len(bad_emails)} phones={len(bad_phones)}",
    )

    attendance = page_all(GROUP, "attendance", limit=200)
    codes = {row["code"] for row in attendance}
    check(
        "BT-ERP-05c",
        {"P", "A", "L", "E"}.issubset(codes),
        f"attendance statuses={sorted(codes)}",
    )
    unmarked = get(GROUP, "/api/v1/attendance/sessions", marked="false", limit=1).json()
    check("BT-ERP-05d", unmarked["total"] >= 1, f"unmarked sessions={unmarked['total']}")

    published = get(GROUP, "/api/v1/assessments", limit=200).json()
    with_drafts = get(GROUP, "/api/v1/assessments", limit=200, include_unpublished="true").json()
    draft_rows = [row for row in with_drafts["items"] if not row.get("published", True)]
    check(
        "BT-ERP-05e",
        with_drafts["total"] == published["total"] + 1 and len(draft_rows) == 1,
        f"assessments published={published['total']} with_drafts={with_drafts['total']} drafts={len(draft_rows)}",
    )

    consents = page_all(GROUP, "consents", limit=200)
    expired = [row for row in consents if row.get("expires_at") and row["expires_at"] < "2026-12-16"]
    withdrawn = [row for row in consents if row.get("withdrawn")]
    guardians = get(GROUP, "/api/v1/guardians", limit=1).json()["total"]
    whatsapp = get(GROUP, "/api/v1/consents", channel="whatsapp_business", limit=1).json()["total"]
    check(
        "BT-ERP-05f",
        bool(expired) and bool(withdrawn) and whatsapp < guardians,
        f"consents expired={len(expired)} withdrawn={len(withdrawn)} whatsapp={whatsapp}/{guardians}",
    )

    invoices = page_all(GROUP, "finance/invoices", limit=200)
    invoice_status = {row["status"] for row in invoices}
    check(
        "BT-ERP-05g",
        {"paid", "partial", "pending", "overdue"}.issubset(invoice_status),
        f"invoice statuses={sorted(invoice_status)}",
    )

    visits = page_all(GROUP, "clinic/visits", limit=200)
    by_section: dict[str, int] = {}
    for row in visits:
        if row.get("category") == "flu_like":
            by_section[row["section_id"]] = by_section.get(row["section_id"], 0) + 1
    check(
        "BT-ERP-05h",
        bool(by_section) and max(by_section.values()) >= 3,
        f"clinic flu cluster sections={len(by_section)} max={max(by_section.values()) if by_section else 0}",
    )

    docs = get(GROUP, "/api/v1/documents", status="pending_review", limit=1).json()
    absences = get(GROUP, "/api/v1/staff-absences", status="open", limit=1).json()
    check(
        "BT-ERP-05i",
        docs["total"] >= 1 and absences["total"] >= 1,
        f"pending documents={docs['total']} open staff absences={absences['total']}",
    )


def erp_06() -> None:
    first = get(GROUP, "/api/v1/changes", since=0, limit=5).json()
    cursors = [int(row["cursor"]) for row in first["items"]]
    check(
        "BT-ERP-06a",
        cursors == sorted(cursors) and first["latest_cursor"] >= max(cursors),
        f"first page cursors={cursors} latest={first['latest_cursor']}",
    )
    latest = get(GROUP, "/api/v1/changes", since=first["latest_cursor"]).json()
    check("BT-ERP-06b", latest["count"] == 0, f"since=latest count={latest['count']}")

    walked = []
    since = 0
    seen = set()
    while True:
        page = get(GROUP, "/api/v1/changes", since=since, limit=5).json()
        walked.extend(page["items"])
        cursor = page.get("next_cursor")
        if not cursor:
            break
        if cursor in seen:
            raise AssertionError("changes cursor loop")
        seen.add(cursor)
        since = int(cursor)
    check(
        "BT-ERP-06c",
        [int(row["cursor"]) for row in walked] == sorted(int(row["cursor"]) for row in walked) and len(walked) == first["latest_cursor"],
        f"walked changes={len(walked)} latest={first['latest_cursor']}",
    )

    alpha_changes = get(ALPHA, "/api/v1/changes", since=0, limit=200).json()
    beta_changes = get(BETA, "/api/v1/changes", since=0, limit=200).json()
    alpha_scoped = {row.get("school_id") for row in alpha_changes["items"]} - {None}
    beta_scoped = {row.get("school_id") for row in beta_changes["items"]} - {None}
    check(
        "BT-ERP-06d",
        alpha_scoped <= {ALPHA_SCHOOL} and beta_scoped <= {BETA_SCHOOL},
        f"alpha schools={sorted(alpha_scoped)} beta schools={sorted(beta_scoped)}",
    )


def erp_07() -> None:
    from connectors.certified.providers import ConnectorError, build_provider_adapter
    from simulated_erp.client import SimulatedERPClient

    with SimulatedERPClient(base_url=BASE, api_key=GROUP) as sim:
        meta = sim.meta()
        sim_students = list(sim.iter_collection("students", limit=100))
    check(
        "BT-ERP-07a",
        meta["roster_counts"] == {ALPHA_SCHOOL: 516, BETA_SCHOOL: 216} and len(sim_students) == 732,
        f"SimulatedERPClient meta={meta['roster_counts']} students={len(sim_students)}",
    )

    env = {
        "MSOE_CONNECTOR_ISAMS_BASE_URL": BASE,
        "MSOE_CONNECTOR_ISAMS_TOKEN": GROUP,
    }
    adapter = build_provider_adapter("isams", env=env, max_retries=0)
    students = adapter.read(entity="students", limit=100)
    timetable = adapter.read(entity="timetable", limit=100)
    check(
        "BT-ERP-07b",
        len(students) == 100 and len(timetable) == 100,
        f"CertifiedProviderAdapter students={len(students)} timetable={len(timetable)}",
    )

    attendance_ok = True
    attendance_detail = ""
    started = time.monotonic()
    try:
        rows = adapter.read(entity="attendance", limit=100)
        attendance_detail = f"attendance={len(rows)} in {time.monotonic() - started:.2f}s"
        attendance_ok = len(rows) == 100
    except ConnectorError as exc:
        attendance_detail = f"attendance read failed: {type(exc).__name__}: {exc}"
        attendance_ok = False
    check("BT-ERP-07c", attendance_ok, attendance_detail)

    bad = build_provider_adapter("isams", env={**env, "MSOE_CONNECTOR_ISAMS_TOKEN": "wrong-token"}, max_retries=0)
    failed_closed = False
    detail = ""
    try:
        bad.read(entity="students", limit=5)
        detail = "wrong token returned data"
    except ConnectorError as exc:
        failed_closed = True
        detail = f"wrong token -> {type(exc).__name__}"
    check("BT-ERP-07d", failed_closed, detail)


def main() -> int:
    for fn in (erp_01, erp_02, erp_03, erp_04, erp_05, erp_06, erp_07):
        try:
            fn()
        except Exception as exc:  # battle harness: record, do not abort the matrix
            check(f"{fn.__name__.upper().replace('_', '-')}-EXCEPTION", False, f"{type(exc).__name__}: {exc}")
    failures = [row for row in results if not row[1]]
    print(f"\nSUMMARY checks={len(results)} pass={len(results) - len(failures)} fail={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
