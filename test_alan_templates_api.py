"""ALAN-1 Day 11 — school-owned artifact template management API.

The store is already covered by ``test_alan_templates.py``.  This suite proves
the HTTP surface and the settings contract:

* versions are created, activated, rolled back and reset to the shipped
  template, all scoped to the caller's school;
* a sample is refused **by name** for a macro extension, a macro package, an
  external relationship or an oversized file, and a refused sample creates no
  version;
* an accepted sample is stored under its SHA-256 and the version records the
  hash;
* only ``templates.manage`` can change a template; a body ``school_id`` cannot
  switch tenant; and the actions create zero approval/outbox rows.

Every spec, sample and school here is synthetic.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import time
import uuid
import zipfile
from pathlib import Path

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
from alan import artifact_service, constants, templates
from alan.ddl import ALAN_DDL, PG_CONFIG

SCHOOL = f"pytest_tpl_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_tpl_other_{uuid.uuid4().hex[:6]}"

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env,
                      "day11-test-secret-0123456789")

SPEC = (
    "# Synthetic school DOCX contract\n\n"
    "- One idea per section.\n"
    "- Cite the source of every number.\n"
)
SPEC_V2 = SPEC + "\n- Add a bilingual caption.\n"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


def _count(sql: str, params: tuple = ()) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _template_count() -> int:
    return _count("SELECT COUNT(*) FROM artifact_templates WHERE school_id=%s",
                  (SCHOOL,))


def _clear_templates() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM artifact_templates WHERE school_id=%s",
                        (SCHOOL,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module", autouse=True)
def schema():
    _apply_schema()
    yield
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute("DELETE FROM artifact_templates WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s AND event_type=%s",
                    (school, constants.EVENT_ARTIFACT))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s AND event_type='auth' "
                    "AND action LIKE '%%/api/v1/plugin/templates%%'",
                    (school,))
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM action_outbox WHERE payload->>'school_id'=%s",
                    (school,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "tpl-test-key", OTHER: "other-tpl-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _session(client: TestClient, person_id: str, role: str) -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": SCHOOL,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch",
                           json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _headers(key: str = "tpl-test-key") -> dict[str, str]:
    return {"X-API-Key": key}


def _create(client: TestClient, *, name: str = "Synthetic contract",
            spec: str = SPEC, kind: str = "DOCX",
            sample: Path | None = None,
            sample_filename: str | None = None,
            headers: dict[str, str] | None = None) -> dict:
    body: dict = {"kind": kind, "name": name, "spec_markdown": spec}
    if sample is not None:
        body["sample_base64"] = base64.b64encode(sample.read_bytes()).decode()
        body["sample_filename"] = sample_filename or sample.name
    response = client.post("/api/v1/plugin/templates", json=body,
                           headers=headers or _headers())
    return {"response": response, "body": body}


def _render_sample(tmp_path: Path, kind: str) -> Path:
    request = artifact_service.ArtifactRequest(
        kind=kind,
        title="Synthetic template sample",
        summary=("Synthetic line.",),
        evidence_rows=(("synthetic_roster", "2026-11-17", "3"),),
        citations=("Synthetic clause S-11",),
        run_id="pytest-tpl",
        school_id="pytest",
    )
    result = artifact_service.render(kind, request, tmp_path / f"sample-{kind.lower()}")
    return Path(result.path)


def _inject_member(source: Path, destination: Path, member: str,
                   body: bytes = b"synthetic") -> Path:
    with zipfile.ZipFile(source) as original:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as patched:
            for item in original.infolist():
                patched.writestr(item, original.read(item.filename))
            patched.writestr(member, body)
    destination.write_bytes(buffer.getvalue())
    return destination


# ---------------------------------------------------------------------------
# Version lifecycle
# ---------------------------------------------------------------------------

def test_empty_list_is_school_scoped(client):
    own = client.get("/api/v1/plugin/templates", headers=_headers())
    assert own.status_code == 200, own.text
    assert own.json()["count"] == 0
    assert own.json()["templates"] == []

    other = client.get("/api/v1/plugin/templates", headers=_headers("other-tpl-key"))
    assert other.status_code == 200
    assert other.json()["count"] == 0


def test_create_activate_rollback_and_reset(client):
    first = _create(client, name="First contract")["response"]
    assert first.status_code == 201, first.text
    first_row = first.json()["template"]
    assert first_row["version"] == 1
    assert first_row["is_active"] is False
    assert len(first_row["spec_hash"]) == 64

    second = _create(client, name="Second contract", spec=SPEC_V2)["response"]
    assert second.status_code == 201, second.text
    assert second.json()["template"]["version"] == 2

    listing = client.get("/api/v1/plugin/templates", headers=_headers())
    rows = listing.json()["templates"]
    assert [row["version"] for row in rows] == [2, 1]
    assert all(row["is_active"] is False for row in rows)

    activated = client.post("/api/v1/plugin/templates/DOCX/2/activate",
                            headers=_headers())
    assert activated.status_code == 200, activated.text
    assert activated.json()["template"]["version"] == 2
    assert activated.json()["template"]["is_active"] is True

    active = client.get("/api/v1/plugin/templates/DOCX/active",
                        headers=_headers())
    assert active.status_code == 200
    assert active.json()["active"]["version"] == 2
    assert active.json()["source"] == "school"

    rolled = client.post("/api/v1/plugin/templates/DOCX/rollback",
                         headers=_headers())
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["template"]["version"] == 1
    # The newer row stays readable after a rollback.
    assert client.get("/api/v1/plugin/templates", headers=_headers()).json()[
        "count"] == 2

    reset = client.delete("/api/v1/plugin/templates/DOCX/active",
                          headers=_headers())
    assert reset.status_code == 200, reset.text
    assert reset.json()["source"] == "shipped"
    shipped = client.get("/api/v1/plugin/templates/DOCX/active",
                         headers=_headers())
    assert shipped.json()["active"] is None
    assert shipped.json()["source"] == "shipped"


def test_rollback_at_the_earliest_version_is_refused(client):
    _clear_templates()
    created = _create(client, name="Only version")["response"]
    version = created.json()["template"]["version"]
    client.post(f"/api/v1/plugin/templates/DOCX/{version}/activate",
                headers=_headers())
    refused = client.post("/api/v1/plugin/templates/DOCX/rollback",
                          headers=_headers())
    assert refused.status_code == 422, refused.text
    assert "earliest" in refused.json()["detail"]["message"]
    failures = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='template.rollback' "
        "AND outcome='FAILED'", (SCHOOL, constants.EVENT_ARTIFACT))
    assert failures >= 1


# ---------------------------------------------------------------------------
# Sample validation — refused by name
# ---------------------------------------------------------------------------

def test_macro_enabled_extension_is_refused_by_name(client):
    before = _template_count()
    response = client.post(
        "/api/v1/plugin/templates",
        json={
            "kind": "DOCX",
            "name": "Hostile extension",
            "spec_markdown": SPEC,
            "sample_filename": "hostile.xlsm",
            "sample_base64": base64.b64encode(b"synthetic").decode(),
        },
        headers=_headers())
    assert response.status_code == 422, response.text
    message = response.json()["detail"]["message"]
    assert "hostile.xlsm" in message
    assert "macro-enabled" in message
    assert _template_count() == before
    failures = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND action='template.create' "
        "AND outcome='FAILED'", (SCHOOL, constants.EVENT_ARTIFACT))
    assert failures >= 1


def test_macro_package_is_refused_by_name(client, tmp_path):
    before = _template_count()
    source = _render_sample(tmp_path, "XLSX")
    hostile = _inject_member(source, tmp_path / "sample.xlsx",
                             "xl/vbaProject.bin")
    response = _create(client, name="Macro package", kind="XLSX",
                       sample=hostile)["response"]
    assert response.status_code == 422, response.text
    message = response.json()["detail"]["message"]
    assert "macro detected in sample.xlsx" == message
    assert _template_count() == before


def test_external_link_is_refused_by_name(client, tmp_path):
    source = _render_sample(tmp_path, "DOCX")
    hostile = _inject_member(
        source, tmp_path / "sample.docx", "word/_rels/hostile.xml.rels",
        b'<?xml version="1.0"?><Relationships><Relationship '
        b'TargetMode="External" Target="https://example.test/x"/></Relationships>')
    response = _create(client, name="External link", kind="DOCX",
                       sample=hostile)["response"]
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["message"] == (
        "external link detected in sample.docx")


def test_oversized_sample_is_refused_by_name(client, tmp_path, monkeypatch):
    before = _template_count()
    source = _render_sample(tmp_path, "DOCX")
    monkeypatch.setattr(templates, "MAX_SAMPLE_BYTES", 1)
    response = _create(client, name="Too large", sample=source)["response"]
    assert response.status_code == 422, response.text
    message = response.json()["detail"]["message"]
    assert source.name in message
    assert "over the 1 byte cap" in message
    assert _template_count() == before


def test_a_valid_sample_is_stored_with_its_hash(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    source = _render_sample(tmp_path, "DOCX")
    response = _create(client, name="With sample", sample=source)["response"]
    assert response.status_code == 201, response.text
    row = response.json()["template"]
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    assert row["sample_filename"] == source.name
    assert row["sample_sha256"] == expected
    assert row["sample_stored"] is True

    stored = templates.sample_store_path(
        SCHOOL, "DOCX", expected, source.name, root=tmp_path)
    assert stored.is_file()
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == expected


def test_spec_hash_changes_with_the_sample(client, tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(tmp_path))
    plain = _create(client, name="Plain", spec=SPEC)["response"]
    with_sample = _create(client, name="Sampled", spec=SPEC,
                          sample=_render_sample(tmp_path, "DOCX"))["response"]
    assert plain.status_code == 201
    assert with_sample.status_code == 201
    assert plain.json()["template"]["spec_hash"] != \
        with_sample.json()["template"]["spec_hash"]
    assert len(plain.json()["template"]["spec_hash"]) == 64
    assert len(with_sample.json()["template"]["spec_hash"]) == 64


# ---------------------------------------------------------------------------
# Permission, tenant, audit and read-only invariants
# ---------------------------------------------------------------------------

def test_teacher_is_denied_and_admin_allowed(client):
    teacher = _session(client, "T-11", "teacher")
    assert client.get("/api/v1/plugin/templates",
                      headers=teacher).status_code == 403
    assert client.post("/api/v1/plugin/templates",
                       json={"kind": "DOCX", "name": "Nope",
                             "spec_markdown": SPEC},
                       headers=teacher).status_code == 403

    admin = _session(client, "A-11", "admin")
    assert client.get("/api/v1/plugin/templates",
                      headers=admin).status_code == 200


def test_body_school_spoof_is_refused(client):
    before = _template_count()
    response = client.post(
        "/api/v1/plugin/templates",
        json={"kind": "DOCX", "name": "Spoof", "spec_markdown": SPEC,
              "school_id": OTHER},
        headers=_headers())
    assert response.status_code == 403, response.text
    assert _template_count() == before


def test_template_changes_create_no_approval_or_outbox_rows(client):
    approvals_before = _count("SELECT COUNT(*) FROM approval_actions")
    outbox_before = _count("SELECT COUNT(*) FROM action_outbox")
    created = _create(client, name="Read-only check")["response"]
    version = created.json()["template"]["version"]
    client.post(f"/api/v1/plugin/templates/DOCX/{version}/activate",
                headers=_headers())
    client.delete("/api/v1/plugin/templates/DOCX/active", headers=_headers())
    assert _count("SELECT COUNT(*) FROM approval_actions") == approvals_before
    assert _count("SELECT COUNT(*) FROM action_outbox") == outbox_before


def test_audit_records_each_action_without_the_spec_body(client):
    _clear_templates()
    first = _create(client, name="Audited one")["response"]
    second = _create(client, name="Audited two", spec=SPEC_V2)["response"]
    version = second.json()["template"]["version"]
    assert first.status_code == 201 and second.status_code == 201
    client.post(f"/api/v1/plugin/templates/DOCX/{version}/activate",
                headers=_headers())
    client.post("/api/v1/plugin/templates/DOCX/rollback", headers=_headers())
    client.delete("/api/v1/plugin/templates/DOCX/active", headers=_headers())

    for action in ("template.create", "template.activate",
                   "template.rollback", "template.deactivate"):
        rows = _count(
            "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
            "AND event_type=%s AND action=%s AND outcome='OK'",
            (SCHOOL, constants.EVENT_ARTIFACT, action))
        assert rows >= 1, action
    leaked = _count(
        "SELECT COUNT(*) FROM audit_log WHERE school_id=%s "
        "AND event_type=%s AND detail::text LIKE %s",
        (SCHOOL, constants.EVENT_ARTIFACT, "%One idea per section%"))
    assert leaked == 0


def test_offline_template_creation_is_deterministic(client):
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    first = _create(client, name="Deterministic one", spec=SPEC)["response"]
    second = _create(client, name="Deterministic two", spec=SPEC)["response"]
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["template"]["spec_hash"] == \
        second.json()["template"]["spec_hash"]
