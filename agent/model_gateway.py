"""Model gateway for the iterative Alan agent loop.

The gateway owns the model-facing decision protocol.  It accepts provider JSON,
normalises it into one bounded action (tool, ask, wait, refuse or finish), and
never persists private chain-of-thought.  Tool admission, tenant scope, evidence
verification and approval staging remain in :mod:`agent.runtime` and
:mod:`agent.policy`.
"""

from __future__ import annotations

import inspect
import json
import time
from dataclasses import dataclass
from typing import Any, Optional

import pii_guard
from llm_client import (
    LLM_EXTERNAL_ENV,
    LLMProtocolError,
    LLMTransportError,
    TASK_POLICY_SYNTHESIS,
    external_inference_allowed,
    extract_json_object,
)

from . import policy
from .grounding import read_domains
from .result import ResultError, normalize_final_result


class ModelGatewayError(RuntimeError):
    """The model could not produce a usable decision."""


class ModelProtocolError(ModelGatewayError):
    """The model returned malformed or contract-violating output."""


@dataclass(frozen=True)
class ModelTurn:
    decision: dict[str, Any]
    llm_calls: int


_TASK_STATUSES = frozenset({"pending", "active", "completed", "blocked", "skipped"})
_ACTION_KINDS = frozenset({"tool", "ask_user", "wait", "refuse", "finish"})


def _scrub(text: Any, limit: int = 4000, school_id: str = "",
           known_student_names: Optional[set[str]] = None) -> str:
    """Local pre-scrub for prompt assembly.

    Hard-ID-only unless a school context is supplied, in which case the school
    roster is used too. The *authoritative* scrub is the LLM client's egress
    choke; this keeps the prompt free of obvious PII before it is assembled
    and never replaces the choke.
    """
    raw = str(text or "")
    if school_id:
        safe = pii_guard.redact_for_model(
            raw, school_id,
            known_student_names=known_student_names,
        )["sanitized_text"]
    else:
        safe, _ = pii_guard.redact_free_text(raw)
    return safe.strip()[:limit]


def _compact_schema(schema: Any) -> dict[str, Any]:
    """A small JSON-Schema summary the free model can hold in context.

    Full schemas for 50+ tools were ~18k characters and pushed the always-free
    model past its working window. Names, types, enums and the required list
    are enough for a valid call; descriptions stay on the tool summary.
    """
    if not isinstance(schema, dict):
        return {}
    properties = schema.get("properties")
    compact: dict[str, Any] = {}
    if isinstance(properties, dict):
        rendered: dict[str, Any] = {}
        for name, spec in list(properties.items())[:12]:
            if not isinstance(spec, dict):
                continue
            field: dict[str, Any] = {}
            kind = spec.get("type")
            if kind:
                field["type"] = str(kind)[:24]
            options = spec.get("enum")
            if isinstance(options, list) and options:
                field["enum"] = [str(value)[:40] for value in options[:8]]
            rendered[str(name)[:60]] = field
        compact["properties"] = rendered
    required = schema.get("required")
    if isinstance(required, list) and required:
        compact["required"] = [str(value)[:60] for value in required[:12]]
    return compact


def _json_catalogue(catalogue: list[dict[str, Any]],
                    scrub: Any = _scrub) -> str:
    """Render the permission-filtered registry in a bounded compact form."""
    compact = []
    for tool in catalogue:
        compact.append({
            "name": tool.get("name"),
            "summary": scrub(tool.get("summary"), 160),
            "params": _compact_schema(tool.get("params")),
            "permission": tool.get("permission"),
            "effect": tool.get("effect"),
        })
    return json.dumps(compact, sort_keys=True, default=str)


