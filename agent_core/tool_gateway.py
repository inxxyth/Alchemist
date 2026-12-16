"""Model-facing tool gateway: read or propose only, with ACL enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from agent_core.refusal import RefusalEnvelope, refuse
from alan_platform.tenancy import (
    ActorContext,
    PROTECTED_CONTEXT_KEYS,
    PrivilegeViolation,
    reject_untrusted_context,
)
from gate.action_classifier import RequestOrigin
from gate.audit import AuditLog
from gate.approvals import GateError


class GuardrailError(GateError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "GATE_BLOCKED",
        refusal: Optional[RefusalEnvelope] = None,
    ) -> None:
        super().__init__(message, code=code)
        self.refusal = refusal


class ToolRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class ToolSpec:
    name: str
    kind: str  # "read" or "propose"
    required_scopes: tuple[str, ...]
    data_classes: tuple[str, ...] = ()
    description: str = ""

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ToolRegistryError("tool name is required")
        if self.kind == "write":
            raise GuardrailError(
                "write tools are forbidden in agent_core; use read or propose",
                code="WRITE_TOOL_FORBIDDEN",
            )
        if self.kind not in ("read", "propose"):
            raise ToolRegistryError(
                f"tool kind must be 'read' or 'propose', got {self.kind!r}"
            )


@dataclass(frozen=True)
class ToolResult:
    tool_name: str
    kind: str
    actor_id: str
    group_id: str
    school_id: str
    output: Any


ToolHandler = Callable[..., Any]


class ToolGateway:
    """Single execution point for model-facing tools.

    Rejects model/client-supplied identity or tenant fields before any handler
    runs, enforces scope checks, and refuses write tools at registration.
    """

    def __init__(self, *, audit: Optional[AuditLog] = None) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, ToolHandler] = {}
        self._audit = audit

    def register(self, spec: ToolSpec, handler: ToolHandler) -> None:
        if spec.name in self._specs:
            raise ToolRegistryError(f"tool already registered: {spec.name}")
        if getattr(spec, "kind", None) == "write":
            raise GuardrailError(
                "write tools are forbidden in agent_core", code="WRITE_TOOL_FORBIDDEN"
            )
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler

    def catalogue(self) -> tuple[ToolSpec, ...]:
        return tuple(sorted(self._specs.values(), key=lambda s: s.name))

    def invoke(
        self,
        actor: ActorContext,
        tool_name: str,
        *,
        args: Optional[Mapping[str, Any]] = None,
        supplied_context: Optional[Mapping[str, Any]] = None,
        origin: RequestOrigin = RequestOrigin.HUMAN_SESSION,
    ) -> ToolResult:
        args = dict(args or {})
        if supplied_context is not None:
            reject_untrusted_context(supplied_context)
        # Model-supplied protected fields in tool arguments are rejected too.
        bad_args = sorted(k for k in args if k in PROTECTED_CONTEXT_KEYS)
        if bad_args:
            raise PrivilegeViolation(
                "protected context fields cannot be passed as tool arguments: "
                + ", ".join(bad_args)
            )
        spec = self._specs.get(tool_name)
        handler = self._handlers.get(tool_name)
        if spec is None or handler is None:
            raise ToolRegistryError(f"unknown tool: {tool_name}")
        if spec.kind == "write":
            raise GuardrailError(
                "write tool invocation blocked", code="WRITE_TOOL_FORBIDDEN"
            )
        if not all(scope in actor.scopes for scope in spec.required_scopes):
            self._log_denial(actor, tool_name, "ACL_DENIED", "missing required scope")
            envelope = refuse(
                "ACL_DENIED",
                missing=[f"the required scope for tool {spec.name}"],
                next_steps=["Ask an administrator for the required tool scope"],
            )
            raise GuardrailError(
                envelope.message, code="ACL_DENIED", refusal=envelope
            )
        if origin is RequestOrigin.UNTRUSTED_CONTENT and spec.kind == "propose":
            self._log_denial(
                actor, tool_name, "UNTRUSTED_INSTRUCTION", "untrusted content propose"
            )
            envelope = refuse(
                "UNTRUSTED_INSTRUCTION",
                missing=["a trusted human request or approved standing rule"],
                next_steps=["Ask a staff member to confirm the action in the workspace"],
            )
            raise GuardrailError(
                envelope.message, code="UNTRUSTED_INSTRUCTION", refusal=envelope
            )
        output = handler(actor, **args)
        return ToolResult(
            tool_name=spec.name,
            kind=spec.kind,
            actor_id=actor.actor_id,
            group_id=actor.group_id,
            school_id=actor.school_id,
            output=output,
        )

    def _log_denial(
        self, actor: ActorContext, tool_name: str, code: str, reason: str
    ) -> None:
        if self._audit is None:
            return
        self._audit.append(
            group_id=actor.group_id,
            school_id=actor.school_id,
            actor_id=actor.actor_id,
            event_type="tool.denied",
            subject_id=tool_name,
            payload={"code": code, "reason": reason},
        )
