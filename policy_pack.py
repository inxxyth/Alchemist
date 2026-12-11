"""Policy-pack library — shared pack format, configuration and resolution.

One source of truth for the three maps that used to be hardcoded against the
MSOE pack (gap #8 in INTEGRATION-PLAN.md §6):

  * ``DEPARTMENTS``        — regulatory departments upserted as ``:Department``
  * ``POLICY_DEPT_RULES``  — Policy title keyword → ``[:GOVERNS]`` target
  * ``RISK_POLICY_MAP``    — risk type → governing policy file + clause keyword

Those maps live in ``<pack>/pack.config.yml`` (see ``policy_vault/FORMAT.md``).
``build_knowledge_graph.py`` and ``sis_adapter.sync_students_to_graph`` both
resolve them through this module, so a client pack with different clause
headings links the same way the MSOE reference pack does — driven by config,
never by a hardcoded ``CASE risk WHEN ... THEN 'Campus Health'``.

Pack layout (see FORMAT.md for the markdown rules)::

    <pack_dir>/
        pack.config.yml          # the three maps (this module)
        *.md                     # policy documents (the pack format)
        README.md / FORMAT.md    # pack documentation — never parsed as policy

School → pack resolution order:

  1. in-process registry   ``register_school_pack(school_id, pack_dir)``
  2. env ``MSOE_POLICY_PACK_MAP``  JSON object {"school_id": "/path/to/pack"}
     (explicit per-school ops override — wins over the DB record)
  3. DB record             ``schools.policy_pack`` for the school (tenant-
     scoped read, 60s per-school cache).  The stored value is either a pack
     directory path or a ``pack_id`` from a pack's ``pack.config.yml`` (the
     provisioner stores the id, e.g. ``msoe-uae-reference``).  This step lets
     a newly provisioned school resolve its pack with no restart and no env
     edit.  Any DB error, missing table/row or unresolvable value falls
     through silently — resolution never raises into a request path.
  4. env ``MSOE_POLICY_PACK`` (default ``policy_vault``) for school_id
     ``default`` / empty
  5. otherwise ``None`` — no pack, so no clause link is created.  We never
     silently borrow another school's clauses.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import db_config
from tenant_context import tenant_scope

# ---------------------------------------------------------------------------
# Pack layout constants — documented in policy_vault/FORMAT.md
# ---------------------------------------------------------------------------

PACK_CONFIG_FILENAME = "pack.config.yml"

#: Files that live in a pack directory as author documentation but are never
#: parsed as policy documents.  Keeps the flat ``*.md`` glob honest now that
#: FORMAT.md / README.md sit beside the packs.
PACK_DOC_FILENAMES = frozenset({"README.md", "FORMAT.md"})

#: Section body retained on a ``:Standard.text_content`` (characters).
TEXT_CONTENT_LIMIT = 4000

#: Competency body retained on a ``:Competency.description`` (characters).
COMPETENCY_TEXT_LIMIT = 2000

#: ``**Document Reference:**`` is only honoured in the first N lines.
DOC_REFERENCE_WINDOW = 20

#: Patterns the pack format is defined by.  Kept here so the parser in
#: ``build_knowledge_graph.py`` and the validator cannot drift apart.  All are
#: MULTILINE so they work both per-line (validator) and over whole text
#: (parser).  The em-dash in STRAND_H3_RE is U+2014 — see FORMAT.md §2.5.
CLAUSE_H2_RE = re.compile(r"^##\s+(\d+)\.\s+(.+)$", re.MULTILINE)
STRAND_H3_RE = re.compile(r"^###\s+(Strand\s+[A-F])\s+—\s+(.+)$", re.MULTILINE)
DOC_REFERENCE_RE = re.compile(r"\*\*Document Reference:\*\*\s*(.+)")

#: Module directory — the reference pack ships beside this file, so a relative
#: ``MSOE_POLICY_PACK`` still resolves when the process runs from elsewhere.
_MODULE_DIR = Path(__file__).resolve().parent

_SCHOOL_PACKS: dict[str, Path] = {}
_CONFIG_CACHE: dict[tuple[str, int], "PackConfig"] = {}

#: ``pg_connect`` alias resolved through ``db_config`` at call time (see
#: :func:`_resolve_pg_connect`) so tests can patch either
#: ``db_config.pg_connect`` or ``policy_pack.pg_connect``.
pg_connect = db_config.pg_connect
_ORIGINAL_PG_CONNECT = db_config.pg_connect


def default_pack_dir() -> Path:
    """The pack used for school_id ``default`` (``MSOE_POLICY_PACK``)."""
    raw = Path(os.environ.get("MSOE_POLICY_PACK", "policy_vault"))
    if raw.is_absolute():
        return raw
    if (Path.cwd() / raw).is_dir():
        return Path.cwd() / raw
    return _MODULE_DIR / raw


class PackConfigError(ValueError):
    """pack.config.yml is missing, unreadable or the wrong shape."""


# ---------------------------------------------------------------------------
# Pack configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PackConfig:
    """The three maps extracted from a pack's ``pack.config.yml``."""

    pack_dir: Path
    pack_id: str
    departments: list[dict[str, str]] = field(default_factory=list)
    policy_dept_rules: list[dict[str, str]] = field(default_factory=list)
    risk_policy_map: dict[str, dict[str, str]] = field(default_factory=dict)

    # Names kept equal to the constants they replace in
    # build_knowledge_graph.py so the extraction is greppable.
    @property
    def DEPARTMENTS(self) -> list[dict[str, str]]:  # noqa: N802
        return self.departments

    @property
    def POLICY_DEPT_RULES(self) -> list[dict[str, str]]:  # noqa: N802
        return self.policy_dept_rules

    @property
    def RISK_POLICY_MAP(self) -> dict[str, dict[str, str]]:  # noqa: N802
        return self.risk_policy_map


