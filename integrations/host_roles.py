"""Host role maps for the SIS families Alan ships a connector for.

PLAN §3.2 makes the **manifest** the authoritative map: a school can override
every entry in ``client.manifest.yml``.  These tables are the shipped baseline
so an iSAMS, PowerSchool or Gibbon profile starts from the host's real role
names instead of an empty map.  A manifest entry always wins.

Anything not listed here (or in the manifest) resolves to ``guest`` with
``role_source="default"`` — least privilege, never a guessed role and never
admin (PLAN §3.1, §3.4).  In particular a guidance counsellor is deliberately
**not** mapped: the school decides whether that role gets ``compliance``.
"""

from __future__ import annotations

from typing import Any, Optional

#: Gibbon role names (the host ships a role table; these are the demo's).
#: RBAC Phase A1: school IT roles resolve to ``system_admin`` (system/
#: connector/RBAC/audit only, never student content or approvals).  A Head of
#: Department keeps teacher scopes plus the Phase B department marker.
GIBBON_ROLE_MAP: dict[str, str] = {
    "gibbon_admin": "admin",
    "System Administrator": "system_admin",
    "IT Administrator": "system_admin",
    "IT Support": "system_admin",
    "Head Teacher": "principal",
    "Head of School": "principal",
    "Principal": "principal",
    "Headmaster": "headmaster",
    "Deputy Head": "vice_principal",
    "Vice Principal": "vice_principal",
    "Safeguarding Lead": "compliance",
    "Compliance Officer": "compliance",
    "Front Office": "front_office",
    "Registrar": "front_office",
    "Teacher": "teacher",
    "Head of Department": "dept_head",
    "PE Teacher": "pe_teacher",
    "School Nurse": "nurse",
    "Lead Nurse": "nurse",
}

#: iSAMS role names.
ISAMS_ROLE_MAP: dict[str, str] = {
    "Teacher": "teacher",
    "Head of Department": "dept_head",
    "Principal": "principal",
    "Headmaster": "headmaster",
    "Head of School": "principal",
    "Vice Principal": "vice_principal",
    "Deputy Head": "vice_principal",
    "School Administrator": "admin",
    "System Administrator": "system_admin",
    "IT Manager": "system_admin",
    "IT Administrator": "system_admin",
    "Registrar": "front_office",
    "Front Office": "front_office",
    "School Nurse": "nurse",
    "Nurse": "nurse",
    "Safeguarding Lead": "compliance",
    "Compliance Officer": "compliance",
    "PE Teacher": "pe_teacher",
}

#: PowerSchool role names.
POWERSCHOOL_ROLE_MAP: dict[str, str] = {
    "Teacher": "teacher",
    "Head of Department": "dept_head",
    "Principal": "principal",
    "Assistant Principal": "vice_principal",
    "Vice Principal": "vice_principal",
    "School Administrator": "admin",
    "PowerSchool Administrator": "admin",
    "System Administrator": "system_admin",
    "IT Administrator": "system_admin",
    "Registrar": "front_office",
    "Front Office": "front_office",
    "School Nurse": "nurse",
    "Nurse": "nurse",
    "PE Teacher": "pe_teacher",
    "Safeguarding Lead": "compliance",
    "Compliance Officer": "compliance",
}

HOST_ROLE_MAPS: dict[str, dict[str, str]] = {
    "gibbon": GIBBON_ROLE_MAP,
    "isams": ISAMS_ROLE_MAP,
    "powerschool": POWERSCHOOL_ROLE_MAP,
}


def merged_role_map(host_id: str, override: Optional[dict[str, Any]] = None
                    ) -> dict[str, str]:
    """Baseline map for ``host_id`` overlaid with the manifest's own entries."""
    host = str(host_id or "").strip().lower()
    merged = dict(HOST_ROLE_MAPS.get(host, {}))
    for key, value in (override or {}).items():
        merged[str(key)] = str(value)
    return merged
