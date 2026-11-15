"""ALAN-1 Day 7 — M8 portal co-sign readiness.

The invariants under test:

* the reviewed ``adek_esis.html`` snapshot verifies every target field in the
  existing ``PORTAL_SELECTOR_MAPS`` profile (the real number, not a padded one);
* a mutated snapshot refuses with ``PORTAL_SCHEMA_MISMATCH`` and names the
  selector that drifted;
* the drift decision writes one audit row;
* the read is read-only: zero approval rows, zero outbox rows, no submit, no
  export pack and no credential;
* the payload carries value hashes, never the raw field values;
* unknown portals/drifts are refused; the read is tenant-scoped and works with
  ``MSOE_LLM_EXTERNAL=off``.

Every value used here is synthetic.
"""

from __future__ import annotations

import json
import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
from alan import portal_cosign
from alan.ddl import PG_CONFIG
from integrations.dom_sinker.mapper import PORTAL_SELECTOR_MAPS

SCHOOL = f"pytest_cosign_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_cosign_other_{uuid.uuid4().hex[:6]}"
KEY = "cosign-test-key"

ADEK_FIELDS = len(PORTAL_SELECTOR_MAPS["adek_esis"])


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _count(sql: str, params: tuple = ()) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _audit_rows(school_id: str) -> list[dict]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school_id, outcome, detail FROM audit_log "
                "WHERE event_type='chat_event' "
                "AND action='portal.cosign.readiness' AND school_id=%s "
                "ORDER BY id DESC",
                (school_id,),
            )
            return [
                {"school_id": row[0], "outcome": row[1], "detail": row[2]}
                for row in cur.fetchall()
            ]
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def cleaned():
    yield
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s "
                    "AND event_type='chat_event' "
                    "AND action='portal.cosign.readiness'",
                    (school,))
                cur.execute(
                    "DELETE FROM approval_actions WHERE school_id=%s", (school,))
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: KEY, OTHER: "other-cosign-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _get(client: TestClient, *, key: str = KEY,
         portal_target: str | None = None,
         drift: str | None = None) -> dict:
    params: dict[str, str] = {}
    if portal_target is not None:
        params["portal_target"] = portal_target
    if drift is not None:
        params["drift"] = drift
    response = client.get("/api/v1/chat/sinker/readiness", params=params,
                          headers={"X-API-Key": key})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_reviewed_fixture_verifies_every_adek_field(client):
    body = _get(client)
    assert body["status"] == "OK"
    assert body["portal_target"] == "adek_esis"
    assert body["snapshot"] == "reviewed-fixture"
    assert body["verified"] == body["total"] == ADEK_FIELDS
    # The oracle brief said 12/12; the committed fixture and selector map have
    # ten target fields. Report the real number rather than padding the matrix.
    assert ADEK_FIELDS == 10
    assert len(body["rows"]) == ADEK_FIELDS
    assert all(row["status"] == "VERIFIED" for row in body["rows"])
    assert all(row["found"] is True for row in body["rows"])
    assert all(row["value_sha256"] for row in body["rows"])
    assert body["drifted_selectors"] == []
    assert body["save_clicked"] is False
    assert body["submit_clicked"] is False
    assert body["export_pack"] is False
    assert body["credentials_included"] is False
    assert body["alan_can_write"] is False
    assert body["evidence"]["row_count"] == ADEK_FIELDS


def test_the_payload_never_carries_a_raw_field_value(client):
    body = _get(client)
    rendered = json.dumps(body)
    for raw in ("SYN-0001", "PHY-9", "Synthetic readiness probe"):
        assert raw not in rendered
    assert "value" not in {key for row in body["rows"] for key in row}
    assert "cookie" not in rendered.lower()
    assert body["credentials_included"] is False


@pytest.mark.parametrize("drift,selector", [
    ("remove-field", "input[name='minutesPresent']"),
    ("rename-field", "input[name='minutesPresent']"),
    ("stale-value", "input[name='attendanceDate']"),
])
def test_a_mutated_snapshot_refuses_and_names_the_selector(client, drift, selector):
    body = _get(client, drift=drift)
    assert body["status"] == "REFUSED"
    assert body["refusal_code"] == "PORTAL_SCHEMA_MISMATCH"
    assert selector in body["drifted_selectors"]
    assert selector in body["refusal"]["selectors"]
    assert body["verified"] < body["total"]
    assert body["save_clicked"] is False and body["submit_clicked"] is False

    rows = _audit_rows(SCHOOL)
    assert rows, "the drift decision must be audited"
    latest = rows[0]
    assert latest["outcome"] == "REFUSED"
    assert latest["detail"]["refusal_code"] == "PORTAL_SCHEMA_MISMATCH"
    assert selector in latest["detail"]["drifted_selectors"]
    assert latest["detail"]["submit_clicked"] is False


def test_the_read_creates_no_approval_or_outbox_row(client):
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    outbox_before = _count("SELECT COUNT(*) FROM action_outbox")
    _get(client)
    _get(client, drift="remove-field")
    _get(client, drift="stale-value")
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before
    assert _count("SELECT COUNT(*) FROM action_outbox") == outbox_before


def test_tenant_comes_from_the_session_and_is_audited(client):
    body = _get(client, key="other-cosign-key")
    assert body["school_id"] == OTHER
    assert body["verified"] == body["total"] == ADEK_FIELDS

    refused = _get(client, key="other-cosign-key", drift="rename-field")
    assert refused["status"] == "REFUSED"
    rows = _audit_rows(OTHER)
    assert rows and rows[0]["school_id"] == OTHER
    assert rows[0]["detail"]["refusal_code"] == "PORTAL_SCHEMA_MISMATCH"


def test_unknown_portal_and_drift_are_422(client):
    response = client.get(
        "/api/v1/chat/sinker/readiness",
        params={"portal_target": "not_a_portal"},
        headers={"X-API-Key": KEY})
    assert response.status_code == 422, response.text

    response = client.get(
        "/api/v1/chat/sinker/readiness",
        params={"drift": "typo-drift"},
        headers={"X-API-Key": KEY})
    assert response.status_code == 422, response.text


def test_offline_read_is_deterministic(client):
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    first = _get(client)
    second = _get(client)
    for key in ("status", "verified", "total", "rows", "profile_version",
                "snapshot"):
        assert first[key] == second[key], key
    for key in ("source", "query_hash", "row_count"):
        assert first["evidence"][key] == second["evidence"][key], key