def _require_list_of_dicts(value: Any, key: str, required: tuple[str, ...]) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise PackConfigError(f"{PACK_CONFIG_FILENAME}: '{key}' must be a list")
    for i, row in enumerate(value):
        if not isinstance(row, dict):
            raise PackConfigError(f"{PACK_CONFIG_FILENAME}: '{key}[{i}]' must be a mapping")
        for field_name in required:
            if not str(row.get(field_name, "")).strip():
                raise PackConfigError(
                    f"{PACK_CONFIG_FILENAME}: '{key}[{i}]' is missing '{field_name}'")
    return [{str(k): str(v) for k, v in row.items()} for row in value]


def load_pack_config(pack_dir: str | os.PathLike[str]) -> PackConfig:
    """Load and validate ``<pack_dir>/pack.config.yml``.

    Raises :class:`PackConfigError` when the file is missing or malformed —
    a pack without config cannot link risks to clauses, and guessing would
    reintroduce the silent fallback this module exists to remove.
    """
    pack_path = Path(pack_dir)
    cfg_file = pack_path / PACK_CONFIG_FILENAME
    if not cfg_file.is_file():
        raise PackConfigError(f"{cfg_file}: not found — a pack must ship {PACK_CONFIG_FILENAME}")

    try:
        stat_key = (str(cfg_file.resolve()), cfg_file.stat().st_mtime_ns)
    except OSError as exc:  # pragma: no cover - unreadable file
        raise PackConfigError(f"{cfg_file}: cannot stat ({exc})") from exc
    cached = _CONFIG_CACHE.get(stat_key)
    if cached is not None:
        return cached

    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - PyYAML is a hard dependency
        raise PackConfigError("PyYAML is required to read pack.config.yml") from exc

    try:
        raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise PackConfigError(f"{cfg_file}: invalid YAML ({exc})") from exc
    if not isinstance(raw, dict):
        raise PackConfigError(f"{PACK_CONFIG_FILENAME}: top level must be a mapping")

    departments = _require_list_of_dicts(
        raw.get("DEPARTMENTS", []), "DEPARTMENTS", ("name", "full_name", "jurisdiction"))
    dept_names = {d["name"] for d in departments}

    rules = _require_list_of_dicts(
        raw.get("POLICY_DEPT_RULES", []), "POLICY_DEPT_RULES", ("match", "dept"))
    for i, rule in enumerate(rules):
        if rule["dept"] not in dept_names:
            raise PackConfigError(
                f"{PACK_CONFIG_FILENAME}: 'POLICY_DEPT_RULES[{i}].dept' is "
                f"'{rule['dept']}' but no DEPARTMENTS entry has that name")

    risk_map_raw = raw.get("RISK_POLICY_MAP", {})
    if not isinstance(risk_map_raw, dict):
        raise PackConfigError(f"{PACK_CONFIG_FILENAME}: 'RISK_POLICY_MAP' must be a mapping")
    risk_map: dict[str, dict[str, str]] = {}
    for risk_type, entry in risk_map_raw.items():
        if not isinstance(entry, dict):
            raise PackConfigError(
                f"{PACK_CONFIG_FILENAME}: 'RISK_POLICY_MAP.{risk_type}' must be a mapping")
        missing = [k for k in ("policy_file", "clause_keyword")
                   if not str(entry.get(k, "")).strip()]
        if missing:
            raise PackConfigError(
                f"{PACK_CONFIG_FILENAME}: 'RISK_POLICY_MAP.{risk_type}' is missing "
                f"{', '.join(missing)}")
        risk_map[str(risk_type)] = {
            "policy_file": str(entry["policy_file"]).strip(),
            "clause_keyword": str(entry["clause_keyword"]).strip(),
        }

    config = PackConfig(
        pack_dir=pack_path,
        pack_id=str(raw.get("pack_id") or pack_path.name),
        departments=departments,
        policy_dept_rules=rules,
        risk_policy_map=risk_map,
    )
    _CONFIG_CACHE[stat_key] = config
    return config


