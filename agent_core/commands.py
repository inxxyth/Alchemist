"""Server-handled slash commands; `/create skill` drafts only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from agent_core.refusal import RefusalEnvelope, refuse
from agent_core.workspace import WorkspaceService
from alan_platform.tenancy import ActorContext
from domain_engines.skills.studio import (
    SkillDraft,
    SkillValidationReport,
    SkillStudio,
    validate_skill_draft,
)


@dataclass(frozen=True)
class CommandOutcome:
    command: str
    handled: bool
    kind: str
    draft: Optional[SkillDraft] = None
    validation: Optional[SkillValidationReport] = None
    refusal: Optional[RefusalEnvelope] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "handled": self.handled,
            "kind": self.kind,
            "draft": self.draft.to_dict() if self.draft else None,
            "validation": self.validation.to_dict() if self.validation else None,
            "refusal": self.refusal.to_dict() if self.refusal else None,
            "activated": False,
            "scheduled": False,
        }


def dispatch_slash_command(
    actor: ActorContext,
    text: str,
    *,
    workspace: WorkspaceService,
    studio: SkillStudio,
    thread_id: str,
    now: Optional[datetime] = None,
) -> CommandOutcome:
    raw = text.strip()
    if not raw.startswith("/create skill"):
        return CommandOutcome(command=raw, handled=False, kind="unknown")
    if raw != "/create skill" and not raw.startswith("/create skill "):
        return CommandOutcome(command=raw, handled=False, kind="unknown")
    name = raw[len("/create skill") :].strip()
    if not name:
        return CommandOutcome(
            command="create_skill",
            handled=True,
            kind="refused",
            refusal=refuse(
                "INSUFFICIENT_DATA",
                missing=["a skill name after /create skill"],
                next_steps=["Type /create skill <name> in the thread composer"],
            ),
        )
    try:
        thread = workspace.get_thread(actor, thread_id)
    except Exception:
        return CommandOutcome(
            command="create_skill",
            handled=True,
            kind="refused",
            refusal=refuse(
                "ACL_DENIED",
                missing=["a thread owned by your session"],
                next_steps=["Open your own thread before drafting a skill"],
            ),
        )
    if not thread.messages:
        return CommandOutcome(
            command="create_skill",
            handled=True,
            kind="refused",
            refusal=refuse(
                "INSUFFICIENT_DATA",
                missing=["at least one verified thread message to draft from"],
                next_steps=["Discuss the workflow in this thread first, then run /create skill"],
            ),
        )
    draft = studio.create_draft_from_thread(
        actor,
        thread,
        name=name,
        description=f"Draft skill for {name}",
        now=now,
    )
    validation = validate_skill_draft(draft)
    return CommandOutcome(
        command="create_skill",
        handled=True,
        kind="skill_draft",
        draft=draft,
        validation=validation,
    )
