#!/usr/bin/env python3
"""Provision one school tenant (Wave O — docs/PROD-READINESS-PLAN.md §4).

Creates (idempotently):

* the ``schools`` registry row (timezone, policy pack, sandbox flag);
* the Principal and IT Admin ``role_assignments`` — the API cannot bootstrap
  its own first principal, so this CLI writes the rows directly, with roles
  resolved through :func:`auth_gibbon.canonical_role` (never stored as
  hardcoded literals);
* a fresh per-tenant API key, printed **once**.  The key is never stored by
  this script and cannot be retrieved later: re-running prints
  ``existing key not shown`` instead of regenerating it.

The script never edits any env file.  It prints the exact lines to add —
``MSOE_API_KEYS`` (``school_id:key``) and the ``MSOE_POLICY_PACK_MAP`` entry —
and they take effect only when the API process next reads its environment
(i.e. after a restart/redeploy).  ``--load-graph`` optionally runs
``build_knowledge_graph.py`` for the pack + school as a subprocess; a graph
failure is a warning only, never a provisioning failure.

Run on the host (demo Postgres is bound to 127.0.0.1:5432):

    python3 scripts/provision_school.py --name "Sunrise School" \\
        --principal-person <person-id> --it-person <person-id> --sandbox

or inside the API container after a rebuild:

    podman exec msoe_api python scripts/provision_school.py ...
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402

import audit_log  # noqa: E402
import auth_gibbon  # noqa: E402
import policy_pack  # noqa: E402
from db_config import PG_CONFIG  # noqa: E402

PG_CONNECT_TIMEOUT = 5

# Mirrors of the always-run boot DDL in main.py (_SCHOOLS_DDL / _RBAC_DDL).
# Duplicated deliberately: this CLI must provision a database the API has
# never booted against, and importing main.py would drag the whole web app
# (and its startup side effects) into an operator script.
_SCHOOLS_DDL = """
CREATE TABLE IF NOT EXISTS schools (
    school_id    VARCHAR(64)  PRIMARY KEY,
    name         VARCHAR(256) NOT NULL DEFAULT '',
    timezone     VARCHAR(64)  NOT NULL DEFAULT 'Asia/Dubai',
    policy_pack  VARCHAR(128),
    sandbox      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
"""

_ROLE_ASSIGNMENTS_DDL = """
CREATE TABLE IF NOT EXISTS role_assignments (
    person_id     VARCHAR(128) NOT NULL,
    school_id     VARCHAR(64)  NOT NULL DEFAULT 'default',
    role          VARCHAR(32)  NOT NULL,
    perm_version  INTEGER      NOT NULL DEFAULT 1,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id)
);
CREATE INDEX IF NOT EXISTS idx_role_assignments_school
    ON role_assignments (school_id, role, updated_at DESC);
"""

#: Display names fed to auth_gibbon.canonical_role.  The stored role always
#: comes from canonical_role(...) — these literals are inputs, never rows.
_PRINCIPAL_ROLE_NAME = "principal"
_IT_ROLE_NAME = "IT admin"
_NON_ASSIGNABLE_ROLES = frozenset({"service", "guest"})

_SCHOOL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_GRAPH_LOAD_TIMEOUT_S = 1800


class ProvisionError(ValueError):
    """A plain-English provisioning refusal (invalid operator input)."""


def slugify_school_id(name: str) -> str:
    """Derive a tenant-safe school_id from a display name."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower())
    slug = re.sub(r"-{2,}", "-", slug).strip("-")[:64].rstrip("-")
    if not slug:
        raise ProvisionError(
            "The school name does not contain any letters or numbers, so I "
            "cannot derive a school_id from it. Pass --school-id explicitly "
            "(letters, numbers, '-' and '_' only, up to 64 characters)."
        )
    return slug


def validate_school_id(school_id: str) -> str:
    clean = str(school_id or "").strip()
    if not _SCHOOL_ID_RE.match(clean):
        raise ProvisionError(
            f"School id '{clean}' is not valid. Use 1-64 characters: "
            "letters, numbers, '-' or '_', starting with a letter or "
            "number. Nothing was provisioned."
        )
    return clean


