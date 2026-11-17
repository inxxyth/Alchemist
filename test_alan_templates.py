"""M4 — the artifact template loader and its validation.

Two properties matter and both are proved here:

* a school-owned template is versioned, activated and rolled back, and every
  render records the id, version and spec hash it ran under;
* an upload that fails a check is refused **by name** and never stored, so a
  macro, an external link or an oversized file cannot become a template.

The four renderers are exercised unchanged: this module is a loader on top of
them, not a rewrite.
"""

from __future__ import annotations

import hashlib
import io
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from alan import artifact_service, constants
from alan.ddl import PG_CONFIG
from alan.templates import (
    TemplateError,
    TemplateStore,
    spec_hash,
    validate_sample,
)

FIXED_NOW = datetime(2026, 11, 15, 6, 30, tzinfo=timezone.utc)
SPEC = (
    "# Pytest DOCX template\n\n## Contract\n"
    "- One idea per section.\n- Cite the source of every number.\n"
)


def _new_school() -> str:
    return f"pytest_m4_{uuid.uuid4().hex[:10]}"


def _request(kind: str) -> artifact_service.ArtifactRequest:
    return artifact_service.ArtifactRequest(
        kind=kind,
        title="Synthetic template probe",
        summary=("Synthetic row for a pytest run.",),
        evidence_rows=(("synthetic_roster", "2026-11-15", "3"),),
        citations=("Synthetic clause S-4",),
        run_id="pytest-m4",
        school_id="pytest",
    )


def _render_sample(path: Path, kind: str) -> Path:
    """Render a real file of ``kind`` to use as an uploaded sample."""
    out = path / f"sample-{kind.lower()}"
    result = artifact_service.render(kind, _request(kind), out, FIXED_NOW)
    return Path(result.path)


@pytest.fixture()
def store(tmp_path: Path) -> TemplateStore:
    # Keep accepted samples inside the test's temp dir, never the repo.
    return TemplateStore(sample_root=tmp_path / "samples")


@pytest.fixture()
def school() -> str:
    sid = _new_school()
    yield sid
    import psycopg2

    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM artifact_templates WHERE school_id=%s",
                        (sid,))
            cur.execute("DELETE FROM chat_artifacts WHERE school_id=%s", (sid,))
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# The renderers are unchanged
# ---------------------------------------------------------------------------

def test_four_formats_still_render_and_reopen(tmp_path: Path) -> None:
    for kind in constants.ARTIFACT_KINDS:
        result = artifact_service.render(kind, _request(kind), tmp_path,
                                         FIXED_NOW)
        reopened = artifact_service.validate(result.path, kind)
        assert reopened["bytes"] == result.bytes
        assert reopened["sha256"] == result.sha256
        # No school template exists for this school, so the shipped spec ran.
        assert result.template_id is None
        assert result.template_version is None
        assert len(result.spec_hash) == 64


# ---------------------------------------------------------------------------
# Versioning
# ---------------------------------------------------------------------------

def test_create_activate_version_and_rollback(store: TemplateStore,
                                             school: str) -> None:
    first = store.create(
        school_id=school, kind="DOCX", name="First contract",
        spec_markdown=SPEC, created_by="tester")
    assert first["version"] == 1
    assert first["is_active"] is False
    assert first["kind"] == "DOCX"
    assert len(first["spec_hash"]) == 64

    activated = store.activate(school, "DOCX", 1)
    assert activated["is_active"] is True
    assert store.active(school, "DOCX")["version"] == 1

    second = store.create(
        school_id=school, kind="DOCX", name="Second contract",
        spec_markdown=SPEC + "\n- Add a bilingual caption.\n",
        created_by="tester")
    assert second["version"] == 2, "every change increments the version"
    assert store.active(school, "DOCX")["version"] == 1, \
        "a new version starts inactive"

    store.activate(school, "DOCX", 2)
    assert store.active(school, "DOCX")["version"] == 2
    # One active template per (school, kind) — the previous row is kept.
    rows = store.list(school, "DOCX")
    assert [row["version"] for row in rows] == [2, 1]
    assert [row["is_active"] for row in rows] == [True, False]

    rolled = store.rollback(school, "DOCX")
    assert rolled["version"] == 1
    assert store.active(school, "DOCX")["version"] == 1
    # The newer row stays readable after a rollback.
    assert store.get(school, "DOCX", 2) is not None