# ---------------------------------------------------------------------------
# Pack documents
# ---------------------------------------------------------------------------

def iter_pack_documents(pack_dir: str | os.PathLike[str]) -> list[Path]:
    """Sorted ``<pack_dir>/*.md`` policy documents, minus pack documentation.

    Mirrors the loader's historical ``sorted(POLICY_VAULT.glob('*.md'))``
    (flat, sorted) — README.md and FORMAT.md are excluded because they are
    pack documentation, not policy documents.
    """
    pack_path = Path(pack_dir)
    return sorted(
        p for p in pack_path.glob("*.md")
        if p.is_file() and p.name not in PACK_DOC_FILENAMES
    )


def pack_content_hash(path: str | os.PathLike[str]) -> str:
    """sha256 of the document bytes — the pack revision fingerprint."""
    data = Path(path).read_bytes()
    return hashlib.sha256(data).hexdigest()


def document_clause_codes(reference: str, title: str, clause_numbers: Iterable[str]) -> list[str]:
    """Standard codes exactly as the loader derives them (see FORMAT.md)."""
    base = (reference or title).strip()
    return [f"{base}§{num}" for num in clause_numbers]


#: Version cache keyed by the resolved pack plus the stat of every document.
_VERSION_CACHE: dict[tuple[Any, ...], str] = {}


def pack_version_for_dir(pack_dir: str | os.PathLike[str]) -> str | None:
    """Version of one pack directory: ``sha256:<hex>`` or ``None``."""
    pack_path = Path(pack_dir)
    try:
        documents = iter_pack_documents(pack_path)
        if not documents:
            return None
        resolved = str(pack_path.resolve())
        stat_key = tuple(
            (doc.name, doc.stat().st_mtime_ns, doc.stat().st_size)
            for doc in documents
        )
    except OSError:
        return None

    try:
        pack_id = load_pack_config(pack_path).pack_id
    except PackConfigError:
        # A pack without config can still be cited by content; its directory
        # name is the only honest identifier available.
        pack_id = pack_path.name

    cache_key = (resolved, pack_id, stat_key)
    cached = _VERSION_CACHE.get(cache_key)
    if cached is not None:
        return cached

    try:
        manifest = {
            "pack_id": pack_id,
            "documents": [
                {"name": doc.name, "sha256": pack_content_hash(doc)}
                for doc in documents
            ],
        }
    except OSError:
        return None
    digest = hashlib.sha256(
        json.dumps(manifest, sort_keys=True).encode("utf-8")
    ).hexdigest()
    version = f"sha256:{digest}"
    _VERSION_CACHE[cache_key] = version
    return version


def pack_version(school_id: str | None = None) -> str | None:
    """Version of the **loaded** pack for a school: ``sha256:<hex>`` or ``None``.

    The digest is taken over a canonical manifest of the pack id and every
    policy document's content hash.  It therefore changes when a clause is
    edited, added or removed, and it is derived from the bytes on disk at this
    process — never from a hardcoded release string (PLAN §4.5).  ``None``
    means the school has no pack, so a citation cannot claim a version.
    """
    pack_dir = pack_dir_for_school(school_id)
    return pack_version_for_dir(pack_dir) if pack_dir is not None else None