def _evidence_refs(evidence: Any, limit: int = 6,
                   scrub: Any = _scrub) -> list[dict[str, str]]:
    """Compact, citable evidence references for the model prompt.

    The model can only write a grounded finding if it sees the identifier it
    must cite. Hiding ids behind an ``evidence_count`` made synthesis
    impossible; this exposes the id, kind and a short human summary only.
    """
    if not isinstance(evidence, list):
        return []
    refs: list[dict[str, str]] = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        identifier = item.get("id") or item.get("clause_id")
        if identifier is None:
            continue
        raw_domains = item.get("domains") or item.get("domain") or []
        if isinstance(raw_domains, str):
            raw_domains = [raw_domains]
        domains = ", ".join(
            scrub(domain, 24)
            for domain in raw_domains[:8]
            if isinstance(domain, (str, int)) and scrub(domain, 24)
        )
        ref = {
            "id": scrub(identifier, 160),
            "kind": scrub(item.get("kind") or "", 48),
            "source": scrub(item.get("source") or "", 64),
            "domains": domains,
            "summary": scrub(
                item.get("summary") or item.get("label")
                or item.get("detail") or item.get("value") or "", 200),
        }
        if not ref["id"]:
            continue
        refs.append(ref)
        if len(refs) >= limit:
            break
    return refs


def _history_text(history: list[dict[str, Any]],
                  scrub: Any = _scrub) -> str:
    lines: list[str] = []
    for item in history[-12:]:
        observation = item.get("observation") or {}
        evidence = item.get("evidence") or []
        detail = scrub(item.get("error_detail") or "", 600)
        payload = {
            "summary": observation.get("summary"),
            "observation": observation,
            # A failed tool is only actionable if the model sees why. Without
            # the reason the model repeats the same call or gives up.
            "error_detail": detail,
            "evidence": _evidence_refs(evidence, scrub=scrub),
        }
        rendered = scrub(
            json.dumps(payload, sort_keys=True, default=str), 2400)
        status = item.get("status", "?")
        tool = item.get("tool") or "-"
        error = item.get("error_code") or ""
        lines.append(
            f"step {item.get('step_no', '?')} | {tool} | {status}"
            + (f" | {error}" if error else "")
            + f" | {rendered}"
        )
    return "\n".join(lines) or "none"


def _evidence_catalogue(history: list[dict[str, Any]],
                        limit: int = 40,
                        scrub: Any = _scrub) -> list[dict[str, str]]:
    """Every distinct evidence id already available in this run/checkpoint.

    This is the citation menu for the final result. It is derived only from
    persisted observations, never from model output. The tool name and the
    step summary fill the gap when an evidence row carries no summary of its
    own, so the model can see which domain each id belongs to.
    """
    seen: dict[str, dict[str, str]] = {}
    for item in history:
        observation = item.get("observation") or {}
        tool = scrub(item.get("tool") or "", 64)
        step_summary = scrub(observation.get("summary") or "", 200)
        for ref in _evidence_refs(item.get("evidence"), limit=limit,
                                  scrub=scrub):
            if not ref.get("summary"):
                ref["summary"] = step_summary
            if tool and not ref.get("tool"):
                ref["tool"] = tool
            if ref["id"] not in seen:
                seen[ref["id"]] = ref
            if len(seen) >= limit:
                return list(seen.values())
    return list(seen.values())


def _plan_tasks(raw_plan: Any) -> Optional[list[dict[str, Any]]]:
    """Normalise either the new task plan or the legacy step plan."""
    if raw_plan is None:
        return None
    if isinstance(raw_plan, dict):
        raw_plan = raw_plan.get("tasks")
    if not isinstance(raw_plan, list):
        return []
    tasks: list[dict[str, Any]] = []
    for index, item in enumerate(raw_plan[:20], start=1):
        if not isinstance(item, dict):
            continue
        title = _scrub(
            item.get("title") or item.get("why") or item.get("tool") or
            f"Task {index}",
            240,
        )
        if not title:
            continue
        task_id = _scrub(item.get("id") or f"task-{index}", 64) or f"task-{index}"
        status = str(item.get("status") or "pending").strip().lower()
        if status not in _TASK_STATUSES:
            status = "pending"
        depends_on = item.get("depends_on") or []
        dependencies = [
            _scrub(value, 64)
            for value in depends_on[:10]
            if isinstance(value, (str, int)) and _scrub(value, 64)
        ] if isinstance(depends_on, list) else []
        tasks.append({
            "id": task_id,
            "title": title,
            "status": status,
            "depends_on": dependencies,
        })
    return tasks


