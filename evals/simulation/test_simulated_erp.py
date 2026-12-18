"""Tests for the simulated synthetic school ERP/SIS environment."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from simulated_erp.client import SimulatedERPClient
from simulated_erp.generator import (
    SimulationConfig,
    canonical_dataset_hash,
    generate_erp_dataset,
    summary,
)
from simulated_erp.server import create_app, dev_api_keys

ALPHA_KEY = "sim-erp-alpha-read"
BETA_KEY = "sim-erp-beta-read"
GROUP_KEY = "sim-erp-group-read"


def _client() -> tuple[TestClient, dict]:
    dataset = generate_erp_dataset(SimulationConfig(profile="compact"))
    keys = dev_api_keys(dataset["group_id"], [s["school_id"] for s in dataset["schools"]])
    app = create_app(dataset, api_keys=keys)
    return TestClient(app), dataset


def _headers(token: str = GROUP_KEY) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auth_headers(token: str = GROUP_KEY) -> dict[str, str]:
    return {"X-API-Key": token}


def test_compact_and_standard_datasets_are_deterministic_and_realistic() -> None:
    config = SimulationConfig(profile="compact")
    first = generate_erp_dataset(config)
    second = generate_erp_dataset(config)
    assert first["dataset_hash"] == second["dataset_hash"]
    assert canonical_dataset_hash(first) == first["dataset_hash"]
    other_seed = generate_erp_dataset(SimulationConfig(profile="compact", seed=1))
    assert other_seed["dataset_hash"] != first["dataset_hash"]
    assert summary(first)["synthetic"] is True
    assert first["schema_version"] == "simulated-erp.v1"
    assert first["group_id"] == "syn-group-001"
    assert first["schools"][0]["school_id"] == "syn-school-alpha"
    assert first["schools"][1]["school_id"] == "syn-school-beta"
    assert first["counts"]["students"] == 22
    assert first["counts"]["active_students"] == 22
    assert first["counts"]["attendance_sessions"] > 0

    standard = generate_erp_dataset(SimulationConfig(profile="standard"))
    standard_counts = standard["counts"]
    assert 700 <= standard_counts["students"] <= 800
    assert standard_counts["sections"] >= 40
    assert standard_counts["attendance_events"] > 20_000
    assert standard_counts["assessments"] >= 150
    assert standard_counts["grades"] > 5_000
    assert standard_counts["families"] < standard_counts["students"]
    assert standard_counts["guardians"] > standard_counts["families"]
    assert standard["dataset_hash"] != first["dataset_hash"]

    dataset = first
    # IDs are unique per collection.
    id_fields = {
        "schools": "school_id",
        "staff": "staff_id",
        "sections": "section_id",
        "students": "student_id",
        "guardians": "guardian_id",
        "families": "family_id",
        "enrollments": "enrollment_id",
        "timetable": "timetable_slot_id",
        "attendance_sessions": "session_id",
        "attendance_events": "event_id",
        "assessments": "assessment_id",
        "grades": "grade_id",
        "clinic_visits": "visit_id",
        "consents": "consent_id",
        "fee_invoices": "invoice_id",
        "documents": "document_id",
        "staff_absences": "absence_id",
    }
    for table, id_field in id_fields.items():
        ids = [row[id_field] for row in dataset[table]]
        assert len(ids) == len(set(ids)), table
        assert all(str(value).startswith("syn-") for value in ids), table

    # Contact details are always synthetic and safe.
    emails = [
        row[field]
        for table, field in (
            ("students", "email"),
            ("guardians", "contact_email"),
            ("staff", "email"),
        )
        for row in dataset[table]
    ]
    assert emails
    assert all(email.endswith("@example.invalid") for email in emails)
    phones = [row["contact_phone"] for row in dataset["guardians"]]
    assert all(phone.startswith("+9715") and len(phone) == 13 for phone in phones)
    for student in dataset["students"]:
        assert student["display_name"] and not student["display_name"].startswith("Synthetic")
        assert student["date_of_birth"][:4].isdigit()
        assert student["active"] is True
    assert any("support_plan" in student["flags"] for student in dataset["students"])

    # Referential integrity.
    school_ids = {row["school_id"] for row in dataset["schools"]}
    section_ids = {row["section_id"] for row in dataset["sections"]}
    student_ids = {row["student_id"] for row in dataset["students"]}
    family_ids = {row["family_id"] for row in dataset["families"]}
    guardian_ids = {row["guardian_id"] for row in dataset["guardians"]}
    assessment_ids = {row["assessment_id"] for row in dataset["assessments"]}
    for student in dataset["students"]:
        assert student["section_id"] in section_ids
        assert student["family_id"] in family_ids
        assert student["school_id"] in school_ids
    for row in dataset["sections"]:
        assert row["homeroom_staff_id"]
    for row in dataset["families"]:
        assert row["student_ids"] and row["guardian_ids"]
        assert all(sid in student_ids for sid in row["student_ids"])
        assert all(gid in guardian_ids for gid in row["guardian_ids"])
    assert sum(1 for row in dataset["families"] if len(row["student_ids"]) > 1) >= 1
    assert sum(1 for row in dataset["families"] if len(row["guardian_ids"]) > 1) >= 1
    for event in dataset["attendance_events"]:
        assert event["student_id"] in student_ids
        assert event["section_id"] in section_ids
        assert event["code"] in ("P", "A", "L", "E", "H")
        if event["code"] == "L":
            assert event["minutes_late"] and event["minutes_late"] > 0
    for grade in dataset["grades"]:
        assert grade["student_id"] in student_ids
        assert grade["assessment_id"] in assessment_ids
        if grade["status"] == "missing":
            assert grade["score"] is None and grade["letter"] == "NA"
        else:
            assert 0 <= grade["score"] <= grade["max_score"]
    assert any(not item["published"] for item in dataset["assessments"])

    # School-day calendar excludes holidays; attendance sessions never run on holidays.
    holidays = {row["date"] for row in dataset["calendar"] if row["day_type"] == "holiday"}
    assert holidays
    assert {row["session_date"] for row in dataset["attendance_sessions"]}.isdisjoint(holidays)
    assert any(not row["marked"] for row in dataset["attendance_sessions"])
    marked_ids = {row["session_id"] for row in dataset["attendance_sessions"] if row["marked"]}
    assert all(event["session_id"] in marked_ids for event in dataset["attendance_events"])
    unmarked_ids = {row["session_id"] for row in dataset["attendance_sessions"] if not row["marked"]}
    assert not any(event["session_id"] in unmarked_ids for event in dataset["attendance_events"])

    # Rich edge cases for battle tests.
    absences: dict[str, int] = {}
    lateness: dict[str, int] = {}
    excused: dict[str, int] = {}
    for event in dataset["attendance_events"]:
        if event["code"] == "A":
            absences[event["student_id"]] = absences.get(event["student_id"], 0) + 1
        elif event["code"] == "L":
            lateness[event["student_id"]] = lateness.get(event["student_id"], 0) + 1
        elif event["code"] == "E":
            excused[event["student_id"]] = excused.get(event["student_id"], 0) + 1
    assert max(absences.values()) >= 10
    assert sum(1 for count in absences.values() if count >= 6) >= 1
    assert sum(1 for count in absences.values() if count >= 3) >= 1
    assert max(lateness.values()) >= 3
    assert max(excused.values()) >= 1
    assert any(visit["category"] == "flu_like" for visit in dataset["clinic_visits"])
    assert any(row["withdrawn"] for row in dataset["consents"])
    assert any(row["status"] == "overdue" for row in dataset["fee_invoices"])
    assert any(row["status"] == "partial" for row in dataset["fee_invoices"])
    assert any(row["status"] == "pending" for row in dataset["fee_invoices"])
    assert any(row["status"] == "paid" for row in dataset["fee_invoices"])
    assert any(not row["granted"] for row in dataset["consents"])
    assert any(row["status"] == "pending_review" for row in dataset["documents"])
    assert any(row["status"] == "open" for row in dataset["staff_absences"])
    assert dataset["holidays"] and dataset["terms"]
    assert dataset["changes"] and [row["cursor"] for row in dataset["changes"]] == list(
        range(1, len(dataset["changes"]) + 1)
    )


def test_auth_tenant_scope_meta_and_roster_counts() -> None:
    client, dataset = _client()
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["synthetic"] is True
    assert client.get("/api/v1/meta").status_code == 401
    invalid = client.get("/api/v1/meta", headers=_headers("wrong-token"))
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "AUTH_INVALID"

    group_meta = client.get("/api/v1/meta", headers=_headers(GROUP_KEY)).json()
    assert group_meta["group_id"] == dataset["group_id"]
    assert group_meta["counts"]["students"] == 22
    assert group_meta["roster_counts"] == {
        "syn-school-alpha": 18,
        "syn-school-beta": 4,
    }
    assert len(group_meta["schools"]) == 2
    assert group_meta["capabilities"]["write"] is False

    alpha_meta = client.get("/api/v1/meta", headers=_auth_headers(ALPHA_KEY)).json()
    assert [school["school_id"] for school in alpha_meta["schools"]] == ["syn-school-alpha"]
    assert alpha_meta["roster_counts"] == {"syn-school-alpha": 18}
    alpha_students = client.get("/api/v1/students", headers=_headers(ALPHA_KEY)).json()
    assert alpha_students["total"] == 18
    assert all(row["school_id"] == "syn-school-alpha" for row in alpha_students["items"])

    beta_students = client.get("/api/v1/students", headers=_headers(BETA_KEY)).json()
    assert beta_students["total"] == 4
    assert all(row["school_id"] == "syn-school-beta" for row in beta_students["items"])

    forbidden = client.get(
        "/api/v1/students?school_id=syn-school-beta", headers=_headers(ALPHA_KEY)
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "TENANT_FORBIDDEN"

    alpha_student_id = alpha_students["items"][0]["student_id"]
    beta_student_id = beta_students["items"][0]["student_id"]
    assert client.get(f"/api/v1/students/{alpha_student_id}", headers=_headers(BETA_KEY)).status_code == 404
    assert client.get(f"/api/v1/students/{beta_student_id}", headers=_headers(BETA_KEY)).status_code == 200
    assert client.get(f"/api/v1/students/{alpha_student_id}", headers=_headers(ALPHA_KEY)).status_code == 200
    assert client.get("/api/v1/students/missing", headers=_headers(GROUP_KEY)).status_code == 404


def test_pagination_cursor_filters_search_and_assessment_visibility() -> None:
    client, dataset = _client()
    headers = _headers(GROUP_KEY)
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, object] = {"limit": 5}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/api/v1/students", headers=headers, params=params).json()
        pages += 1
        seen.extend(item["student_id"] for item in page["items"])
        assert page["count"] <= 5
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 22 and len(set(seen)) == 22
    assert pages >= 5
    assert client.get("/api/v1/students?cursor=not-a-cursor", headers=headers).status_code == 400
    assert client.get("/api/v1/students?limit=0", headers=headers).status_code == 400
    assert client.get("/api/v1/students?limit=201", headers=headers).status_code == 400
    assert client.get("/api/v1/students?updated_since=not-a-date", headers=headers).status_code == 400
    assert client.get("/api/v1/students?active=maybe", headers=headers).status_code == 400

    by_section = client.get(
        "/api/v1/students", headers=headers, params={"section_id": "syn-sec-alpha-7a"}
    ).json()
    assert by_section["total"] == 6
    assert all(row["section_id"] == "syn-sec-alpha-7a" for row in by_section["items"])
    by_grade = client.get("/api/v1/students", headers=headers, params={"grade": "8"}).json()
    assert by_grade["total"] == 6
    active = client.get("/api/v1/students", headers=headers, params={"active": "true"}).json()
    assert active["total"] == 22
    inactive = client.get("/api/v1/students", headers=headers, params={"active": "false"}).json()
    assert inactive["total"] == 0
    search = client.get(
        "/api/v1/students", headers=headers, params={"search": "syn-stu-alpha-7a-0001"}
    ).json()
    assert search["total"] == 1
    none_since = client.get(
        "/api/v1/students", headers=headers, params={"updated_since": "2027-01-01"}
    ).json()
    assert none_since["total"] == 0
    all_since = client.get(
        "/api/v1/students", headers=headers, params={"updated_since": "2026-01-01"}
    ).json()
    assert all_since["total"] == 22

    alpha_days = sorted(
        row["date"]
        for row in dataset["calendar"]
        if row["school_id"] == "syn-school-alpha" and row["day_type"] == "school_day"
    )
    window_start, window_end = alpha_days[10], alpha_days[14]
    attendance_window = client.get(
        "/api/v1/attendance",
        headers=headers,
        params={"from": window_start, "to": window_end, "limit": 200},
    ).json()
    assert attendance_window["total"] > 0
    assert all(window_start <= row["session_date"] <= window_end for row in attendance_window["items"])
    day = client.get("/api/v1/attendance", headers=headers, params={"date": alpha_days[11]}).json()
    assert day["total"] > 0
    assert all(row["session_date"] == alpha_days[11] for row in day["items"])

    assessments_default = client.get(
        "/api/v1/assessments", headers=headers, params={"limit": 200}
    ).json()
    assessments_all = client.get(
        "/api/v1/assessments",
        headers=headers,
        params={"limit": 200, "include_unpublished": "true"},
    ).json()
    assert assessments_default["total"] == 31
    assert assessments_all["total"] == 32
    assert any(item["published"] is False for item in assessments_all["items"])
    assert all(item["published"] is True for item in assessments_default["items"])
    draft_id = next(
        item["assessment_id"] for item in assessments_all["items"] if not item["published"]
    )
    grades_default = client.get(
        "/api/v1/grades", headers=headers, params={"assessment_id": draft_id}
    ).json()
    assert grades_default["total"] == 0
    grades_with_drafts = client.get(
        "/api/v1/grades",
        headers=headers,
        params={"assessment_id": draft_id, "include_unpublished": "true"},
    ).json()
    assert grades_with_drafts["total"] == 6


def test_all_erp_modules_and_realistic_fields_are_served() -> None:
    client, _dataset = _client()
    headers = _headers(GROUP_KEY)
    endpoints = (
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
        "attendance/events",
        "attendance/sessions",
        "assessments",
        "grades",
        "clinic/visits",
        "consents",
        "finance/invoices",
        "documents",
        "staff-absences",
    )
    for endpoint in endpoints:
        response = client.get(f"/api/v1/{endpoint}", headers=headers)
        assert response.status_code == 200, endpoint
        body = response.json()
        assert body["total"] > 0, endpoint
        assert isinstance(body["items"], list) and body["items"], endpoint
        assert "next_cursor" in body

    timetable = client.get(
        "/api/v1/timetable", headers=headers, params={"section_id": "syn-sec-alpha-7a"}
    ).json()
    assert timetable["total"] == 35
    assert {row["day"] for row in timetable["items"]} == {
        "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"
    }
    assert {row["period"] for row in timetable["items"]} == set(range(1, 8))
    assert all(row["subject"] and row["staff_id"] and row["room"] for row in timetable["items"])

    attendance = client.get(
        "/api/v1/attendance", headers=headers, params={"student_id": "syn-stu-alpha-7a-0001"}
    ).json()
    assert attendance["total"] > 0
    assert all(row["code"] in ("P", "A", "L", "E") for row in attendance["items"])
    sessions = client.get(
        "/api/v1/attendance/sessions", headers=headers, params={"section_id": "syn-sec-alpha-7a"}
    ).json()
    assert any(row["marked"] is False for row in sessions["items"])

    teachers = client.get("/api/v1/staff", headers=headers, params={"role": "teacher"}).json()
    assert teachers["total"] > 0
    principals = client.get("/api/v1/staff", headers=headers, params={"role": "principal"}).json()
    assert principals["total"] == 2
    assert all("principal" in row["role_ids"] for row in principals["items"])

    visits = client.get("/api/v1/clinic/visits", headers=headers, params={"category": "flu_like"}).json()
    assert visits["total"] > 0
    consents = client.get(
        "/api/v1/consents", headers=headers, params={"channel": "whatsapp_business"}
    ).json()
    assert consents["total"] > 0
    invoices = client.get(
        "/api/v1/finance/invoices", headers=headers, params={"status": "overdue"}
    ).json()
    assert invoices["total"] > 0
    assert all(row["amount_aed"] > 0 and row["currency"] == "AED" for row in invoices["items"])
    docs = client.get("/api/v1/documents", headers=headers).json()
    assert all(row["checksum"] and row["media_type"] == "application/pdf" for row in docs["items"])
    absences = client.get("/api/v1/staff-absences", headers=headers).json()
    assert any(row["status"] == "open" for row in absences["items"])


def test_incremental_changes_cursor_and_tenant_scope() -> None:
    client, dataset = _client()
    headers = _headers(GROUP_KEY)
    first = client.get("/api/v1/changes", headers=headers, params={"since": 0, "limit": 5}).json()
    assert first["count"] == 5
    assert first["total"] == len(dataset["changes"])
    assert [row["cursor"] for row in first["items"]] == [1, 2, 3, 4, 5]
    assert first["next_cursor"] == "5"
    assert first["latest_cursor"] == len(dataset["changes"])
    remaining = client.get(
        "/api/v1/changes",
        headers=headers,
        params={"since": int(first["next_cursor"]), "limit": 200},
    ).json()
    assert remaining["count"] == len(dataset["changes"]) - 5
    assert all(row["cursor"] > 5 for row in remaining["items"])
    latest = client.get(
        "/api/v1/changes", headers=headers, params={"since": remaining["latest_cursor"]}
    ).json()
    assert latest["count"] == 0 and latest["items"] == []

    alpha = client.get("/api/v1/changes", headers=_headers(ALPHA_KEY), params={"since": 0}).json()
    assert alpha["items"]
    assert all(row["school_id"] == "syn-school-alpha" for row in alpha["items"])
    beta = client.get("/api/v1/changes", headers=_headers(BETA_KEY), params={"since": 0}).json()
    assert beta["items"]
    assert all(row["school_id"] == "syn-school-beta" for row in beta["items"])
    assert client.get(
        "/api/v1/changes?school_id=syn-school-alpha", headers=_headers(BETA_KEY)
    ).status_code == 403


def test_read_only_guard_and_simulation_request_audit() -> None:
    client, _dataset = _client()
    headers = _headers(GROUP_KEY)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = client.request(method, "/api/v1/students", headers=headers, json={})
        assert response.status_code == 405
        assert response.json()["error"]["code"] == "READ_ONLY_SIMULATION"
    audit = client.get("/__sim/requests", headers=headers, params={"limit": 20})
    assert audit.status_code == 200
    entries = audit.json()["items"]
    assert any(entry["method"] == "POST" and entry["status"] == 405 for entry in entries)
    # Audit view requires sim:admin scope.
    assert client.get("/__sim/requests", headers=_headers(ALPHA_KEY)).status_code == 403
    # Normal read is logged with key identity.
    client.get("/api/v1/students", headers=_headers(ALPHA_KEY))
    entries = client.get(
        "/__sim/requests", headers=headers, params={"limit": 5}
    ).json()["items"]
    assert any(entry["path"] == "/api/v1/students" and entry["key_name"] == "alpha-reader" for entry in entries)
    # No auth still records without leaking key values.
    client.get("/api/v1/students")
    entries = client.get(
        "/__sim/requests", headers=headers, params={"limit": 5}
    ).json()["items"]
    assert all("sim-erp" not in json.dumps(entry) for entry in entries)


def test_client_helper_and_cli_generate_are_usable(tmp_path: Path) -> None:
    dataset = generate_erp_dataset(SimulationConfig(profile="compact"))
    keys = dev_api_keys(dataset["group_id"], [s["school_id"] for s in dataset["schools"]])
    app = create_app(dataset, api_keys=keys)
    test_client = TestClient(app)
    transport = test_client._transport
    with SimulatedERPClient(transport=transport, api_key=GROUP_KEY) as client:
        assert client.health()["status"] == "ok"
        assert client.meta()["counts"]["students"] == 22
        all_students = list(client.iter_collection("students", limit=4))
        assert len(all_students) == 22 and len({row["student_id"] for row in all_students}) == 22
        assert client.get("students", all_students[0]["student_id"])["student_id"] == all_students[0]["student_id"]
        assert client.changes(since=0, school_id="syn-school-alpha")["count"] > 0
        assert client.list("classes", limit=2)["count"] == 2

    out = tmp_path / "erp.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "simulated_erp",
            "generate",
            "--profile",
            "compact",
            "--seed",
            "20261216",
            "--out",
            str(out),
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    printed = json.loads(result.stdout)
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert printed["dataset_hash"] == saved["dataset_hash"] == dataset["dataset_hash"]
    assert saved["counts"]["students"] == 22
