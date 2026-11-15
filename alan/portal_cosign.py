"""M8 — portal co-sign readiness for Alan (Day 7).

The sinker already knows how to resolve a portal form, read every field back
and refuse on drift.  This module exposes that **existing** prepare/readback
path as a read-only, field-by-field matrix for the plugin:

* one row per target field: canonical name, expected selector, whether it was
  found, a hash of the verified value (never the value itself), row status;
* ``verified / total`` and an overall ``OK`` or ``REFUSED``;
* on drift, ``REFUSED`` + ``PORTAL_SCHEMA_MISMATCH`` naming the selector that
  moved, plus one audit row for the decision.

It never fills, submits, exports a pack or touches an approval/outbox row, and
it carries no cookie, credential or raw field value.  The selector profile is
``PORTAL_SELECTOR_MAPS`` — there is no second map.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Optional

import audit_log

from integrations.dom_sinker.mapper import (
    DEMO_DRIFTS,
    PORTAL_SELECTOR_MAPS,
    PORTAL_TARGETS,
    apply_demo_drift,
    default_portal_html,
    preview_form_fields,
)

from . import evidence
from .constants import EVENT_CHAT

REFUSAL_CODE = "PORTAL_SCHEMA_MISMATCH"
DEFAULT_PORTAL = "adek_esis"

#: Synthetic values only.  A readiness probe must never carry a real student
#: identifier, name, mark or credential; the hash in the payload is of these.
_SYNTHETIC_VALUES: dict[str, Any] = {
    "student_id": "SYN-0001",
    "source_student_id": "SYN-0001",
    "attendance_date": "2026-09-11",
    "status": "present",
    "minutes_present": 0,
    "grade_level": 7,
    "course_code": "PHY-9",
    "raw_score": 18,
    "max_score": 20,
    "notes": "Synthetic readiness probe.",
    "sen_category": "SEN-2",
    "iep_status": "ACTIVE",
    "individual_assistant_hours": 12,
    "accommodations": "Synthetic accommodation.",
    "tier": 2,
    "pastoral_note": "Synthetic pastoral note.",
}


def _synthetic_payload(portal_target: str) -> dict[str, Any]:
    """One synthetic value per canonical field the portal profile supports."""
    profile = PORTAL_SELECTOR_MAPS[portal_target]
    return {
        key: _SYNTHETIC_VALUES.get(key, "SYN-0001")
        for key in profile
    }


def _value_hash(value: Any) -> str:
    text = str(value if value is not None else "")
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _expected_selector(portal_target: str, key: str) -> str:
    profile = PORTAL_SELECTOR_MAPS.get(portal_target, {}).get(key) or {}
    selectors = profile.get("selectors") or []
    return str(selectors[0]) if selectors else ""


def readiness(
    school_id: str = "default",
    *,
    portal_target: str = DEFAULT_PORTAL,
    drift: Optional[str] = None,
    actor: str = "",
    now_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """The co-sign matrix for the reviewed snapshot, or a named drift refusal."""
    sid = str(school_id or "default")[:64]
    target = str(portal_target or DEFAULT_PORTAL).strip().lower()
    if target not in PORTAL_SELECTOR_MAPS:
        raise ValueError(
            f"unknown portal_target '{portal_target}' "
            f"(known: {list(PORTAL_TARGETS)})"
        )
    if drift not in (None, "") and drift not in DEMO_DRIFTS:
        raise ValueError(
            f"unknown drift '{drift}' (known: {list(DEMO_DRIFTS)})"
        )

    now = now_utc or datetime.now(timezone.utc)
    as_of = now.isoformat()
    snapshot = "reviewed-fixture"
    html = default_portal_html(target)
    if drift:
        html = apply_demo_drift(html, drift)
        snapshot = f"demo-drift:{drift}"

    payload = _synthetic_payload(target)
    preview = preview_form_fields(html, target, payload)
    by_key = {str(field.get("key")): field for field in preview["fields"]}

    rows: list[dict[str, Any]] = []
    for key in payload:
        expected_selector = _expected_selector(target, key)
        field = by_key.get(key)
        if field is None:
            rows.append({
                "field": key,
                "expected_selector": expected_selector,
                "selector": expected_selector,
                "found": False,
                "value_sha256": None,
                "observed_sha256": None,
                "status": "MISSING",
            })
            continue
        verified = bool(field.get("would_match"))
        rows.append({
            "field": key,
            "expected_selector": expected_selector,
            "selector": str(field.get("selector") or expected_selector),
            "found": True,
            "value_sha256": _value_hash(field.get("expected")) if verified else None,
            "observed_sha256": (None if verified
                                else _value_hash(field.get("observed"))),
            "status": "VERIFIED" if verified else "MISMATCH",
        })

    verified_count = sum(1 for row in rows if row["status"] == "VERIFIED")
    total = len(rows)
    drifted = [row for row in rows if row["status"] != "VERIFIED"]
    ok = total > 0 and verified_count == total
    drifted_selectors = list(dict.fromkeys(
        str(row["selector"] or row["expected_selector"]) for row in drifted
    ))

    result: dict[str, Any] = {
        "status": "OK" if ok else "REFUSED",
        "school_id": sid,
        "as_of": as_of,
        "timezone": "Asia/Dubai",
        "portal_target": target,
        "profile_version": preview["profile_version"],
        "snapshot": snapshot,
        "verified": verified_count,
        "total": total,
        "rows": rows,
        "drifted_selectors": drifted_selectors,
        "save_clicked": False,
        "submit_clicked": False,
        "export_pack": False,
        "credentials_included": False,
        "evidence": {
            "source": f"fixtures/portals/{target}.html",
            "as_of": as_of,
            "query_hash": evidence.query_hash(
                "portal.cosign.readiness",
                {"portal": target, "snapshot": snapshot},
            ),
            "row_count": total,
        },
        "alan_can_write": False,
    }
    if not ok:
        result["refusal_code"] = REFUSAL_CODE
        result["refusal"] = {
            "code": REFUSAL_CODE,
            "message": (
                "The portal snapshot no longer matches the reviewed selector "
                "profile; no fill, submit or export pack is allowed."
            ),
            "selectors": drifted_selectors,
        }
        audit_log.record(
            EVENT_CHAT,
            action="portal.cosign.readiness",
            outcome="REFUSED",
            actor=str(actor or sid),
            school_id=sid,
            detail={
                "portal_target": target,
                "refusal_code": REFUSAL_CODE,
                "drifted_selectors": drifted_selectors,
                "verified": verified_count,
                "total": total,
                "snapshot": snapshot,
                "submit_clicked": False,
            },
        )
    return result


__all__ = ["DEFAULT_PORTAL", "REFUSAL_CODE", "readiness"]
