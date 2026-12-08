"""ALAN-1 Day 10 — artifact viewer registry (list, counts, download).

The viewer is only honest if the registry is honest:

* the list is scoped to the caller's school and newest first;
* the counts are a real reopen of the file, not a stored guess;
* a cross-tenant download is a 404 and a download returns the registered bytes;
* a malformed filename cannot escape its tenant/run directory;
* a stale row is marked unavailable instead of failing the whole list.

Every file and row here is synthetic.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")
os.environ.setdefault("MSOE_ALAN_WORKER", "off")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
from alan import artifact_registry, artifact_service, constants, teacher_studio
from alan.ddl import ALAN_DDL, PG_CONFIG
from alan.templates import TemplateStore

SCHOOL = f"pytest_av_{uuid.uuid4().hex[:10]}"
OTHER = f"pytest_av_other_{uuid.uuid4().hex[:6]}"

PLAN = {
    "title": "Synthetic viewer lesson",
    "subject": "Physics",
    "grade": "Grade 9",
    "curriculum_track": "British",
    "owner": "Synthetic Teacher",
    "objectives": ["Describe a net force"],
    "prior_knowledge": ["Speed and distance"],
    "concept": ["A net force changes motion"],
    "example": ["A 2 kg cart with 4 N accelerates at 2 m/s2"],
    "guided_practice": ["Label the forces on a ball"],
    "independent_practice": ["Solve three force problems"],
    "differentiation": ["Support: force diagram template"],
    "assessment": ["Define net force"],
    "homework": ["Complete the force worksheet"],
    "citations": ["Synthetic curriculum standard S-9.3"],
    "rubric": {
        "max_marks": 20,
        "criteria": [
            {"name": "Recall force terms", "max_marks": 5,
             "keywords": ["force", "net"]},
            {"name": "Apply F = ma", "max_marks": 10,
             "keywords": ["calculate", "acceleration"]},
            {"name": "Analyse a diagram", "max_marks": 5,
             "keywords": ["analyse", "diagram"]},
        ],
    },
}


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


@pytest.fixture(scope="module")
def out_root(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("artifact-viewer")


@pytest.fixture(scope="module", autouse=True)
def schema(out_root: Path):
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()
    yield
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for school in (SCHOOL, OTHER):
                cur.execute("DELETE FROM chat_artifacts WHERE school_id=%s",
                            (school,))
                cur.execute(
                    "DELETE FROM audit_log WHERE school_id=%s AND event_type=%s",
                    (school, constants.EVENT_ARTIFACT))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    previous = dict(main.API_KEYS)
    main.API_KEYS = {SCHOOL: "av-test-key", OTHER: "other-av-key"}
    try:
        yield TestClient(main.app)
    finally:
        main.API_KEYS = previous


def _render(out_root: Path) -> dict:
    return teacher_studio.render_teacher_studio(
        SCHOOL, PLAN, actor="pytest-viewer", out_root=out_root)


def _artifact(body: dict, kind: str, *, name_contains: str = "") -> dict:
    for item in body["artifacts"]:
        if item["kind"] == kind and name_contains in item["filename"]:
            return item
    raise AssertionError(f"no {kind} artifact containing {name_contains!r}")


def _pdf_row(out_root: Path) -> dict:
    run_id = "TS-PDF" + uuid.uuid4().hex[:12]
    out = out_root / "teacher-studio" / SCHOOL / run_id
    request = artifact_service.ArtifactRequest(
        kind="PDF",
        title="Synthetic viewer PDF",
        school_id=SCHOOL,
        run_id=run_id,
        as_of="2026-11-17",
        summary=("Synthetic line for the viewer.",),
        citations=("Synthetic clause S-1",),
    )
    result = artifact_service.render_pdf(request, out)
    return TemplateStore().register_artifact(
        school_id=SCHOOL, result=result, created_by="pytest", run_id=run_id,
        citations=("Synthetic clause S-1",), as_of="2026-11-17")


# ---------------------------------------------------------------------------
# List and counts
# ---------------------------------------------------------------------------

def test_list_is_school_scoped_and_newest_first(out_root: Path):
    first = _render(out_root)
    time.sleep(0.02)
    second = _render(out_root)

    rows = artifact_registry.list_artifacts(SCHOOL)
    assert len(rows) >= 8
    assert all(row["school_id"] == SCHOOL for row in rows)
    assert rows[0]["run_id"] == second["run_id"]
    assert rows[0]["created_at"] >= rows[1]["created_at"]
    assert first["run_id"] in {row["run_id"] for row in rows}

    assert artifact_registry.list_artifacts(OTHER) == []


def test_describe_reports_real_counts_and_flags(out_root: Path):
    body = _render(out_root)
    pptx = _artifact(body, "PPTX")
    xlsx = _artifact(body, "XLSX")
    docx = _artifact(body, "DOCX", name_contains="rubric")

    pptx_row = artifact_registry.get_artifact(SCHOOL, pptx["artifact_id"])
    assert pptx_row is not None
    pptx_detail = artifact_registry.describe(pptx_row, out_root)
    assert pptx_detail["available"] is True
    assert pptx_detail["slides"] == 12
    assert pptx_detail["pages"] == 0
    assert pptx_detail["has_macros"] is False
    assert pptx_detail["has_external_links"] is False
    assert pptx_detail["citations"] == PLAN["citations"]
    assert pptx_detail["as_of"] == body["as_of"]
    assert len(pptx_detail["spec_hash"]) == 64
    assert "Generated by Alan" in pptx_detail["footer"]
    assert pptx_detail["download_path"].endswith(pptx["artifact_id"])

    xlsx_row = artifact_registry.get_artifact(SCHOOL, xlsx["artifact_id"])
    xlsx_detail = artifact_registry.describe(xlsx_row, out_root)
    assert xlsx_detail["sheets"] == 2
    assert xlsx_detail["sheet_names"] == ["Data", "Evidence"]

    docx_row = artifact_registry.get_artifact(SCHOOL, docx["artifact_id"])
    docx_detail = artifact_registry.describe(docx_row, out_root)
    assert docx_detail["available"] is True
    assert "Details" in docx_detail["headings"]

    pdf_row = _pdf_row(out_root)
    pdf_detail = artifact_registry.describe(pdf_row, out_root)
    assert pdf_detail["available"] is True
    assert pdf_detail["pages"] >= 1
    assert pdf_detail["has_external_links"] is False


def test_stale_row_is_unavailable_not_fatal(out_root: Path):
    row = {
        "artifact_id": "missing" + uuid.uuid4().hex[:8],
        "school_id": SCHOOL,
        "run_id": "TS-missing",
        "kind": "DOCX",
        "filename": "missing.docx",
        "bytes": 10,
        "sha256": "a" * 64,
        "status": "READY",
        "citations": [],
        "as_of": "2026-11-17",
    }
    detail = artifact_registry.describe(row, out_root)
    assert detail["available"] is False
    assert detail["slides"] == 0
    assert detail["sheets"] == 0


# ---------------------------------------------------------------------------
# Download and traversal
# ---------------------------------------------------------------------------

def test_api_list_and_download_agree(client, out_root: Path, monkeypatch):
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(out_root))
    body = _render(out_root)
    pptx = _artifact(body, "PPTX")

    listing = client.get("/api/v1/chat/artifacts",
                         headers={"X-API-Key": "av-test-key"})
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    assert payload["school_id"] == SCHOOL
    assert payload["count"] >= 4
    listed = next(item for item in payload["artifacts"]
                  if item["artifact_id"] == pptx["artifact_id"])
    assert listed["slides"] == 12
    assert listed["available"] is True
    assert listed["citations"] == PLAN["citations"]

    download = client.get(
        f"/api/v1/chat/artifacts/{pptx['artifact_id']}",
        headers={"X-API-Key": "av-test-key"})
    assert download.status_code == 200, download.text
    assert len(download.content) == pptx["bytes"]
    import hashlib
    assert hashlib.sha256(download.content).hexdigest() == pptx["sha256"]

    cross = client.get(
        f"/api/v1/chat/artifacts/{pptx['artifact_id']}",
        headers={"X-API-Key": "other-av-key"})
    assert cross.status_code == 404, cross.text


def test_path_traversal_is_refused(out_root: Path):
    base = {"school_id": SCHOOL, "run_id": "TS-traversal", "kind": "DOCX"}
    for filename in ("../evil.docx", "sub/evil.docx", "..", ""):
        with pytest.raises(artifact_registry.ArtifactRegistryError):
            artifact_registry.artifact_path(
                {**base, "filename": filename}, out_root)


def test_describe_never_reports_a_macro_or_link(out_root: Path):
    body = _render(out_root)
    for item in body["artifacts"]:
        row = artifact_registry.get_artifact(SCHOOL, item["artifact_id"])
        detail = artifact_registry.describe(row, out_root)
        assert detail["has_macros"] is False
        assert detail["has_external_links"] is False


def test_api_pages_renders_real_page_images(
        client, out_root: Path, monkeypatch):
    """The viewer shows a page image, not a PDF plugin or a text guess."""
    import shutil
    if shutil.which("pdftoppm") is None:
        pytest.skip("Poppler is not installed in this environment")
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(out_root))
    body = _render(out_root)
    docx = _artifact(body, "DOCX")
    headers = {"X-API-Key": "av-test-key"}

    listing = client.get(
        f"/api/v1/chat/artifacts/{docx['artifact_id']}/pages",
        headers=headers)
    assert listing.status_code == 200, listing.text
    payload = listing.json()
    assert payload["status"] == "OK"
    assert payload["count"] >= 1
    assert payload["pages"][0]["page"] == 1
    assert payload["pages"][0]["url"].endswith("/pages/1")

    image = client.get(payload["pages"][0]["url"], headers=headers)
    assert image.status_code == 200, image.text
    assert image.headers["content-type"] == "image/png"
    assert image.content.startswith(b"\x89PNG")


def test_api_preview_and_edit_create_a_new_version(
        client, out_root: Path, monkeypatch):
    """The original file is immutable; an edit registers a new artifact."""
    monkeypatch.setattr(constants, "EVIDENCE_ROOT", str(out_root))
    body = _render(out_root)
    docx = _artifact(body, "DOCX")
    headers = {"X-API-Key": "av-test-key"}

    preview = client.get(
        f"/api/v1/chat/artifacts/{docx['artifact_id']}/preview",
        headers=headers)
    assert preview.status_code == 200, preview.text
    payload = preview.json()
    assert payload["kind"] == "DOCX"
    assert payload["editable"] is True
    assert payload["blocks"]
    assert any("Synthetic viewer lesson" in block["text"]
               for block in payload["blocks"])

    original = artifact_registry.artifact_path(
        artifact_registry.get_artifact(SCHOOL, docx["artifact_id"]))
    before = original.read_bytes()

    edited = client.post(
        f"/api/v1/chat/artifacts/{docx['artifact_id']}/edit",
        headers=headers,
        json={"edits": [{
            "find": "Synthetic viewer lesson",
            "replace": "Edited synthetic viewer lesson",
        }]})
    assert edited.status_code == 200, edited.text
    result = edited.json()
    assert result["status"] == "OK"
    assert result["replacements"] >= 1
    assert result["artifact"]["artifact_id"] != docx["artifact_id"]
    assert result["artifact"]["available"] is True
    assert result["artifact"]["download_path"].endswith(
        result["artifact"]["artifact_id"])
    assert original.read_bytes() == before