# ---------------------------------------------------------------------------
# Reviewed imports and the change log (Day 23)
# ---------------------------------------------------------------------------

PACK_CHANGELOG_FILENAME = "CHANGELOG.jsonl"


def change_log_path(pack_dir: str | os.PathLike[str]) -> Path:
    return Path(pack_dir) / PACK_CHANGELOG_FILENAME


def read_change_log(pack_dir: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Every reviewed pack change, oldest first; a corrupt line is an error."""
    path = change_log_path(pack_dir)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise PackConfigError(
                f"{path}:{number}: invalid change-log JSON ({exc})") from exc
    return rows


def _review_guard(actor: Any, review_note: Any, reviewed: bool) -> tuple[str, str]:
    clean_actor = str(actor or "").strip()
    clean_note = " ".join(str(review_note or "").split())
    if not reviewed:
        raise PackConfigError(
            "A pack change requires an explicit reviewed=True acknowledgement.")
    if not clean_actor:
        raise PackConfigError("A pack change requires a named reviewer.")
    if len(clean_note) < 10:
        raise PackConfigError(
            "A pack change requires a review note of at least 10 characters.")
    return clean_actor, clean_note


def _append_change(pack_dir: Path, entry: dict[str, Any]) -> dict[str, Any]:
    path = change_log_path(pack_dir)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return entry


def import_circular(pack_dir: str | os.PathLike[str],
                    circular_path: str | os.PathLike[str], *,
                    actor: str, review_note: str, reviewed: bool = False,
                    clauses: Iterable[str] = (),
                    school_id: str = "") -> dict[str, Any]:
    """Copy one reviewed circular into a pack and record the change.

    This is the operator path, not a runtime web fetch: the caller supplies a
    local markdown file that has already been reviewed.  The file must use the
    pack clause format (``## N. Heading``), must be a basename, and cannot
    overwrite an existing document.  The new pack version is computed from the
    bytes on disk and written to ``CHANGELOG.jsonl`` with the reviewer and note.
    """
    clean_actor, clean_note = _review_guard(actor, review_note, reviewed)
    pack_path = Path(pack_dir)
    if not pack_path.is_dir():
        raise PackConfigError(f"pack directory not found: {pack_path}")
    source = Path(circular_path)
    if not source.is_file():
        raise PackConfigError(f"circular not found: {source}")
    name = source.name
    if Path(name).name != name or not name.endswith(".md"):
        raise PackConfigError("circular must be a .md basename")
    if name in PACK_DOC_FILENAMES:
        raise PackConfigError(f"{name} is pack documentation, not policy")
    text = source.read_text(encoding="utf-8")
    if not re.search(r"^##\s+\d+\.", text, re.MULTILINE):
        raise PackConfigError(
            "circular has no '## N. Heading' clause; it cannot be cited")
    target = pack_path / name
    if target.exists():
        raise PackConfigError(f"{name} already exists in the pack; review an update")

    before = pack_version_for_dir(pack_path)
    shutil.copyfile(source, target)
    after = pack_version_for_dir(pack_path)
    entry = _append_change(pack_path, {
        "action": "import_circular",
        "actor": clean_actor,
        "review_note": clean_note,
        "reviewed": True,
        "document": name,
        "clauses": [str(item) for item in clauses],
        "pack_version_before": before,
        "pack_version_after": after,
        "at": datetime.now(timezone.utc).isoformat(),
    })
    if school_id:
        try:
            from alan import events as alan_events
            alan_events.emit_event(
                school_id=str(school_id)[:64],
                source="policy",
                event_type="policy.pack.updated",
                external_id=f"policy:{after}:{name}",
                payload={"pack_version": after, "document": name,
                         "action": "import_circular"},
            )
        except Exception:
            # The pack change is already reviewed and recorded on disk.
            pass
    return {"status": "IMPORTED", "version": after, "change": entry}


def map_risk_to_document(pack_dir: str | os.PathLike[str], risk_type: str,
                         document: str, clause_keyword: str, *,
                         actor: str, review_note: str,
                         reviewed: bool = False,
                         school_id: str = "") -> dict[str, Any]:
    """Re-point one existing risk at a reviewed document + clause keyword.

    The risk type must already exist in the pack config; a new type would be an
    invented route.  The YAML is rewritten by PyYAML, so the operator reviews
    the diff (comments in ``pack.config.yml`` are not preserved).
    """
    clean_actor, clean_note = _review_guard(actor, review_note, reviewed)
    pack_path = Path(pack_dir)
    config_path = pack_path / PACK_CONFIG_FILENAME
    cfg = load_pack_config(pack_path)
    risk_map = dict(cfg.risk_policy_map)
    if risk_type not in risk_map:
        raise PackConfigError(f"unknown risk type: {risk_type}")
    stem = Path(document).stem
    if not (pack_path / f"{stem}.md").is_file():
        raise PackConfigError(f"policy document not found: {stem}.md")
    keyword = str(clause_keyword or "").strip()
    if not keyword:
        raise PackConfigError("a clause keyword is required")
    risk_map[risk_type] = {"policy_file": stem, "clause_keyword": keyword}

    try:
        import yaml
    except ImportError as exc:  # pragma: no cover
        raise PackConfigError("PyYAML is required to edit pack.config.yml") from exc
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    data["RISK_POLICY_MAP"] = risk_map
    config_path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    entry = _append_change(pack_path, {
        "action": "map_risk",
        "actor": clean_actor,
        "review_note": clean_note,
        "reviewed": True,
        "risk_type": risk_type,
        "document": f"{stem}.md",
        "clause_keyword": keyword,
        "pack_version_before": pack_version_for_dir(pack_path),
        "pack_version_after": pack_version_for_dir(pack_path),
        "at": datetime.now(timezone.utc).isoformat(),
    })
    if school_id:
        try:
            from alan import events as alan_events
            alan_events.emit_event(
                school_id=str(school_id)[:64],
                source="policy",
                event_type="policy.pack.updated",
                external_id=f"policy-map:{risk_type}:{stem}",
                payload={
                    "pack_version": entry.get("pack_version_after"),
                    "document": f"{stem}.md",
                    "risk_type": risk_type,
                    "action": "map_risk",
                },
            )
        except Exception:
            pass
    return {"status": "MAPPED", "version": entry["pack_version_after"],
            "change": entry}


# ---------------------------------------------------------------------------
# School → pack resolution
# ---------------------------------------------------------------------------

def register_school_pack(school_id: str, pack_dir: str | os.PathLike[str]) -> Path:
    """Point a school at a pack for this process (tests / CLI runs)."""
    pack_path = Path(pack_dir)
    if not pack_path.is_dir():
        raise PackConfigError(f"pack directory not found: {pack_path}")
    _SCHOOL_PACKS[str(school_id)] = pack_path
    return pack_path


def clear_school_pack_registry() -> None:
    _SCHOOL_PACKS.clear()
    _VERSION_CACHE.clear()
    clear_db_pack_cache()


def clear_db_pack_cache() -> None:
    """Drop every cached ``schools.policy_pack`` lookup (tests / rollovers)."""
    _DB_PACK_CACHE.clear()


def _env_pack_map() -> dict[str, Path]:
    raw = os.environ.get("MSOE_POLICY_PACK_MAP", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise PackConfigError(f"MSOE_POLICY_PACK_MAP: invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise PackConfigError("MSOE_POLICY_PACK_MAP: must be a JSON object {school_id: path}")
    return {str(k): Path(str(v)) for k, v in data.items()}


# --- DB record step: schools.policy_pack (60s per-school cache) ------------
#
# The provisioner persists the pack it bound at provisioning time, so a
# school resolves its pack from PostgreSQL with no restart and no env edit.
# Successful lookups (a resolved pack, or definitively no pack for the
# school) are cached for 60s; a failed lookup is *not* cached, so a healed
# database is picked up on the very next resolution instead of after the TTL.

_DB_PACK_TTL_S = 60.0
_DB_PACK_CACHE: dict[str, tuple[float, "Path | None"]] = {}
_DB_LOOKUP_FAILED = object()  # sentinel: query failed, do not cache


def _db_pack_clock() -> float:
    """Monotonic clock for the DB-pack cache (injectable in tests)."""
    return time.monotonic()


def _resolve_pg_connect():
    """The ``pg_connect`` to use now: a ``policy_pack.pg_connect`` patch wins,
    otherwise ``db_config.pg_connect`` is read live (its own patch wins)."""
    alias = globals().get("pg_connect")
    if alias is not None and alias is not _ORIGINAL_PG_CONNECT:
        return alias
    return db_config.pg_connect


def _pack_dir_from_db_value(value: Any) -> Path | None:
    """Map a stored ``schools.policy_pack`` value to a pack directory.

    The value is either a directory path (absolute, or relative to the cwd /
    this module) or a ``pack_id`` — the provisioner stores the id read from
    ``pack.config.yml`` (e.g. ``msoe-uae-reference``).  An id is matched
    against the default pack first, then every ``*/pack.config.yml`` beside
    this module (mirroring ``scripts/provision_school._available_pack_dirs``)
    plus the fixture packs.  Unknown or unreadable values return ``None``.
    """
    raw = str(value or "").strip()
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_absolute():
        if candidate.is_dir():
            return candidate
    else:
        for base in (Path.cwd(), _MODULE_DIR):
            rooted = base / candidate
            if rooted.is_dir():
                return rooted
    # pack_id lookup: the deployment's default pack, then packs on disk.
    try:
        if load_pack_config(default_pack_dir()).pack_id == raw:
            return default_pack_dir()
    except Exception:
        pass
    patterns = ("*/pack.config.yml", "fixtures/policy_packs/*/pack.config.yml")
    seen: set[Path] = set()
    for pattern in patterns:
        for cfg_file in sorted(_MODULE_DIR.glob(pattern)):
            pack_dir = cfg_file.parent
            if pack_dir in seen:
                continue
            seen.add(pack_dir)
            try:
                if load_pack_config(pack_dir).pack_id == raw:
                    return pack_dir
            except Exception:
                continue
    return None


def _fetch_db_pack(school_id: str):
    """One tenant-scoped ``schools.policy_pack`` read.

    Returns a ``Path``/``None`` for a successful read, or the
    ``_DB_LOOKUP_FAILED`` sentinel on any error (DB down, missing table,
    ...).  Never raises: resolution must not fail a request because the
    registry is briefly unavailable.
    """
    try:
        connect = _resolve_pg_connect()
        with tenant_scope(school_id):
            conn = connect(connect_timeout=3)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT policy_pack FROM schools WHERE school_id=%s",
                        (str(school_id)[:64],),
                    )
                    row = cur.fetchone()
            finally:
                conn.close()
    except Exception:
        return _DB_LOOKUP_FAILED
    if not row:
        return None
    return _pack_dir_from_db_value(row[0])


def _db_pack_dir_for_school(school_id: str) -> Path | None:
    """Cached DB-step resolution for one school (see module order, step 3)."""
    now = _db_pack_clock()
    cached = _DB_PACK_CACHE.get(school_id)
    if cached is not None and now - cached[0] < _DB_PACK_TTL_S:
        return cached[1]
    result = _fetch_db_pack(school_id)
    if result is _DB_LOOKUP_FAILED:
        return None  # fail-safe fall-through; deliberately uncached
    _DB_PACK_CACHE[school_id] = (now, result)
    return result


def pack_dir_for_school(school_id: str | None) -> Path | None:
    """Resolve the pack directory governing ``school_id``, or ``None``.

    Order: in-process registry -> ``MSOE_POLICY_PACK_MAP`` -> DB record
    (``schools.policy_pack``, 60s cache, fail-safe) -> ``MSOE_POLICY_PACK``
    for ``default`` -> ``None``.  ``None`` means "this school has no pack" —
    callers must then leave the graph unlinked rather than borrowing another
    school's clauses.
    """
    sid = str(school_id or "default")
    if sid in _SCHOOL_PACKS:
        return _SCHOOL_PACKS[sid]
    env_map = _env_pack_map()
    if sid in env_map:
        return env_map[sid]
    # DB record before the global default: a provisioned school (including a
    # provisioned "default") resolves its bound pack without env edits.
    db_pack = _db_pack_dir_for_school(sid)
    if db_pack is not None:
        return db_pack
    if sid in ("default", ""):
        return default_pack_dir()
    return None


def risk_policy_entry(school_id: str | None, risk_type: str) -> dict[str, str] | None:
    """``{policy_file, clause_keyword}`` governing ``risk_type`` for a school.

    This is the single resolution point for the ADDRESSED_BY link.  Both
    ``build_knowledge_graph.link_risks_to_standards`` and
    ``sis_adapter.sync_students_to_graph`` call it, so a pack's clause
    headings can differ from MSOE's without the path breaking.
    """
    pack_dir = pack_dir_for_school(school_id)
    if pack_dir is None:
        return None
    try:
        config = load_pack_config(pack_dir)
    except PackConfigError:
        return None
    entry = config.risk_policy_map.get(str(risk_type))
    return dict(entry) if entry else None


def clause_keyword_for_risk(school_id: str | None, risk_type: str) -> str | None:
    entry = risk_policy_entry(school_id, risk_type)
    return entry["clause_keyword"] if entry else None


def clause_for_risk(school_id: str | None, risk_type: str) -> dict[str, Any] | None:
    """Resolve one risk type to its governing clause from the pack document.

    Single source of truth for the agent tool and the Python/SQL graph
    fallback: ``RISK_POLICY_MAP`` picks the document and a heading keyword; a
    keyword that matches nothing returns ``None`` instead of borrowing the
    first clause (the M1 no-fallback rule).
    """
    entry = risk_policy_entry(school_id, risk_type)
    pack_dir = pack_dir_for_school(school_id)
    if not entry or pack_dir is None:
        return None
    path = pack_dir / f"{entry['policy_file']}.md"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    reference_match = DOC_REFERENCE_RE.search(text)
    matches = list(CLAUSE_H2_RE.finditer(text))
    keyword = entry["clause_keyword"].casefold()
    chosen = next(
        (m for m in matches if keyword in (m.group(2) or "").casefold()), None
    )
    if chosen is None:
        return None
    next_start = next(
        (m.start() for m in matches if m.start() > chosen.start()), len(text)
    )
    body = text[chosen.end():next_start].strip()
    title = title_match.group(1).strip() if title_match else path.stem
    clause_number = chosen.group(1).strip()
    reference = (reference_match.group(1).strip()
                 if reference_match else "")
    return {
        "risk_type": risk_type,
        "source_file": path.name,
        "policy_title": title,
        "policy_reference": reference,
        "clause_number": clause_number,
        "heading": chosen.group(2).strip(),
        "text_content": body[:TEXT_CONTENT_LIMIT],
        "clause_id": f"{path.name}:{clause_number}",
        "standard_code": f"{reference or title}§{clause_number}",
    }


# ---------------------------------------------------------------------------
# The ADDRESSED_BY link — one query, used by both call sites
# ---------------------------------------------------------------------------
#
# Selection rule (FORMAT.md §3.3): among the Standards of the governing
# document, current revision only, take the lowest-numbered clause whose
# heading contains the clause_keyword; if none matches, fall back to that
# document's first clause.  ``build_knowledge_graph.link_risks_to_standards``
# and ``sis_adapter.sync_students_to_graph`` both call :func:`link_risk_to_clause`,
# so a client pack with different clause headings resolves the same way the
# MSOE reference pack does.

_ADDRESSED_BY_SELECT = """
    MATCH (rf:RiskFlag {type: $risk, school_id: $school_id})
    MATCH (s:Standard {school_id: $school_id})-[:PART_OF]->(p:Policy {school_id: $school_id})
    WHERE coalesce(p.status, 'active') = 'active'
      AND p.source_file = $policy_file + '.md'
@@WHERE_EXTRA@@
    WITH rf, s
    ORDER BY toInteger(s.clause_number) ASC
    LIMIT 1
    MERGE (rf)-[:ADDRESSED_BY]->(s)
    RETURN count(*) AS c
"""

# NOTE: plain replace, not str.format — the Cypher above is full of braces.
ADDRESSED_BY_CYPHER = _ADDRESSED_BY_SELECT.replace(
    "@@WHERE_EXTRA@@",
    "      AND toLower(s.heading) CONTAINS toLower($clause_keyword)")


def link_risk_to_clause(session: Any, risk_type: str,
                        school_id: str | None = "default") -> int:
    """MERGE the ``ADDRESSED_BY`` edge for one risk type.  Returns edge count.

    ``session`` is any object with a ``run(cypher, **params)`` returning a
    result with ``single()['c']`` — a Neo4j session.  Returns 0 (creating no
    edge) when the school has no pack or the risk is not in its
    ``RISK_POLICY_MAP``: nothing is invented.
    """
    entry = risk_policy_entry(school_id, risk_type)
    if not entry:
        return 0
    params = {
        "risk": str(risk_type),
        "school_id": str(school_id or "default"),
        "policy_file": entry["policy_file"],
        "clause_keyword": entry["clause_keyword"],
    }
    c = session.run(ADDRESSED_BY_CYPHER, **params).single()["c"]
    return int(c)