def validate_person(value: str, label: str) -> str:
    clean = str(value or "").strip()
    if not clean:
        raise ProvisionError(
            f"The {label} person is required. Pass the {label}'s person_id "
            "exactly as it appears in the school roster. Nothing was "
            "provisioned."
        )
    if len(clean) > 128 or any(ch.isspace() or ord(ch) < 32 for ch in clean):
        raise ProvisionError(
            f"The {label} person '{clean[:64]}' is not a usable person_id. "
            "It must be a single identifier without spaces, up to 128 "
            "characters. Nothing was provisioned."
        )
    return clean


def validate_role_name(name: str, label: str) -> str:
    """Resolve a requested role through the one canonical map, or refuse."""
    role = auth_gibbon.canonical_role(name)
    if role is None or role in _NON_ASSIGNABLE_ROLES:
        raise ProvisionError(
            f"'{str(name or '').strip()[:64]}' is not a role that can be "
            f"assigned to the {label}. Nothing was provisioned. Ask a "
            "principal which role fits this person's duties."
        )
    return role


def resolve_provisioning_roles() -> tuple[str, str]:
    """(principal_role, it_role), both validated via canonical_role."""
    return (
        validate_role_name(_PRINCIPAL_ROLE_NAME, "principal"),
        validate_role_name(_IT_ROLE_NAME, "IT admin"),
    )


def _available_pack_dirs() -> list[Path]:
    return sorted(
        {cfg.parent for cfg in ROOT.glob("*/pack.config.yml")}
    )


def resolve_policy_pack(value: Optional[str]) -> tuple[Path, str, str]:
    """Resolve (pack_dir, pack_id, env_value) for a pack directory.

    The default is the pack the deployment already runs:
    ``policy_pack.default_pack_dir()`` (``MSOE_POLICY_PACK``, else the
    shipped ``policy_vault`` — the ``msoe-uae-reference`` UAE pack).
    ``env_value`` is the ``MSOE_POLICY_PACK_MAP`` value: relative to the
    repo root when the pack lives there, absolute otherwise.
    """
    if value and str(value).strip():
        candidate = Path(str(value).strip())
        if not candidate.is_absolute():
            rooted = ROOT / candidate
            candidate = rooted if rooted.is_dir() else candidate
    else:
        candidate = policy_pack.default_pack_dir()
    if not candidate.is_dir():
        available = ", ".join(
            str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)
            for p in _available_pack_dirs()
        ) or "none found"
        raise ProvisionError(
            f"Policy pack '{value}' was not found on this machine. "
            f"Available packs: {available}. Pass --policy-pack with one of "
            "those directories. Nothing was provisioned."
        )
    try:
        pack_id = policy_pack.load_pack_config(candidate).pack_id
    except policy_pack.PackConfigError as exc:
        raise ProvisionError(
            "That policy pack is not usable: "
            f"{exc} Nothing was provisioned."
        ) from exc
    env_value = (str(candidate.relative_to(ROOT))
                 if candidate.is_relative_to(ROOT) else str(candidate))
    return candidate, pack_id, env_value