def test_rollback_at_the_earliest_version_is_refused(store: TemplateStore,
                                                    school: str) -> None:
    store.create(school_id=school, kind="PDF", name="Only",
                 spec_markdown=SPEC, created_by="tester")
    store.activate(school, "PDF", 1)
    with pytest.raises(TemplateError) as refused:
        store.rollback(school, "PDF")
    assert "earliest" in str(refused.value)


def test_activate_an_unknown_version_is_refused(store: TemplateStore,
                                               school: str) -> None:
    with pytest.raises(TemplateError) as refused:
        store.activate(school, "XLSX", 7)
    assert "version 7" in str(refused.value)


def test_a_template_needs_a_spec(store: TemplateStore, school: str) -> None:
    with pytest.raises(TemplateError) as refused:
        store.create(school_id=school, kind="DOCX", name="Empty spec",
                     spec_markdown="   ", created_by="tester")
    assert "spec_markdown is required" in str(refused.value)


def test_an_unknown_kind_is_refused(store: TemplateStore, school: str) -> None:
    with pytest.raises(TemplateError) as refused:
        store.create(school_id=school, kind="ODT", name="Nope",
                     spec_markdown=SPEC, created_by="tester")
    assert "unknown artifact kind" in str(refused.value)


def test_templates_are_tenant_scoped(store: TemplateStore, school: str) -> None:
    other = _new_school()
    try:
        store.create(school_id=school, kind="DOCX", name="Mine",
                     spec_markdown=SPEC, created_by="tester")
        store.activate(school, "DOCX", 1)
        assert store.active(other, "DOCX") is None
        assert store.list(other) == []
        assert store.resolve(other, "DOCX").template_id is None
    finally:
        import psycopg2

        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM artifact_templates WHERE school_id=%s",
                    (other,))
            conn.commit()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Upload validation — refused by name
# ---------------------------------------------------------------------------

def _inject_member(source: Path, destination: Path, member: str,
                   body: bytes = b"synthetic") -> Path:
    """Copy an OOXML package with one extra member — a test-only fixture."""
    with zipfile.ZipFile(source) as original:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as patched:
            for item in original.infolist():
                patched.writestr(item, original.read(item.filename))
            patched.writestr(member, body)
    destination.write_bytes(buffer.getvalue())
    return destination


def test_a_macro_sample_is_refused_by_name(tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "XLSX")
    hostile = _inject_member(source, tmp_path / "sample.xlsx",
                             "xl/vbaProject.bin")
    with pytest.raises(TemplateError) as refused:
        validate_sample("XLSX", hostile)
    assert str(refused.value) == "macro detected in sample.xlsx"


def test_an_external_link_sample_is_refused_by_name(tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "DOCX")
    hostile = _inject_member(
        source, tmp_path / "sample.docx", "word/_rels/hostile.xml.rels",
        b'<?xml version="1.0"?><Relationships><Relationship '
        b'TargetMode="External" Target="https://example.test/x"/></Relationships>')
    with pytest.raises(TemplateError) as refused:
        validate_sample("DOCX", hostile)
    assert str(refused.value) == "external link detected in sample.docx"


def test_an_oversized_sample_is_refused_by_name(tmp_path: Path,
                                               monkeypatch) -> None:
    # Render first, then lower the cap below the real size: the check under
    # test is the upload guard, not the renderer's own budget.
    source = _render_sample(tmp_path, "PDF")
    size = source.stat().st_size
    monkeypatch.setattr(constants, "ARTIFACT_MAX_BYTES", size - 1)
    with pytest.raises(TemplateError) as refused:
        validate_sample("PDF", source)
    message = str(refused.value)
    assert message.startswith(
        f"{source.name} is {size} bytes, over the {size - 1} byte cap")


