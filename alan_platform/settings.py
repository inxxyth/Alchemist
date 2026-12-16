"""Enterprise feature-flag names (ADR 0009).

No new environment/config keys are added in Phase 0.  Flags default off; a
caller may pass an explicit mapping when the routes are wired in Phase 1.
"""

from __future__ import annotations

from typing import Mapping

ENTERPRISE_TODAY_V1 = "enterprise.today.v1"
ENTERPRISE_ASK_WORK_V1 = "enterprise.ask_work.v1"
ENTERPRISE_INVESTIGATION_CANVAS_V1 = "enterprise.investigation_canvas.v1"
ENTERPRISE_SKILLS_V1 = "enterprise.skills.v1"

FEATURE_FLAG_NAMES = (
    ENTERPRISE_TODAY_V1,
    ENTERPRISE_ASK_WORK_V1,
    ENTERPRISE_INVESTIGATION_CANVAS_V1,
    ENTERPRISE_SKILLS_V1,
)

DEFAULT_FLAGS: dict[str, bool] = {name: False for name in FEATURE_FLAG_NAMES}


def flag_enabled(flags: Mapping[str, bool], name: str) -> bool:
    if name not in FEATURE_FLAG_NAMES:
        raise KeyError(f"unknown enterprise feature flag: {name}")
    return bool(flags.get(name, False))