def _plan_signature(tasks: list[dict[str, Any]]) -> str:
    """A revision ignores status-only changes."""
    return json.dumps(
        [
            {
                "id": task.get("id"),
                "title": task.get("title"),
                "depends_on": task.get("depends_on") or [],
            }
            for task in tasks
        ],
        sort_keys=True,
        default=str,
    )


def _normalise_plan(raw_plan: Any,
                    previous: Optional[dict[str, Any]],
                    revision_reason: str) -> tuple[list[dict[str, Any]], int, bool]:
    tasks = _plan_tasks(raw_plan)
    if tasks is None:
        if previous is None:
            raise ModelProtocolError("the first model turn must include a plan")
        tasks = list(previous.get("tasks") or [])
        return tasks, int(previous.get("version") or 1), False
    if not tasks:
        raise ModelProtocolError("the plan must contain at least one task")
    if previous is None:
        return tasks, 1, True
    old_tasks = list(previous.get("tasks") or [])
    changed = _plan_signature(tasks) != _plan_signature(old_tasks)
    version = int(previous.get("version") or 1) + (1 if changed else 0)
    if changed and not revision_reason:
        revision_reason = "The investigation changed after an observation."
    return tasks, version, changed


def _normalise_action(raw: dict[str, Any]) -> dict[str, Any]:
    action = raw.get("action")
    if action is None and raw.get("done") and raw.get("answer"):
        action = {"kind": "finish", "result": {"answer": raw.get("answer")}}
    if not isinstance(action, dict):
        raise ModelProtocolError("action must be an object")
    kind = str(action.get("kind") or "").strip().lower()
    if kind == "ask":
        kind = "ask_user"
    if kind not in _ACTION_KINDS:
        raise ModelProtocolError(
            f"action.kind must be one of {sorted(_ACTION_KINDS)}")

    if kind == "tool":
        name = _scrub(action.get("name"), 128)
        if not name:
            raise ModelProtocolError("tool action is missing a tool name")
        args = action.get("args") or {}
        if not isinstance(args, dict):
            raise ModelProtocolError("tool action args must be an object")
        return {
            "kind": "tool",
            "name": name,
            "args": args,
            "call_id": _scrub(action.get("call_id"), 128),
        }

    if kind == "ask_user":
        question = _scrub(action.get("question") or action.get("reason"), 1000)
        if not question:
            raise ModelProtocolError("ask_user requires a question")
        choices = action.get("choices") or []
        return {
            "kind": "ask_user",
            "question": question,
            "choices": [_scrub(choice, 200) for choice in choices[:6]
                        if isinstance(choice, (str, int)) and _scrub(choice, 200)],
        }

    if kind == "wait":
        reason = _scrub(action.get("reason"), 1000)
        if not reason:
            raise ModelProtocolError("wait requires a reason")
        wake_on = action.get("wake_on") or []
        return {
            "kind": "wait",
            "reason": reason,
            "wake_on": [_scrub(item, 64) for item in wake_on[:10]
                        if isinstance(item, (str, int)) and _scrub(item, 64)],
        }

    if kind == "refuse":
        code = str(action.get("code") or policy.REFUSAL_NO_EVIDENCE)
        if code not in policy.REFUSAL_CODES:
            code = policy.REFUSAL_NO_EVIDENCE
        reason = _scrub(action.get("reason") or code, 1000)
        return {"kind": "refuse", "code": code, "reason": reason}

    raw_result = action.get("result")
    if raw_result is None:
        raw_result = action
    try:
        result = normalize_final_result(raw_result)
    except ResultError as exc:
        raise ModelProtocolError(str(exc)) from exc
    return {"kind": "finish", "result": result}