def test_a_macro_enabled_extension_is_refused_by_name(tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "XLSX")
    hostile = source.rename(tmp_path / "sample.xlsm")
    with pytest.raises(TemplateError) as refused:
        validate_sample("XLSX", hostile)
    assert "macro-enabled format" in str(refused.value)
    assert "sample.xlsm" in str(refused.value)


def test_a_wrong_extension_is_refused_by_name(tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "PDF")
    with pytest.raises(TemplateError) as refused:
        validate_sample("DOCX", source)
    assert "has extension '.pdf'" in str(refused.value)


def test_an_unreadable_sample_is_refused_by_name(tmp_path: Path) -> None:
    broken = tmp_path / "sample.docx"
    broken.write_bytes(b"not a zip")
    with pytest.raises(TemplateError) as refused:
        validate_sample("DOCX", broken)
    assert "sample.docx" in str(refused.value)


def test_a_refused_sample_is_never_stored(store: TemplateStore,
                                         school: str, tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "XLSX")
    hostile = _inject_member(source, tmp_path / "sample.xlsx",
                             "xl/vbaProject.bin")
    with pytest.raises(TemplateError):
        store.create(school_id=school, kind="XLSX", name="Hostile",
                     spec_markdown=SPEC, sample_path=hostile,
                     created_by="tester")
    assert store.list(school) == []


def test_a_valid_sample_records_its_hash(store: TemplateStore, school: str,
                                        tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "DOCX")
    row = store.create(school_id=school, kind="DOCX", name="With sample",
                       spec_markdown=SPEC, sample_path=source,
                       created_by="tester")
    assert row["sample_filename"] == source.name
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    assert row["sample_sha256"] == expected
    # The spec hash covers the text *and* the sample.
    assert row["spec_hash"] == spec_hash(SPEC, expected)
    assert row["spec_hash"] != spec_hash(SPEC)


# ---------------------------------------------------------------------------
# Rendering records the template it used
# ---------------------------------------------------------------------------

def test_rendering_records_the_active_template(store: TemplateStore,
                                              school: str,
                                              tmp_path: Path) -> None:
    row = store.create(school_id=school, kind="DOCX", name="School contract",
                       spec_markdown=SPEC, created_by="tester")
    store.activate(school, "DOCX", row["version"])

    result = store.render("DOCX", _request("DOCX"), tmp_path, school_id=school,
                          now=FIXED_NOW)
    assert result.template_id == row["template_id"]
    assert result.template_version == 1
    assert result.spec_hash == row["spec_hash"]
    assert result.spec_hash != artifact_service.template_spec("DOCX")[1]

    reopened = artifact_service.validate(result.path, "DOCX")
    assert reopened["sha256"] == result.sha256


def test_rendering_falls_back_to_the_shipped_spec(store: TemplateStore,
                                                 school: str,
                                                 tmp_path: Path) -> None:
    shipped_text, shipped_hash = artifact_service.template_spec("PDF")
    assert shipped_text
    result = store.render("PDF", _request("PDF"), tmp_path,
                          school_id=school, now=FIXED_NOW)
    assert result.template_id is None
    assert result.template_version is None
    assert result.spec_hash == shipped_hash


def test_a_rolled_back_template_changes_the_recorded_version(
        store: TemplateStore, school: str, tmp_path: Path) -> None:
    first = store.create(school_id=school, kind="PPTX", name="v1",
                         spec_markdown=SPEC, created_by="tester")
    second = store.create(school_id=school, kind="PPTX", name="v2",
                          spec_markdown=SPEC + "\n- v2\n",
                          created_by="tester")
    store.activate(school, "PPTX", second["version"])
    under_v2 = store.render("PPTX", _request("PPTX"), tmp_path,
                            school_id=school, now=FIXED_NOW)
    assert under_v2.template_version == 2

    store.rollback(school, "PPTX")
    under_v1 = store.render("PPTX", _request("PPTX"), tmp_path,
                            school_id=school, now=FIXED_NOW)
    assert under_v1.template_version == 1
    assert under_v1.template_id == first["template_id"]
    assert under_v1.spec_hash != under_v2.spec_hash


