"""M4 — school-owned artifact templates: load, validate, version, roll back.

A school can replace the shipped ``templates/artifacts/*.md`` contract with its
own markdown, optionally shipping a sample document whose theme the future
renderer will follow. This module owns that lifecycle:

* **create** a version (spec markdown is required; a sample is optional and is
  validated before it is stored);
* **activate** exactly one version per ``(school, kind)``;
* **roll back** to the previous version, keeping the newer row readable;
* **resolve** the contract a render should use — the active school template
  when one exists, otherwise the shipped markdown;
* **register** a rendered file with the template id, version and spec hash it
  was produced under.

What it refuses, and how: an upload is rejected *by name* with the failing
check (``macro detected in sample.xlsx``, ``external link detected in
sample.docx``, ``sample.docx is 31457280 bytes, over the 26214400 byte cap``).
Nothing is ever silently sanitised — a file that fails a check is not stored.

The renderers themselves live in :mod:`alan.artifact_service` and are not
rewritten here: they keep their fixed layout and record the spec hash and
template version they ran under. Parsing the markdown into layout is the
Teacher Studio work (Days 10–13); today the contract is *recorded*, exactly.

Everything is scoped by ``school_id``, which the caller must have resolved from
the authenticated session. No function in this module sends, approves or
executes anything.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

import psycopg2
import psycopg2.extras

from db_config import apply_tenant_to_connection, pg_connect
from tenant_context import school_scoped

from . import artifact_service, constants
from .artifact_service import ArtifactResult, ArtifactRequest, TemplateSource
from .ddl import PG_CONFIG

PG_CONNECT_TIMEOUT = 5

#: Extensions a sample may carry, per kind.
KIND_EXTENSIONS: dict[str, str] = {
    "DOCX": ".docx",
    "XLSX": ".xlsx",
    "PPTX": ".pptx",
    "PDF": ".pdf",
}

#: Macro-enabled OOXML formats. Refused by name — a school cannot upload a
#: document that could run code, and we never strip the macros to "fix" it.
MACRO_EXTENSIONS: frozenset[str] = frozenset({
    ".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".pptm", ".potm", ".ppam",
    ".sldm",
})

MAX_SPEC_CHARS = 200_000
MAX_NAME_CHARS = 128
#: PLAN §6.2 caps a sample at 10 MB.  The artifact ceiling is a separate,
#: larger budget; a sample is never allowed to exceed the smaller of the two.
MAX_SAMPLE_BYTES = 10 * 1024 * 1024


class TemplateError(ValueError):
    """A template or sample cannot be accepted. The message names the check."""


@dataclass(frozen=True)
class SampleCheck:
    """What the validator saw in an uploaded sample."""

    filename: str
    kind: str
    bytes: int
    sha256: str
    reopened: bool


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _normalise_kind(kind: Any) -> str:
    if not isinstance(kind, str):
        raise TemplateError(
            f"artifact kind must be a string, got {type(kind).__name__}")
    resolved = kind.strip().upper()
    if resolved not in constants.ARTIFACT_KINDS:
        raise TemplateError(
            f"unknown artifact kind {kind!r}; expected one of "
            + ", ".join(constants.ARTIFACT_KINDS))
    return resolved


def _segment(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or ""))[:64] or "default"


def sample_cap() -> int:
    """The upload cap: the sample budget, never above the artifact ceiling."""
    return min(MAX_SAMPLE_BYTES, constants.ARTIFACT_MAX_BYTES)


def sample_store_path(school_id: str, kind: str, sample_sha256: str,
                      filename: str,
                      root: str | Path | None = None) -> Path:
    """The content-addressed path a validated sample is stored under.

    The hash is part of the path, so the same bytes resolve to the same file
    and a version can never overwrite a different sample with the same name.
    The filename must be a basename: a caller cannot escape the directory.
    """
    resolved_kind = _normalise_kind(kind)
    name = str(filename or "")
    if not name or Path(name).name != name:
        raise TemplateError("sample filename is not a basename")
    digest = re.sub(r"[^a-f0-9]", "", str(sample_sha256 or "").lower())
    if len(digest) != 64:
        raise TemplateError(
            "sample_sha256 must be a 64-character hexadecimal digest")
    return (Path(root or constants.EVIDENCE_ROOT) / "templates"
            / _segment(school_id) / resolved_kind / digest[:16] / name)


def spec_hash(spec_markdown: str, sample_sha256: str | None = None) -> str:
    """The digest of the contract: its text plus the sample it was written for.

    The separator keeps the two inputs unambiguous, so a spec that happens to
    end in the sample's hex cannot collide with a different pair.
    """
    material = str(spec_markdown or "")
    material += "\n--sample--\n"
    material += str(sample_sha256 or "")
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _row(row: tuple, cur: Any) -> dict[str, Any]:
    return dict(zip([column[0] for column in cur.description], row))


def _template_row(row: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in ("created_at", "updated_at"):
        out[key] = _iso(out.get(key))
    out["is_active"] = bool(out.get("is_active"))
    return out


# ---------------------------------------------------------------------------
# Sample validation
# ---------------------------------------------------------------------------

def validate_sample(kind: str, path: str | Path) -> SampleCheck:
    """Validate an uploaded sample, refusing it by name.

    The checks run cheapest-first and each failure names both the file and the
    rule it broke. A sample that fails is never stored or sanitised.
    """
    resolved_kind = _normalise_kind(kind)
    target = Path(path)
    name = target.name
    if target.is_symlink():
        # A sample is a file the school uploads, never a link to one elsewhere
        # on the host. Refusing the link keeps the stored hash honest.
        raise TemplateError(f"{name} is a symbolic link; upload the file itself")
    if not target.is_file():
        raise TemplateError(f"{name} was not found")

    suffix = target.suffix.lower()
    expected = KIND_EXTENSIONS[resolved_kind]
    if suffix in MACRO_EXTENSIONS:
        raise TemplateError(
            f"{name} is a macro-enabled format ({suffix}); upload the plain "
            f"{expected} instead")
    if suffix != expected:
        raise TemplateError(
            f"{name} has extension {suffix or '(none)'!r}; a {resolved_kind} "
            f"template needs {expected}")

    size = target.stat().st_size
    cap = sample_cap()
    if size > cap:
        raise TemplateError(
            f"{name} is {size} bytes, over the {cap} byte cap")
    if size == 0:
        raise TemplateError(f"{name} is empty")

    if resolved_kind == "PDF":
        raw = target.read_bytes()
        has_macros, has_external_links = False, b"/URI" in raw
    else:
        try:
            has_macros, has_external_links = artifact_service.package_flags(target)
        except Exception as exc:
            raise TemplateError(
                f"{name} is not a readable OOXML package "
                f"({type(exc).__name__})") from exc
    if has_macros:
        raise TemplateError(f"macro detected in {name}")
    if has_external_links:
        raise TemplateError(f"external link detected in {name}")

    # Only a file the library can reopen is a usable sample.
    try:
        reopened = artifact_service.validate(target, resolved_kind)
    except artifact_service.ArtifactError as exc:
        raise TemplateError(f"{name} could not be reopened: {exc}") from exc
    except Exception as exc:
        raise TemplateError(
            f"{name} could not be reopened ({type(exc).__name__})") from exc

    return SampleCheck(
        filename=name,
        kind=resolved_kind,
        bytes=int(reopened.get("bytes") or size),
        sha256=str(reopened.get("sha256")),
        reopened=True,
    )


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------

class TemplateStore:
    """CRUD plus resolution for ``artifact_templates``, tenant-scoped."""

    def __init__(self, config: Mapping[str, Any] | None = None,
                 sample_root: str | Path | None = None) -> None:
        self._config = dict(config or PG_CONFIG)
        # An explicitly injected config (tests, alternate hosts) keeps working
        # exactly as passed; only the *default* config changes meaning below.
        self._config_explicit = bool(config)
        self._sample_root = Path(sample_root or constants.EVIDENCE_ROOT)

    # -- connection --------------------------------------------------------
    def _connect(self):
        """Query connection (Phase C4): runtime role + tenant GUC.

        Default config routes through ``db_config.pg_connect()`` so the
        connection uses ``PG_APP_CONFIG`` semantics (live from env) and the
        tenant GUC stamped from ``tenant_context`` (``@school_scoped`` on the
        school entry points, else the ambient middleware/worker scope).
        An explicitly injected config is connected exactly as the caller
        passed it, but the tenant GUC is stamped on it via
        ``apply_tenant_to_connection`` so an injected runtime-role config
        enforces RLS too; injecting an owner config remains the caller's
        explicit choice. This module runs no DDL, so it has no owner helper.
        """
        if self._config_explicit:
            conn = psycopg2.connect(**self._config,
                                    connect_timeout=PG_CONNECT_TIMEOUT)
            apply_tenant_to_connection(conn)
            return conn
        return pg_connect(connect_timeout=PG_CONNECT_TIMEOUT)

    # -- writes ------------------------------------------------------------
    @school_scoped
    def create(self, *, school_id: str, kind: str, name: str,
               spec_markdown: str, sample_path: str | Path | None = None,
               created_by: str = "system") -> dict[str, Any]:
        """Store a new inactive version. Version numbers only ever increase."""
        resolved_kind = _normalise_kind(kind)
        clean_name = str(name or "").strip()[:MAX_NAME_CHARS]
        if not clean_name:
            raise TemplateError("a template needs a name")
        spec_text = str(spec_markdown or "")
        if not spec_text.strip():
            raise TemplateError(
                f"spec_markdown is required for a {resolved_kind} template")
        if len(spec_text) > MAX_SPEC_CHARS:
            raise TemplateError(
                f"spec_markdown is {len(spec_text)} characters, over the "
                f"{MAX_SPEC_CHARS} character cap")
        if not str(school_id or "").strip():
            raise TemplateError("school_id is required")

        sample_filename = None
        sample_sha256 = None
        if sample_path is not None:
            check = validate_sample(resolved_kind, sample_path)
            sample_filename = check.filename
            sample_sha256 = check.sha256

        digest = spec_hash(spec_text, sample_sha256)
        stored_path: Optional[Path] = None
        if sample_path is not None and sample_filename and sample_sha256:
            # Store the accepted sample before the row so a failed copy never
            # leaves a version that claims a sample it does not have.  The path
            # is content-addressed, so a retry is idempotent.
            stored_path = sample_store_path(
                school_id, resolved_kind, sample_sha256, sample_filename,
                root=self._sample_root)
            try:
                if not stored_path.is_file():
                    stored_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(sample_path, stored_path)
            except OSError as exc:
                raise TemplateError(
                    f"{sample_filename} could not be stored: {exc}") from exc

        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Two creates for the same (school, kind) must not compute the
                # same next version and collide on the unique index.
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"template:{school_id}:{resolved_kind}",),
                )
                cur.execute(
                    """
                    INSERT INTO artifact_templates
                        (school_id, kind, name, spec_markdown, sample_filename,
                         sample_sha256, version, is_active, spec_hash, created_by)
                    SELECT %s, %s, %s, %s, %s, %s,
                           COALESCE(MAX(version), 0) + 1, FALSE, %s, %s
                      FROM artifact_templates
                     WHERE school_id = %s AND kind = %s
                    RETURNING *
                    """,
                    (str(school_id)[:64], resolved_kind, clean_name, spec_text,
                     sample_filename, sample_sha256, digest,
                     str(created_by)[:128], str(school_id)[:64], resolved_kind),
                )
                created = dict(cur.fetchone())
                created["sample_stored"] = stored_path is not None
            conn.commit()
            return _template_row(created)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @school_scoped
    def activate(self, school_id: str, kind: str,
                 version: int) -> dict[str, Any]:
        """Make one version the only active template for ``(school, kind)``."""
        resolved_kind = _normalise_kind(kind)
        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT * FROM artifact_templates
                     WHERE school_id = %s AND kind = %s AND version = %s
                     FOR UPDATE
                    """,
                    (str(school_id)[:64], resolved_kind, int(version)),
                )
                if cur.fetchone() is None:
                    raise TemplateError(
                        f"no {resolved_kind} template version {version} for "
                        "this school")
                # Deactivate first: the partial unique index allows only one
                # active row per (school, kind), so both steps share a
                # transaction and never leave two active rows visible.
                cur.execute(
                    """
                    UPDATE artifact_templates
                       SET is_active = FALSE, updated_at = NOW()
                     WHERE school_id = %s AND kind = %s AND is_active
                    """,
                    (str(school_id)[:64], resolved_kind),
                )
                cur.execute(
                    """
                    UPDATE artifact_templates
                       SET is_active = TRUE, updated_at = NOW()
                     WHERE school_id = %s AND kind = %s AND version = %s
                    RETURNING *
                    """,
                    (str(school_id)[:64], resolved_kind, int(version)),
                )
                activated = dict(cur.fetchone())
            conn.commit()
            return _template_row(activated)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @school_scoped
    def rollback(self, school_id: str, kind: str) -> dict[str, Any]:
        """Activate the version immediately before the active one."""
        resolved_kind = _normalise_kind(kind)
        active = self.active(school_id, resolved_kind)
        if active is None:
            raise TemplateError(
                f"no active {resolved_kind} template for this school")
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT version FROM artifact_templates
                     WHERE school_id = %s AND kind = %s AND version < %s
                     ORDER BY version DESC
                     LIMIT 1
                    """,
                    (str(school_id)[:64], resolved_kind,
                     int(active["version"])),
                )
                row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            raise TemplateError(
                f"version {active['version']} is the earliest "
                f"{resolved_kind} template; nothing to roll back to")
        return self.activate(school_id, resolved_kind, int(row[0]))

    @school_scoped
    def deactivate(self, school_id: str, kind: str) -> dict[str, Any]:
        """Return ``(school, kind)`` to the shipped template.

        The version rows stay readable; only the active flag is cleared, so a
        school can switch back without losing its own contract.
        """
        resolved_kind = _normalise_kind(kind)
        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    UPDATE artifact_templates
                       SET is_active = FALSE, updated_at = NOW()
                     WHERE school_id = %s AND kind = %s AND is_active
                    RETURNING *
                    """,
                    (str(school_id)[:64], resolved_kind),
                )
                row = cur.fetchone()
                if row is None:
                    raise TemplateError(
                        f"no active {resolved_kind} template for this school")
            conn.commit()
            return _template_row(dict(row))
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- reads -------------------------------------------------------------
    @school_scoped
    def list(self, school_id: str, kind: str | None = None,
             limit: int = 50) -> list[dict[str, Any]]:
        resolved_kind = _normalise_kind(kind) if kind else None
        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if resolved_kind:
                    cur.execute(
                        """
                        SELECT * FROM artifact_templates
                         WHERE school_id = %s AND kind = %s
                         ORDER BY version DESC
                         LIMIT %s
                        """,
                        (str(school_id)[:64], resolved_kind,
                         max(1, min(int(limit), 200))),
                    )
                else:
                    cur.execute(
                        """
                        SELECT * FROM artifact_templates
                         WHERE school_id = %s
                         ORDER BY kind, version DESC
                         LIMIT %s
                        """,
                        (str(school_id)[:64], max(1, min(int(limit), 200))),
                    )
                return [_template_row(dict(row)) for row in cur.fetchall()]
        finally:
            conn.close()

    @school_scoped
    def get(self, school_id: str, kind: str,
            version: int) -> Optional[dict[str, Any]]:
        resolved_kind = _normalise_kind(kind)
        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT * FROM artifact_templates
                     WHERE school_id = %s AND kind = %s AND version = %s
                    """,
                    (str(school_id)[:64], resolved_kind, int(version)),
                )
                row = cur.fetchone()
                return _template_row(dict(row)) if row else None
        finally:
            conn.close()

    @school_scoped
    def active(self, school_id: str, kind: str) -> Optional[dict[str, Any]]:
        resolved_kind = _normalise_kind(kind)
        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT * FROM artifact_templates
                     WHERE school_id = %s AND kind = %s AND is_active
                     LIMIT 1
                    """,
                    (str(school_id)[:64], resolved_kind),
                )
                row = cur.fetchone()
                return _template_row(dict(row)) if row else None
        finally:
            conn.close()

    # -- resolution and rendering -----------------------------------------
    @school_scoped
    def resolve(self, school_id: str, kind: str) -> TemplateSource:
        """The contract to render under: the active row, else the shipped file."""
        resolved_kind = _normalise_kind(kind)
        active = self.active(school_id, resolved_kind)
        if active is None:
            return artifact_service.template_source(resolved_kind)
        spec_text = str(active.get("spec_markdown") or "")
        digest = str(active.get("spec_hash") or "")
        if not digest:
            # A row written before M4 has no stored hash; derive it from the
            # same inputs so the recorded value is never invented.
            digest = spec_hash(spec_text, active.get("sample_sha256"))
        return TemplateSource(
            spec_text=spec_text,
            spec_hash=digest,
            template_id=int(active["template_id"]),
            template_version=int(active["version"]),
        )

    @school_scoped
    def render(self, kind: str, request: ArtifactRequest, out_dir: str | Path,
               *, school_id: str, now: datetime | None = None) -> ArtifactResult:
        """Render with the school's active template, falling back to shipped."""
        source = self.resolve(school_id, kind)
        return artifact_service.render(kind, request, out_dir, now,
                                       template=source)

    # -- artifact registry -------------------------------------------------
    @school_scoped
    def register_artifact(self, *, school_id: str, result: ArtifactResult,
                          created_by: str, thread_id: str | None = None,
                          run_id: str | None = None,
                          expires_at: datetime | None = None,
                          citations: tuple[str, ...] | list[str] = (),
                          as_of: str | None = None) -> dict[str, Any]:
        """Record a rendered file with the template that produced it.

        A ``thread_id`` is only accepted when that thread belongs to the same
        school: an artifact may never be attached to another tenant's thread.
        ``citations`` and ``as_of`` are the contract that was in force at
        render time; they are shown by the artifact viewer and never guessed
        from the file afterwards.
        """
        artifact_id = uuid.uuid4().hex[:24]
        clean_citations = [str(item)[:500] for item in (citations or ())
                           if str(item).strip()][:20]
        conn = self._connect()
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if thread_id:
                    cur.execute(
                        "SELECT 1 FROM chat_threads WHERE thread_id = %s "
                        "AND school_id = %s",
                        (thread_id, str(school_id)[:64]),
                    )
                    if cur.fetchone() is None:
                        raise TemplateError(
                            f"thread {thread_id} does not belong to this school")
                cur.execute(
                    """
                    INSERT INTO chat_artifacts
                        (artifact_id, school_id, thread_id, run_id, kind,
                         filename, mime_type, bytes, sha256, template_id,
                         template_version, spec_hash, citations, as_of, status,
                         expires_at, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s::jsonb, %s, 'READY', %s, %s)
                    RETURNING *
                    """,
                    (artifact_id, str(school_id)[:64], thread_id, run_id,
                     result.kind, result.filename, result.mime_type,
                     int(result.bytes), result.sha256, result.template_id,
                     result.template_version, result.spec_hash,
                     json.dumps(clean_citations), as_of,
                     expires_at, str(created_by)[:128]),
                )
                row = dict(cur.fetchone())
            conn.commit()
            for key in ("created_at", "expires_at"):
                row[key] = _iso(row.get(key))
            return row
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


__all__ = [
    "KIND_EXTENSIONS",
    "MACRO_EXTENSIONS",
    "MAX_SAMPLE_BYTES",
    "MAX_SPEC_CHARS",
    "SampleCheck",
    "TemplateError",
    "TemplateStore",
    "sample_cap",
    "sample_store_path",
    "spec_hash",
    "validate_sample",
]