class ModelGateway:
    """Normalise model output into one bounded, safely shaped decision."""

    def __init__(self, llm: Any, *, permissions: frozenset[str],
                 school_context: str = "",
                 catalogue: Optional[list[dict[str, Any]]] = None,
                 school_id: str = "") -> None:
        self.llm = llm
        self.permissions = frozenset(permissions)
        self.school_context = str(school_context or "")[:12000]
        self.catalogue = list(catalogue or [])
        # Tenant scope for roster-aware prompt scrubbing and for the LLM
        # client's egress choke. A caller without a school context keeps the
        # hard-ID-only scrub; setting this attribute later (the runtime does
        # that for school_context) is enough to upgrade it.
        self.school_id = str(school_id or "")[:64]

    def _prompt_scrubber(self) -> Any:
        """A scrub callable bound to this tenant; the roster loads once.

        The roster is loaded once per prompt (not once per field) so a turn
        with many observations does not open a connection per string. The
        returned payload never leaves the process: only the sanitized text is
        used, never the matched values.
        """
        names: Optional[set[str]] = None
        if self.school_id:
            names = pii_guard.load_known_student_names(self.school_id)

        def scrub(text: Any, limit: int = 4000) -> str:
            return _scrub(text, limit, self.school_id, names)

        return scrub

    def available(self) -> bool:
        if not external_inference_allowed():
            return False
        if not bool(getattr(self.llm, "has_api_key", False)):
            return False
        external_allowed = getattr(self.llm, "external_allowed", None)
        return external_allowed is not False

    def _system_prompt(self) -> str:
        return (
            "You are Alan, a vertical AI agent for a UAE K-12 school. "
            "You reason, plan, investigate and synthesise. Code enforces tenant "
            "scope, permissions, evidence and human approval; you never bypass "
            "them. Alan may read, explain, draft, render and propose. Alan may "
            "not execute a school-record write, send, submit or approval.\n"
            "Use the school data and loaded policy pack as the only source of "
            "school facts. Never invent a student, count, date, clause, graph "
            "path or policy requirement. Clearly separate observed facts, "
            "interpretation, recommendations and gaps. A missing source is a "
            "typed gap, not a fabricated answer.\n"
            "When you refuse, write the reason in plain English: what you "
            "could not do, what is missing or gated, and what the person can "
            "try next. Never return a bare code or a tool name.\n"
            "Return strict JSON only. Do not include private chain-of-thought. "
            "Use public_summary for a short operational progress statement."
        )

    def _user_prompt(self, goal: str, history: list[dict[str, Any]],
                     plan: Optional[dict[str, Any]],
                     error: str = "") -> str:
        scrub = self._prompt_scrubber()
        goal_text = scrub(goal, 4000)
        context = ("SCHOOL CONTEXT (orientation only; cite tool evidence):\n"
                   f"{scrub(self.school_context, 12000)}\n"
                   ) if self.school_context else ""
        plan_text = json.dumps(plan or {}, sort_keys=True, default=str)[:4000]
        schema = (
            '{"public_summary": string, '
            '"plan": {"version": int, "revision_reason": string|null, '
            '"tasks": [{"id": string, "title": string, '
            '"status": "pending"|"active"|"completed"|"blocked"|"skipped", '
            '"depends_on": [string]}]}, '
            '"action": {"kind": "tool", "name": string, "args": object, '
            '"call_id": string} | '
            '{"kind": "ask_user", "question": string, "choices": [string]} | '
            '{"kind": "wait", "reason": string, "wake_on": [string]} | '
            '{"kind": "refuse", "code": string, "reason": string} | '
            '{"kind": "finish", "result": {"completion": "complete"|"partial", '
            '"answer": string, "findings": [{"text": string, '
            '"evidence_ids": [string]}], "interpretations": [string], '
            '"recommendations": [string], "assumptions": [string], '
            '"gaps": [string], "artifact_ids": [string], '
            '"proposal_ids": [string], "follow_ups": [string]}}}'
        )
        repair = (
            f"\nREPAIR REQUIRED: {error}\n"
            "Rewrite only what the violations name. Remove any claim, domain "
            "word, number or id that is not in the EVIDENCE CATALOGUE; do not "
            "replace it with another domain this run did not read. Then return "
            "strict JSON.\n"
            if error else ""
        )
        evidence_text = scrub(
            json.dumps(_evidence_catalogue(history, scrub=scrub),
                       sort_keys=False, default=str), 12000)
        read_text = ", ".join(sorted(read_domains(history))) or "none yet"
        return (
            f"GOAL:\n{goal_text}\n\n"
            f"PERMISSIONS:\n{sorted(self.permissions)}\n\n"
            f"{context}"
            f"CURRENT PLAN:\n{plan_text}\n\n"
            f"TOOL CATALOGUE (permission-filtered):\n"
            f"{_json_catalogue(self.catalogue, scrub)}\n\n"
            f"OBSERVATIONS:\n{_history_text(history, scrub)}\n\n"
            f"EVIDENCE CATALOGUE (exact ids you may cite):\n"
            f"{evidence_text or 'none yet'}\n\n"
            f"DOMAINS WITH EVIDENCE: {read_text}\n\n"
            "RULES:\n"
            "- Ask for exactly one tool action at a time; wait for its result.\n"
            "- Use a real catalogue tool name and valid arguments.\n"
            "- After an observation, decide whether to continue, revise the "
            "plan or finish. A cross-domain goal needs multiple sources.\n"
            "- OBSERVATIONS include resumed checkpoints. If the same tool and "
            "arguments already appear, do not repeat them; use their evidence, "
            "choose a different source, or finish.\n"
            "- Every findings[].evidence_ids entry must be an id copied exactly "
            "from the EVIDENCE CATALOGUE. Never invent or paraphrase an id. "
            "The `domains` column is the only domain coverage this run has; "
            "do not write a finding about a domain absent from that column.\n"
            "- A finding states only what its cited evidence directly shows. "
            "Findings are facts only: put operational actions (notify, "
            "contact, brief, engage) in recommendations and missing sources in "
            "gaps. Never write a finding that names a domain without citing "
            "that domain's evidence.\n"
            "- One finding is one claim from one source. Never write a "
            "summary finding that combines counts, dates or domains from "
            "several sources; put the overview in the answer instead.\n"
            "- Keep the plan task statuses current on every turn: completed for "
            "finished tasks, active for the task you are working on, and pending "
            "for later tasks. Do not leave every task pending until the final "
            "answer.\n"
            "- Never mention approvals or a would-be approval count inside a "
            "finding. If sending or staging would need human approval, say so "
            "in recommendations; a read or preview creates no approval.\n"
            "- Do not put a date, ISO timestamp or 'as of' phrase inside a "
            "finding. Findings are school facts; the answer may carry the "
            "run's provenance date. Plan/task counts are never school facts.\n"
            "- When the evidence catalogue already supports the answer, finish. "
            "A grounded partial answer is better than exhausting the budget.\n"
            "- A tool error or empty source is an observation: try another "
            "source or explain the gap; do not repeat identical arguments.\n"
            "- Before asking for a missing name, id, date or period, check "
            "whether a read tool can resolve it from school data; ask only "
            "when no executed read can.\n"
            "- Write every count as a digit (2, not two) so it can be matched "
            "to tool evidence. Never add, subtract, average or otherwise "
            "derive a number; quote the exact value a tool returned. If two "
            "counts are needed, state both.\n"
            "- Use a domain word (attendance, clinic, grading, staff, family, "
            "approvals, policy, roster, sen) only for a domain in DOMAINS "
            "WITH EVIDENCE. A coverage or timetable result is not evidence of "
            "attendance. To note an unread source, put it in gaps without "
            "asserting a fact about it.\n"
            "- Never quote a date or clock time from a failed tool call. If "
            "you retried with a different window, use the successful tool's "
            "dates or say 'all recorded attendance'. Do not recite curfew "
            "clock times (20:00, 07:00); say the release is held until the "
            "next allowed window.\n"
            "- Write a policy clause as 'clause 8', never as a bare number. "
            "Never list student ids, id ranges or percentages you computed; "
            "quote an aggregate the tool returned.\n"
            "- A preview, read or draft tool creates no approval. Never state "
            "an approval or recipient count unless the executed tool returned "
            "it, and never call a preview an approval.\n"
            "- Ask one material clarifying question only when the missing "
            "scope makes the answer unsafe or impossible and no read can "
            "resolve it. Do not ask for a conventional default: 'last month' "
            "means the last 30 days, 'this week' means the current Monday-to-"
            "today window, and a named grade or cohort is the scope. Never ask "
            "for a recipient list, count, grade list or date a roster/calendar "
            "read can resolve; run the read. When a reasonable assumption "
            "exists, proceed and state it in assumptions.\n"
            "- A request with no usable scope is genuinely ambiguous: 'Show me "
            "the report.' or 'How many students?' with no report type, grade "
            "or cohort needs one short question before any tool.\n"
            "- If a read tool refuses because the requested window is empty, "
            "use its recovery hint once with the suggested arguments (for "
            "example omit since/until) before concluding a gap.\n"
            "- Never count sources, domains, tools or plan steps in the "
            "answer ('three sources'); name them instead. Plan counts are not "
            "school facts.\n"
            "- Finish only when the answer is supported by executed tools. "
            "Every school fact, number and policy clause must be grounded.\n"
            "- If the user asks for a brief, report, pack, deck or document, "
            "render the matching artifact.* tool from this run's evidence "
            "before finishing, and cite its artifact id.\n"
            "- If the user requests a send or school-record change, prepare an "
            "admissible proposal through an existing propose tool; never send "
            "or execute it. After a propose tool succeeds, continue: the handoff "
            "is recorded, so finish with the exact approval id from its "
            "observation and never call the same proposal twice.\n"
            "- When the goal asks for a document, spreadsheet, deck or report, "
            "render it with artifact.docx, artifact.xlsx, artifact.pptx or "
            "artifact.pdf after the evidence exists. The renderer uses this "
            "run's persisted evidence; do not supply rows, numbers or clauses. "
            "Put the exact artifact id from the tool result into artifact_ids.\n"
            "- Only reference artifact and proposal ids that this run actually "
            "returned. An invented id is a grounding failure.\n"
            "- Do not use wait in this compatibility loop; use ask_user when "
            "waiting for a human decision.\n"
            f"{repair}"
            f"\nReturn strict JSON with this schema:\n{schema}\n"
        )

    @staticmethod
    def _supports_kwarg(fn: Any, name: str) -> bool:
        try:
            signature = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        return (
            name in signature.parameters
            or any(param.kind == inspect.Parameter.VAR_KEYWORD
                   for param in signature.parameters.values())
        )

    @staticmethod
    def _tag_calls(exc: ModelGatewayError, calls: int) -> ModelGatewayError:
        setattr(exc, "llm_calls", max(1, int(calls)))
        return exc

    def _call(self, prompt: str, *, timeout: Optional[float],
              allow_fenced: bool) -> dict[str, Any]:
        if not self.available():
            raise ModelGatewayError(
                f"No agent model is available; set a provider or use the "
                f"deterministic path ({LLM_EXTERNAL_ENV})")
        if timeout is not None and float(timeout) <= 0:
            raise ModelGatewayError(
                "model decision deadline elapsed before the provider call")

        system = self._system_prompt()
        chat = getattr(self.llm, "chat", None)
        nego = {}
        if callable(chat):
            try:
                if (timeout is not None
                        and self._supports_kwarg(chat, "timeout")):
                    nego["timeout"] = max(0.001, float(timeout))
                model_for_task = getattr(self.llm, "model_for_task", None)
                if callable(model_for_task) and self._supports_kwarg(
                        chat, "model"):
                    nego["model"] = model_for_task(TASK_POLICY_SYNTHESIS)
                if self.school_id and self._supports_kwarg(chat, "school_id"):
                    nego["school_id"] = self.school_id
                result = chat(system, prompt, **nego)
            except LLMProtocolError as exc:
                raise ModelProtocolError(str(exc)) from exc
            except LLMTransportError as exc:
                raise ModelGatewayError(str(exc)) from exc
            except Exception as exc:
                raise ModelGatewayError(str(exc)) from exc
            envelope = result if isinstance(result, dict) else {}
            content = envelope.get("content")
            if not isinstance(content, str):
                content = "" if content is None else str(content)
            if not content.strip():
                finish = envelope.get("finish_reason")
                raise ModelProtocolError(
                    "model returned no visible decision"
                    + (f" (finish_reason={finish})" if finish else ""))
            try:
                parsed = json.loads(content)
            except (TypeError, ValueError):
                parsed = extract_json_object(content) if allow_fenced else None
            if not isinstance(parsed, dict):
                raise ModelProtocolError(
                    "model response was not a valid JSON object")
        else:
            # Compatibility for constrained test doubles and older providers.
            kwargs: dict[str, Any] = {
                "required_keys": ("public_summary", "plan", "action"),
                "fallback_fn": lambda: {},
                "task_tier": TASK_POLICY_SYNTHESIS,
                "raise_on_error": True,
                "allow_fallback_model": False,
            }
            method = getattr(self.llm, "chat_json", None)
            if not callable(method):
                raise ModelGatewayError("provider exposes neither chat nor chat_json")
            if (timeout is not None
                    and self._supports_kwarg(method, "timeout")):
                kwargs["timeout"] = max(0.001, float(timeout))
            if self.school_id and self._supports_kwarg(method, "school_id"):
                kwargs["school_id"] = self.school_id
            try:
                parsed = method(system, prompt, **kwargs)
            except LLMProtocolError as exc:
                raise ModelProtocolError(str(exc)) from exc
            except LLMTransportError as exc:
                raise ModelGatewayError(str(exc)) from exc
            except Exception as exc:
                raise ModelGatewayError(str(exc)) from exc
        required = ("public_summary", "plan", "action")
        if (not isinstance(parsed, dict) or not parsed
                or any(key not in parsed for key in required)):
            raise ModelProtocolError(
                "model response did not contain the required decision keys")
        return parsed

    def decide(self, *, goal: str, history: list[dict[str, Any]],
               plan: Optional[dict[str, Any]],
               timeout: Optional[float] = None,
               repair: str = "") -> ModelTurn:
        """Call the model and make at most one schema-repair turn."""
        deadline = None
        if timeout is not None:
            try:
                budget = float(timeout)
            except (TypeError, ValueError) as exc:
                raise ModelGatewayError("timeout must be numeric") from exc
            if budget <= 0:
                raise ModelGatewayError(
                    "model decision deadline elapsed before the provider call")
            deadline = time.monotonic() + budget

        def remaining() -> Optional[float]:
            if deadline is None:
                return None
            return max(0.0, deadline - time.monotonic())

        repair_hint = _scrub(repair, 1500)
        prompt = self._user_prompt(goal, history, plan, error=repair_hint)
        repair_reason = ""
        try:
            raw = self._call(
                prompt, timeout=remaining(), allow_fenced=False)
        except ModelProtocolError as exc:
            repair_reason = _scrub(str(exc), 500)
        except ModelGatewayError as exc:
            self._tag_calls(exc, 1)
            raise
        else:
            try:
                return self._normalise(raw, plan)
            except ModelProtocolError as exc:
                repair_reason = _scrub(str(exc), 500)

        left = remaining()
        if left is not None and left <= 0:
            raise self._tag_calls(ModelGatewayError(
                "model decision deadline elapsed before schema repair"), 1)
        combined = "; ".join(
            part for part in (repair_hint, repair_reason) if part)
        repair_prompt = self._user_prompt(
            goal, history, plan, error=combined)
        try:
            raw = self._call(
                repair_prompt, timeout=left, allow_fenced=True)
            return self._normalise(raw, plan, llm_calls=2)
        except ModelGatewayError as exc:
            self._tag_calls(exc, 2)
            raise

    def _normalise(self, raw: dict[str, Any],
                   previous_plan: Optional[dict[str, Any]],
                   llm_calls: int = 1) -> ModelTurn:
        public_summary = _scrub(
            raw.get("public_summary") or raw.get("summary") or "Working.", 500)
        if not public_summary:
            public_summary = "Working."
        raw_plan = raw.get("plan")
        raw_reason = _scrub(
            (raw_plan or {}).get("revision_reason")
            if isinstance(raw_plan, dict) else "", 500)
        tasks, version, changed = _normalise_plan(
            raw_plan, previous_plan, raw_reason)
        action = _normalise_action(raw)
        decision = {
            "public_summary": public_summary,
            "plan": {
                "version": version,
                "revision_reason": raw_reason if changed else "",
                "tasks": tasks,
            },
            "plan_changed": changed,
            "action": action,
        }
        return ModelTurn(decision=decision, llm_calls=llm_calls)


__all__ = [
    "ModelGateway",
    "ModelGatewayError",
    "ModelProtocolError",
    "ModelTurn",
]
