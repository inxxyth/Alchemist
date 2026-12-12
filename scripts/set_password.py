#!/usr/bin/env python3
"""Set one person's password-login password (operator CLI, Phase P1).

Upserts the ``password_accounts`` row for one (school, person) with a
PBKDF2-HMAC-SHA256 hash from :mod:`auth_gibbon` — the same additive DDL the
API boot ensures (mirrored here so the script can seed a database the API
has never booted against, like scripts/provision_school.py).  The password
itself is read ONLY from the environment variable named by
``--password-env``; it is never accepted on argv (shell history / process
lists) and never printed or audited.

Password sign-in proves identity only: this script does NOT assign a role.
Run provision_school.py / POST /api/v1/rbac/assign-role for that — a
password account with no role assignment is refused at sign-in.

Examples:
    PW_OP='temporary-school-pass' python3 scripts/set_password.py \
        --person-id P-001 --password-env PW_OP
    PW_OP='...' python3 scripts/set_password.py --person-id P-001 \
        --school-id sunrise --password-env PW_OP --must-change
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import audit_log  # noqa: E402
import auth_gibbon  # noqa: E402
from db_config import pg_connect  # noqa: E402

PG_CONNECT_TIMEOUT = 5

# Mirror of the always-run boot DDL in main.py (_PASSWORD_DDL), duplicated
# deliberately for the same reason as scripts/provision_school.py.
_PASSWORD_DDL = """
CREATE TABLE IF NOT EXISTS password_accounts (
    school_id       VARCHAR(64)  NOT NULL DEFAULT 'default',
    person_id       VARCHAR(128) NOT NULL,
    password_hash   TEXT         NOT NULL,
    must_change     BOOLEAN      NOT NULL DEFAULT TRUE,
    failed_attempts INTEGER      NOT NULL DEFAULT 0,
    locked_until    TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (school_id, person_id)
);
"""


class SetPasswordError(ValueError):
    """A plain-English operator refusal (invalid input)."""


def set_password(*, person_id: str, school_id: str, password: str,
                 must_change: bool = True) -> dict:
    """Upsert one password account. Returns a summary without the password."""
    person = str(person_id or "").strip()
    school = str(school_id or "default").strip() or "default"
    if not person or len(person) > 128 or any(c.isspace() for c in person):
        raise SetPasswordError(
            "The person_id must be a single identifier of up to 128 "
            "characters, exactly as it appears in the school roster. "
            "Nothing was changed."
        )
    if len(school) > 64:
        raise SetPasswordError(
            "The school_id is longer than 64 characters. Nothing was "
            "changed; pass a shorter school_id."
        )
    if not password:
        raise SetPasswordError(
            "The password environment variable is empty. Set it (for "
            "example PW_OP='...' ) and rerun; the password is never read "
            "from the command line. Nothing was changed."
        )
    # Mirror of main.py's _PASSWORD_MIN_LENGTH.  Operator-seeded accounts
    # may deliberately be short-lived demo passwords, so this only warns.
    if len(password) < 10:
        print("Warning: this password is under 10 characters; the API "
              "endpoints require at least 10 for set/change.", file=sys.stderr)

    conn = pg_connect(owner=True, connect_timeout=PG_CONNECT_TIMEOUT)
    try:
        with conn.cursor() as cur:
            cur.execute(_PASSWORD_DDL)
            cur.execute(
                "INSERT INTO password_accounts "
                "(school_id, person_id, password_hash, must_change, "
                " failed_attempts, locked_until, updated_at) "
                "VALUES (%s, %s, %s, %s, 0, NULL, NOW()) "
                "ON CONFLICT (school_id, person_id) DO UPDATE SET "
                "password_hash = EXCLUDED.password_hash, "
                "must_change = EXCLUDED.must_change, "
                "failed_attempts = 0, locked_until = NULL, "
                "updated_at = NOW()",
                (school, person, auth_gibbon.hash_password(password),
                 bool(must_change)),
            )
        conn.commit()
    finally:
        conn.close()

    # Audited like every other credential change; person + outcome only.
    try:
        audit_log.record(
            audit_log.EVENT_AUTH,
            action="set_password_cli",
            outcome="password_set",
            actor="set_password_cli",
            school_id=school,
            detail={"person_id": person, "must_change_password": bool(must_change)},
        )
    except Exception as exc:  # audit_log.record never raises; belt & braces
        print(f"Warning: audit row could not be written ({type(exc).__name__}).",
              file=sys.stderr)
    return {
        "person_id": person,
        "school_id": school,
        "must_change_password": bool(must_change),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--person-id", required=True,
                        help="person_id exactly as in the school roster")
    parser.add_argument("--school-id", default="default",
                        help="tenant school_id (default: 'default')")
    parser.add_argument(
        "--password-env", required=True,
        help="name of the environment variable holding the password; the "
             "password is read only from there, never from argv")
    parser.add_argument(
        "--must-change", action=argparse.BooleanOptionalAction, default=True,
        help="require a password change at next sign-in (default; "
             "--no-must-change turns it off)")
    args = parser.parse_args(argv)

    password = os.environ.get(args.password_env, "")
    try:
        result = set_password(
            person_id=args.person_id,
            school_id=args.school_id,
            password=password,
            must_change=bool(args.must_change),
        )
    except SetPasswordError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(
            "Error: the password could not be saved because the school "
            f"database is unavailable ({type(exc).__name__}). Nothing was "
            "changed. Check that PostgreSQL is running and PG* / "
            "DATABASE_URL point at it, then try again.",
            file=sys.stderr,
        )
        return 1
    # Confirmation carries identifiers and the must-change flag only.
    print(
        f"Password set for {result['person_id']} at school "
        f"{result['school_id']} (must_change={result['must_change_password']}). "
        "Sign-in also needs a role assignment for this person; without one, "
        "password sign-in is refused by design."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
