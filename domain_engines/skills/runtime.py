"""Skill runtime helpers shared by Ask and Work agents."""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.tenancy import ActorContext

AUTONOMY_ORDER = ("L0", "L1", "L2", "L3", "L4", "L5")


def active_skill_guard(skill: Any, actor: ActorContext) -> Optional[RefusalEnvelope]:
    if skill is None:
        return None
    group_id = getattr(skill, "group_id", None)
    school_id = getattr(skill, "school_id", None)
    if group_id != actor.group_id or school_id != actor.school_id:
        return refuse(
            "TENANT_DENIED",
            detail="That skill belongs to a different school or group.",
            next_steps=["Run /skills to see skills available to your school"],
        )
    if getattr(skill, "status", None) != "active":
        return refuse(
            "SKILL_INVALID",
            detail=(
                "That skill is not active, so it cannot run in Ask or Work yet."
            ),
            missing=["an active skill"],
            next_steps=[
                f"Run /skill activate {getattr(skill, 'skill_id', '')} first",
            ],
        )
    return None


def skill_metadata(skill: Any) -> dict[str, Any]:
    if skill is None:
        return {}
    return {
        "skill_id": getattr(skill, "skill_id", ""),
        "name": getattr(skill, "name", ""),
        "version": getattr(skill, "version", ""),
        "category": getattr(skill, "category", ""),
        "autonomy_ceiling": getattr(skill, "autonomy_ceiling", ""),
        "required_checks": list(getattr(skill, "checks", ()) or ()),
        "approval_policy": dict(getattr(skill, "approval_policy", {}) or {}),
    }


def autonomy_allows_skill(skill: Any, autonomy_level: str) -> bool:
    if skill is None:
        return True
    ceiling = str(getattr(skill, "autonomy_ceiling", "L1"))
    if ceiling not in AUTONOMY_ORDER or autonomy_level not in AUTONOMY_ORDER:
        return False
    return AUTONOMY_ORDER.index(autonomy_level) <= AUTONOMY_ORDER.index(ceiling)


def skill_prompt_block(skill: Any) -> str:
    if skill is None:
        return ""
    lines = [
        "",
        "",
        "ACTIVE APPROVED SKILL CONTEXT",
        f"Skill id: {getattr(skill, 'skill_id', '')}",
        f"Skill name: {getattr(skill, 'name', '')}",
        f"Version: {getattr(skill, 'version', '')}",
        f"Description: {getattr(skill, 'description', '')}",
        "Follow this approved skill's procedure and checks. You still have only read and "
        "propose tools: never write, send, approve or bypass the Gate, never invent facts, "
        "and never widen permissions or autonomy beyond this skill's ceiling.",
        f"Autonomy ceiling: {getattr(skill, 'autonomy_ceiling', 'L1')}",
        f"Triggers: {', '.join(getattr(skill, 'triggers', ()) or ())}",
    ]
    steps = tuple(getattr(skill, "tool_steps", ()) or ())
    if steps:
        lines.append("Declared read/propose steps (JSON): " + json.dumps(list(steps), ensure_ascii=False)[:1200])
    checks = tuple(getattr(skill, "checks", ()) or ())
    if checks:
        lines.append("Required checks: " + ", ".join(str(c) for c in checks))
    templates = tuple(getattr(skill, "templates", ()) or ())
    if templates:
        lines.append("Preferred output template: " + " | ".join(str(t) for t in templates)[:800])
    output_schema = getattr(skill, "output_schema", {}) or {}
    if output_schema:
        lines.append("Output schema (JSON): " + json.dumps(dict(output_schema), ensure_ascii=False)[:600])
    approval = getattr(skill, "approval_policy", {}) or {}
    if approval:
        lines.append("Approval policy (JSON): " + json.dumps(dict(approval), ensure_ascii=False)[:600])
    instructions = str(getattr(skill, "skill_md", "") or "").strip()
    if instructions:
        lines.append("Skill procedure:\n" + instructions[:2200])
    return "\n".join(lines)