def test_register_artifact_persists_the_template_metadata(
        store: TemplateStore, school: str, tmp_path: Path) -> None:
    row = store.create(school_id=school, kind="XLSX", name="School grid",
                       spec_markdown=SPEC, created_by="tester")
    store.activate(school, "XLSX", row["version"])
    result = store.render("XLSX", _request("XLSX"), tmp_path,
                          school_id=school, now=FIXED_NOW)

    registered = store.register_artifact(
        school_id=school, result=result, created_by="tester")
    assert registered["kind"] == "XLSX"
    assert registered["template_id"] == row["template_id"]
    assert registered["template_version"] == 1
    assert registered["spec_hash"] == row["spec_hash"]
    assert registered["sha256"] == result.sha256
    assert registered["status"] == "READY"


# ---------------------------------------------------------------------------
# The Day 3 column exists, and the schema applies twice
# ---------------------------------------------------------------------------

def test_spec_hash_column_is_present_and_nullable() -> None:
    import psycopg2

    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT data_type, is_nullable
                  FROM information_schema.columns
                 WHERE table_name = 'artifact_templates'
                   AND column_name = 'spec_hash'
                """,
            )
            row = cur.fetchone()
    finally:
        conn.close()
    assert row is not None, "artifact_templates.spec_hash is missing"
    assert row[0] == "character"
    assert row[1] == "YES"


def test_the_day3_ddl_applies_twice() -> None:
    import psycopg2

    from alan.ddl import ALAN_DDL

    conn = psycopg2.connect(**PG_CONFIG, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Reviewer follow-ups: tenant guard, symlink, concurrent create
# ---------------------------------------------------------------------------

def test_register_artifact_refuses_another_tenants_thread(
        store: TemplateStore, school: str, tmp_path: Path) -> None:
    from alan import chat_service

    other = _new_school()
    result = store.render("PDF", _request("PDF"), tmp_path,
                          school_id=school, now=FIXED_NOW)
    foreign_thread = chat_service.create_thread(other, "someone-else")
    try:
        with pytest.raises(TemplateError) as refused:
            store.register_artifact(
                school_id=school, result=result, created_by="tester",
                thread_id=foreign_thread["thread_id"])
        assert "does not belong to this school" in str(refused.value)

        # The same thread id is accepted for its own school.
        own_thread = chat_service.create_thread(school, "tester")
        registered = store.register_artifact(
            school_id=school, result=result, created_by="tester",
            thread_id=own_thread["thread_id"])
        assert registered["thread_id"] == own_thread["thread_id"]
    finally:
        import psycopg2

        conn = psycopg2.connect(**PG_CONFIG, connect_timeout=5)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM chat_threads WHERE school_id IN (%s, %s)",
                            (other, school))
            conn.commit()
        finally:
            conn.close()


def test_a_symlinked_sample_is_refused_by_name(tmp_path: Path) -> None:
    source = _render_sample(tmp_path, "DOCX")
    link = tmp_path / "linked.docx"
    link.symlink_to(source)
    with pytest.raises(TemplateError) as refused:
        validate_sample("DOCX", link)
    assert str(refused.value) == "linked.docx is a symbolic link; upload the file itself"


def test_version_allocation_survives_concurrent_creates(store: TemplateStore,
                                                       school: str) -> None:
    import threading

    errors: list[BaseException] = []
    versions: list[int] = []
    lock = threading.Lock()

    def create(index: int) -> None:
        try:
            row = store.create(
                school_id=school, kind="DOCX", name=f"Concurrent {index}",
                spec_markdown=f"{SPEC}\n- variant {index}\n",
                created_by="tester")
            with lock:
                versions.append(row["version"])
        except BaseException as exc:  # pragma: no cover - surfaced below
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=create, args=(index,))
               for index in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert sorted(versions) == [1, 2, 3, 4, 5, 6]