def validate_inputs(
    *,
    name: str,
    school_id: Optional[str],
    principal_person: str,
    it_person: str,
    timezone: str = "Asia/Dubai",
) -> dict[str, str]:
    """Validate every operator input before any database work starts."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ProvisionError(
            "The school name is required. Pass --name with the school's "
            "display name. Nothing was provisioned."
        )
    if len(clean_name) > 256:
        raise ProvisionError(
            "The school name is longer than 256 characters. Shorten it and "
            "try again. Nothing was provisioned."
        )
    clean_school_id = validate_school_id(
        str(school_id or "").strip() or slugify_school_id(clean_name))
    clean_principal = validate_person(principal_person, "principal")
    clean_it = validate_person(it_person, "IT admin")
    if clean_principal == clean_it:
        raise ProvisionError(
            "The principal and the IT admin are the same person, but one "
            "person can hold only one role at a school here. Name two "
            "different people (a principal and a separate IT admin) and "
            "try again. Nothing was provisioned."
        )
    clean_timezone = str(timezone or "").strip()
    if not clean_timezone or len(clean_timezone) > 64:
        raise ProvisionError(
            "The timezone must be an IANA name such as 'Asia/Dubai' "
            "(up to 64 characters). Nothing was provisioned."
        )
    principal_role, it_role = resolve_provisioning_roles()
    return {
        "name": clean_name,
        "school_id": clean_school_id,
        "principal_person": clean_principal,
        "it_person": clean_it,
        "principal_role": principal_role,
        "it_role": it_role,
        "timezone": clean_timezone,
    }


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)


def provision(
    *,
    name: str,
    school_id: Optional[str],
    principal_person: str,
    it_person: str,
    policy_pack_value: Optional[str] = None,
    sandbox: bool = False,
    timezone: str = "Asia/Dubai",
) -> dict[str, Any]:
    """Provision one school. Returns a summary dict (key only when new)."""
    cleaned = validate_inputs(
        name=name, school_id=school_id,
        principal_person=principal_person, it_person=it_person,
        timezone=timezone,
    )
    pack_dir, pack_id, pack_env_value = resolve_policy_pack(policy_pack_value)
    sid = cleaned["school_id"]

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHOOLS_DDL)
            cur.execute(_ROLE_ASSIGNMENTS_DDL)
            cur.execute("SELECT 1 FROM schools WHERE school_id = %s", (sid,))
            existed = cur.fetchone() is not None
            cur.execute(
                "INSERT INTO schools "
                "(school_id, name, timezone, policy_pack, sandbox) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (school_id) DO UPDATE SET "
                "name = EXCLUDED.name, timezone = EXCLUDED.timezone, "
                "policy_pack = EXCLUDED.policy_pack, "
                "sandbox = EXCLUDED.sandbox, updated_at = NOW()",
                (sid, cleaned["name"], cleaned["timezone"], pack_id,
                 bool(sandbox)),
            )
            for person, role in (
                (cleaned["principal_person"], cleaned["principal_role"]),
                (cleaned["it_person"], cleaned["it_role"]),
            ):
                cur.execute(
                    "INSERT INTO role_assignments "
                    "(person_id, school_id, role, perm_version, updated_at) "
                    "VALUES (%s, %s, %s, %s, NOW()) "
                    "ON CONFLICT (school_id, person_id) DO UPDATE SET "
                    "role = EXCLUDED.role, "
                    "perm_version = CASE "
                    "WHEN role_assignments.role <> EXCLUDED.role "
                    "THEN role_assignments.perm_version + 1 "
                    "ELSE role_assignments.perm_version END, "
                    "updated_at = NOW()",
                    (person, sid, role,
                     auth_gibbon.DEFAULT_PERM_VERSION),
                )
        conn.commit()
    finally:
        conn.close()

    # A re-run never regenerates (or reveals) a key: the first key was
    # printed once to the operator and is deliberately not stored anywhere
    # this script can read back.
    api_key = None if existed else secrets.token_urlsafe(32)
    audit_log.record(
        audit_log.EVENT_AUTH,
        action="provision_school",
        outcome="school_reprovisioned" if existed else "school_provisioned",
        actor="provision_school",
        school_id=sid,
        detail={
            "name": cleaned["name"],
            "timezone": cleaned["timezone"],
            "policy_pack": pack_id,
            "sandbox": bool(sandbox),
            "principal_person": cleaned["principal_person"],
            "principal_role": cleaned["principal_role"],
            "it_person": cleaned["it_person"],
            "it_role": cleaned["it_role"],
            "key_generated": api_key is not None,
        },
    )
    return {
        "school_id": sid,
        "name": cleaned["name"],
        "timezone": cleaned["timezone"],
        "policy_pack": pack_id,
        "policy_pack_dir": str(pack_dir),
        "policy_pack_env_value": pack_env_value,
        "sandbox": bool(sandbox),
        "principal_person": cleaned["principal_person"],
        "principal_role": cleaned["principal_role"],
        "it_person": cleaned["it_person"],
        "it_role": cleaned["it_role"],
        "existed": existed,
        "api_key": api_key,
    }


def load_graph(pack_dir: Path, school_id: str) -> bool:
    """Best-effort Neo4j pack load. Warn-only: returns False on any failure."""
    command = [
        sys.executable, str(ROOT / "build_knowledge_graph.py"),
        "--pack", str(pack_dir), "--school-id", school_id,
    ]
    print("\nLoading the policy-pack knowledge graph (Neo4j)...")
    try:
        completed = subprocess.run(
            command, cwd=str(ROOT), timeout=_GRAPH_LOAD_TIMEOUT_S,
            check=False,
        )
    except Exception as exc:  # operator warning, never a provision failure
        print(
            f"WARNING: the knowledge-graph load could not be started "
            f"({type(exc).__name__}: {exc}). The school is provisioned; "
            f"rerun manually with: {' '.join(command)}",
            file=sys.stderr,
        )
        return False
    if completed.returncode != 0:
        print(
            f"WARNING: the knowledge-graph load exited {completed.returncode}. "
            f"The school is provisioned; rerun manually with: "
            f"{' '.join(command)}",
            file=sys.stderr,
        )
        return False
    return True


def _print_summary(result: dict[str, Any]) -> None:
    sid = result["school_id"]
    verb = "already existed and was updated" if result["existed"] \
        else "provisioned"
    print(f"School {verb}: {result['name']} ({sid})")
    print(f"Sandbox mode: {'on' if result['sandbox'] else 'off'}")
    print(f"Timezone: {result['timezone']}")
    print(f"Policy pack: {result['policy_pack']} "
          f"({result['policy_pack_env_value']})")
    print(f"Principal: {result['principal_person']} "
          f"({result['principal_role']})")
    print(f"IT admin: {result['it_person']} ({result['it_role']})")
    if result["api_key"]:
        pack_map = json.dumps({sid: result["policy_pack_env_value"]})
        print("\nAPI key (shown once — copy it now; it cannot be shown "
              "again):")
        print(f"MSOE_API_KEYS={sid}:{result['api_key']}")
        print("MSOE_POLICY_PACK_MAP entry to add:")
        print(f"MSOE_POLICY_PACK_MAP={pack_map}")
        print("\nAdd these to the API environment (append the key to any "
              "existing MSOE_API_KEYS value, and merge the pack entry into "
              "any existing MSOE_POLICY_PACK_MAP JSON). This script does "
              "not edit env files.")
    else:
        print("\nThis school already exists, so no new API key was "
              "generated: existing key not shown. Keys are printed once at "
              "first provisioning and are never stored by this script.")
    print("Restart/redeploy the API after adding the env lines: API keys "
          "and the policy-pack map are read at process start, so the new "
          "school is not live until then.")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--school-id", default=None,
                        help="tenant id (default: slug derived from --name)")
    parser.add_argument("--name", required=True,
                        help="school display name")
    parser.add_argument("--principal-person", required=True,
                        help="person_id of the school principal")
    parser.add_argument("--it-person", required=True,
                        help="person_id of the school IT admin "
                             "(a different person from the principal)")
    parser.add_argument("--policy-pack", default=None,
                        help="policy pack directory (default: the pack "
                             "MSOE_POLICY_PACK resolves to — the shipped "
                             "policy_vault UAE reference pack)")
    parser.add_argument("--sandbox", action=argparse.BooleanOptionalAction,
                        default=False,
                        help="provision with sandbox mode on "
                             "(--no-sandbox turns it off)")
    parser.add_argument("--timezone", default="Asia/Dubai",
                        help="school timezone (default: Asia/Dubai)")
    parser.add_argument("--load-graph", action="store_true",
                        help="also run build_knowledge_graph.py for this "
                             "pack + school (best effort; warn-only)")
    args = parser.parse_args(argv)

    try:
        result = provision(
            name=args.name,
            school_id=args.school_id,
            principal_person=args.principal_person,
            it_person=args.it_person,
            policy_pack_value=args.policy_pack,
            sandbox=bool(args.sandbox),
            timezone=args.timezone,
        )
    except ProvisionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except psycopg2.OperationalError as exc:
        print(
            "Error: I could not reach the school database, so nothing was "
            f"provisioned ({type(exc).__name__}). Check that PostgreSQL is "
            "running and PG* / DATABASE_URL point at it, then try again.",
            file=sys.stderr,
        )
        return 1
    except psycopg2.Error as exc:
        print(
            "Error: the school database refused the provisioning writes, so "
            f"nothing was saved ({type(exc).__name__}). Fix the database "
            "problem and try again.",
            file=sys.stderr,
        )
        return 1

    _print_summary(result)
    if args.load_graph:
        load_graph(Path(result["policy_pack_dir"]), result["school_id"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
