"""OpenRouter / Nvidia Nemotron LLM client for MSOE.

Initialises an OpenAI-compatible chat-completions client against
``https://openrouter.ai/api/v1`` using ``OPENROUTER_API_KEY`` from the
environment. Default model is Nvidia Nemotron.

Design constraints
------------------
* **Zero-hallucination graph grounding** — every generative call is either
  (a) constrained to facts supplied in the prompt (graph paths / clauses /
  SIS rows) and post-validated, or (b) replaced by the deterministic
  ``DeterministicLLM`` formatter.
* **Fallback** — missing key, network failure, timeout, or unparseable
  model output always degrades to ``DeterministicLLM`` so the four
  institutional services stay online.
* **Secret hygiene** — the API key is never logged, printed, or embedded
  in responses. Only the env var *name* appears in code.

Call-site signatures match the previous ``MockLLM`` surface so ``main.py``
can swap implementations without rewriting service logic.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import threading
import urllib.error
import urllib.request
import uuid
from datetime import date, timedelta
from typing import Any, Callable, Optional

import pii_guard

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration (env-only secrets)
# ---------------------------------------------------------------------------

#: Provider model ids are `vendor/model`, optional `:variant`, and OpenRouter
#: also routes `~vendor/model` to the newest build. The pattern is deliberately
#: wider than the current catalogue so a new naming convention does not need a
#: code change.
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._:/@+~-]*$")

OPENROUTER_BASE_URL = os.environ.get(
    "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
)
# Env contract: OPENROUTER_API_KEY  (never hardcode a value)
OPENROUTER_API_KEY_ENV = "OPENROUTER_API_KEY"
# Free variants are the default so an unattended deploy cannot spend. A judge
# may point either variable at any other catalogue entry, including a paid one;
# spend is bounded on the provider key, not by refusing model names in code.
DEFAULT_MODEL = os.environ.get(
    "OPENROUTER_MODEL",
    "nvidia/nemotron-3.5-lightning:free",
)
FALLBACK_MODEL = os.environ.get(
    "OPENROUTER_FALLBACK_MODEL",
    "nvidia/nemotron-3.5-super-vl:free",
)

# --- provider selection (Alan Brain v2.1) ---------------------------------
# OpenRouter is the product provider: it is the catalogue judges and schools
# already know, and it serves every model behind one OpenAI-compatible
# /chat/completions endpoint. OpenCode Go stays available as a local
# development switch (`MSOE_LLM_PROVIDER=opencode-go`); both providers speak
# the same contract, so the client stays small.
LLM_PROVIDER_ENV = "MSOE_LLM_PROVIDER"
OPENCODE_GO_BASE_URL_ENV = "OPENCODE_GO_BASE_URL"
OPENCODE_GO_API_KEY_ENV = "OPENCODE_GO_API_KEY"
OPENCODE_API_KEY_ENV = "OPENCODE_API_KEY"
OPENCODE_GO_MODEL_ENV = "OPENCODE_GO_MODEL"
OPENCODE_GO_BASE_URL = os.environ.get(
    OPENCODE_GO_BASE_URL_ENV,
    "https://opencode.ai/inference/go/openai/v1",
)
OPENCODE_GO_DEFAULT_MODEL = os.environ.get(
    OPENCODE_GO_MODEL_ENV, "iceman-contributor-free")
#: The provider retired ``beam-free`` with an explicit replacement. Aliasing
#: keeps existing local env files working; it is compatibility, not policy.
OPENCODE_GO_MODEL_ALIASES: dict[str, str] = {
    "beam-free": "iceman-contributor-free",
}
#: Free fallback used only when the development provider is selected.
OPENCODE_GO_FALLBACK_MODEL = os.environ.get(
    "OPENCODE_GO_FALLBACK_MODEL", "iceman-contributor-free"
)


def validate_model_id(value: Any, env_name: str) -> str:
    """Return a usable model id, rejecting anything that cannot be one.

    There is no allowlist: the whole catalogue is selectable, so a judge can
    choose a stronger model than the default. What is checked is the *shape* of
    the id — empty strings, whitespace and control characters would otherwise
    be sent to the provider and fail mid-run with an opaque HTTP error.

    This is a format check, not a cost or capability check.
    """
    model = str(value or "").strip()
    if not model:
        raise LLMConfigError(
            f"{env_name} is empty. Set a model id from the provider catalogue, "
            "for example nvidia/nemotron-3.5-lightning:free."
        )
    if len(model) > 200 or not _MODEL_ID_RE.match(model):
        raise LLMConfigError(
            f"{env_name}={model!r} is not a valid model id. Use the provider's "
            "catalogue name, for example vendor/model or vendor/model:free."
        )
    return model


def selected_provider() -> str:
    raw = os.environ.get(LLM_PROVIDER_ENV, "openrouter").strip().lower()
    return "opencode-go" if raw in {"opencode-go", "opencode", "go"} else "openrouter"


def provider_config(provider: Optional[str] = None) -> dict[str, Any]:
    """Non-secret provider configuration. Env is read at call time."""
    name = (provider or selected_provider()).strip().lower()

    def env_model(env_name: str, default: str) -> str:
        """An unset or blank variable means "use the default", not "fail"."""
        raw = os.environ.get(env_name, "").strip()
        return validate_model_id(raw or default, env_name)

    if name == "opencode-go":
        model = env_model(OPENCODE_GO_MODEL_ENV, OPENCODE_GO_DEFAULT_MODEL)
        model = OPENCODE_GO_MODEL_ALIASES.get(model, model)
        fallback_model = env_model(
            "OPENCODE_GO_FALLBACK_MODEL", OPENCODE_GO_FALLBACK_MODEL)
        return {
            "provider": "opencode-go",
            "base_url": os.environ.get(OPENCODE_GO_BASE_URL_ENV,
                                       OPENCODE_GO_BASE_URL).rstrip("/"),
            "api_key_env": OPENCODE_GO_API_KEY_ENV,
            "fallback_api_key_env": OPENCODE_API_KEY_ENV,
            "model": model,
            "fallback_model": fallback_model,
            "free_tier": model.endswith(":free"),
            "task_models": {
                TASK_FAST_JSON: model,
                TASK_VISION_SANITY: model,
                TASK_POLICY_SYNTHESIS: model,
            },
        }
    model = env_model("OPENROUTER_MODEL", DEFAULT_MODEL)
    fallback_model = env_model("OPENROUTER_FALLBACK_MODEL", FALLBACK_MODEL)
    task_models = {
        TASK_FAST_JSON: env_model("MSOE_MODEL_FAST", MODEL_FAST_JSON),
        TASK_VISION_SANITY: env_model("MSOE_MODEL_VISION", MODEL_VISION),
        TASK_POLICY_SYNTHESIS: env_model("MSOE_MODEL_REASONING", MODEL_REASONING),
    }
    return {
        "provider": "openrouter",
        "base_url": OPENROUTER_BASE_URL.rstrip("/"),
        "api_key_env": OPENROUTER_API_KEY_ENV,
        "fallback_api_key_env": "",
        "model": model,
        "fallback_model": fallback_model,
        "free_tier": model.endswith(":free"),
        "task_models": task_models,
    }

# ---------------------------------------------------------------------------
# Workload-tiered model routing (Epic 0 / Gap: single-model client)
# ---------------------------------------------------------------------------
# The router keeps the existing DEFAULT_MODEL contract while allowing each
# workload family to use the cheapest model that satisfies its output schema:
#   FAST_JSON        high-volume classification / extraction -> Flash worker
#   VISION_SANITY    scan-triage / DOM screenshots          -> VLM
#   POLICY_SYNTHESIS multi-hop regulatory reasoning          -> reasoning model
TASK_FAST_JSON = "FAST_JSON"
TASK_VISION_SANITY = "VISION_SANITY"
TASK_POLICY_SYNTHESIS = "POLICY_SYNTHESIS"

MODEL_FAST_JSON = os.environ.get(
    "MSOE_MODEL_FAST", "deepseek/deepseek-v4.1-flash-1017"
)
MODEL_VISION = os.environ.get("MSOE_MODEL_VISION", FALLBACK_MODEL)
MODEL_REASONING = os.environ.get("MSOE_MODEL_REASONING", DEFAULT_MODEL)

_TASK_MODEL_MAP: dict[str, str] = {
    TASK_FAST_JSON: MODEL_FAST_JSON,
    TASK_VISION_SANITY: MODEL_VISION,
    TASK_POLICY_SYNTHESIS: MODEL_REASONING,
}


def resolve_model_for_task(task_tier: Optional[str] = None) -> str:
    """Return the configured model for a task tier (default: DEFAULT_MODEL).

    Unknown tiers fall back to the default model rather than raising: a typo
    in a call site must never take a service offline. No network I/O.
    """
    if not task_tier:
        return DEFAULT_MODEL
    return _TASK_MODEL_MAP.get(str(task_tier).strip().upper(), DEFAULT_MODEL)


def model_for_task(task_tier: Optional[str] = None) -> str:
    """Provider-neutral alias for :func:`resolve_model_for_task`.

    ``LLMClient.model_for_task`` is the provider-aware variant call sites
    should prefer; this module-level helper keeps the task-tier names usable
    without constructing a client (health checks, config validation).
    """
    return resolve_model_for_task(task_tier)


def model_routing_status() -> dict[str, Any]:
    """Non-secret routing inventory for GET /health."""
    return {
        "default_model": DEFAULT_MODEL,
        "fallback_model": FALLBACK_MODEL,
        "fast_json_model": MODEL_FAST_JSON,
        "vision_model": MODEL_VISION,
        "reasoning_model": MODEL_REASONING,
        # Short aliases kept for dashboards/config checks.
        "fast_json": MODEL_FAST_JSON,
        "vision": MODEL_VISION,
        "policy_synthesis": MODEL_REASONING,
        "task_models": dict(_TASK_MODEL_MAP),
        "external_allowed": external_inference_allowed(),
        "external_env": LLM_EXTERNAL_ENV,
    }

REQUEST_TIMEOUT_S = float(os.environ.get("OPENROUTER_TIMEOUT_S", "25"))
MAX_TOKENS = int(os.environ.get("OPENROUTER_MAX_TOKENS", "1024"))
TEMPERATURE = float(os.environ.get("OPENROUTER_TEMPERATURE", "0"))  # deterministic

# External-inference kill switch (Phase 6 / K.4). MSOE_LLM_EXTERNAL=off forces
# the DeterministicLLM path: no request ever leaves the instance, even when
# OPENROUTER_API_KEY is set. Provable via GET /health -> llm.external_allowed.
LLM_EXTERNAL_ENV = "MSOE_LLM_EXTERNAL"
_EXTERNAL_OFF_VALUES = frozenset({"off", "false", "0", "no", "disabled", "deterministic"})


def external_inference_allowed() -> bool:
    """True unless MSOE_LLM_EXTERNAL is set to an off-value (default: on)."""
    raw = os.environ.get(LLM_EXTERNAL_ENV, "on")
    return raw.strip().lower() not in _EXTERNAL_OFF_VALUES


# ---------------------------------------------------------------------------
# Typed provider failures
# ---------------------------------------------------------------------------
# ``chat_json`` predates the agent loop and its callers expect a plain
# ``RuntimeError`` on failure, so the typed errors subclass ``RuntimeError``.
# The distinction still lets the agent gateway tell "the provider did not
# answer" (transport) from "the provider answered with unusable content"
# (protocol), which decides whether one schema-repair turn is worthwhile.

class LLMError(RuntimeError):
    """Base type for provider failures in this module."""


class LLMConfigError(LLMError):
    """The configured provider model is not a usable model id.

    Raised before any network call. It is a format check, not a cost check:
    the catalogue is open, and spend is bounded on the provider key.
    """


class LLMTransportError(LLMError):
    """No usable provider response: configuration, network, HTTP or envelope.

    A second prompt cannot fix these, so callers must not spend a repair turn.
    """


class LLMProtocolError(LLMError):
    """The provider answered, but its visible content violated the contract.

    Empty content, fenced/invalid JSON or missing required keys land here; the
    agent gateway may make exactly one schema-repair attempt.  The finish
    metadata below is diagnostic only: it explains *why* a repair is (or is
    not) worthwhile without retaining any model text.
    """

    def __init__(self, message: str, *, finish_reason: Optional[str] = None,
                 content_empty: Optional[bool] = None,
                 content_length: int = 0) -> None:
        super().__init__(message)
        self.finish_reason = finish_reason
        self.content_empty = content_empty
        self.content_length = content_length


# ---------------------------------------------------------------------------
# Deterministic engine (always available, zero network)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Grade-scope parsing (shared by the classifier and roster SQL fallback)
# ---------------------------------------------------------------------------

_GRADE_BANDS = (
    (re.compile(r"\b(?:high\s*schoolers?|highschoolers?|high\s*school"
                r"(?:\s+students?)?|secondary\s+students?)\b"), tuple(range(9, 13))),
    (re.compile(r"\b(?:middle\s*schoolers?|middle\s*school"
                r"(?:\s+students?)?)\b"), tuple(range(6, 9))),
    (re.compile(r"\b(?:elementary|primary)\s*(?:school(?:ers?)?|students?)?\b"),
     tuple(range(1, 6))),
)


def _grade_list(values: list[int]) -> list[int]:
    return sorted({value for value in values if 1 <= value <= 12})


def parse_grade_scope(query: str) -> dict[str, Any]:
    """Extract numeric grades, bands, and roster-question flags from English.

    Handles ``grades 9-12``, ``from 9th to 12th``, ``7th Grade``,
    ``Do we have Grade 7?``, and high/middle/elementary school bands.
    """
    q = str(query or "").lower().replace("–", "-").replace("—", "-")
    explicit: list[int] = []
    bands: list[str] = []

    for pattern, values in _GRADE_BANDS:
        if pattern.search(q):
            bands.append(f"{values[0]}-{values[-1]}")

    for match in re.finditer(
        r"\b(\d{1,2})(?:st|nd|rd|th)\s*(?:grade\s*)?"
        r"(?:-|to|through|until)\s*(\d{1,2})(?:st|nd|rd|th)\b",
        q,
    ):
        start, end = int(match.group(1)), int(match.group(2))
        if start <= end:
            explicit.extend(range(start, end + 1))
        else:
            explicit.extend(range(end, start + 1))

    for match in re.finditer(
        r"\bgrades?\s+(\d{1,2})\s*(?:-|to|through|until)\s*"
        r"(?:grade\s*)?(\d{1,2})\b",
        q,
    ):
        start, end = int(match.group(1)), int(match.group(2))
        if start <= end:
            explicit.extend(range(start, end + 1))
        else:
            explicit.extend(range(end, start + 1))

    for match in re.finditer(
        r"\bgrades?\s+((?:\d{1,2}\s*(?:,|and|or|&|/)\s*)+\d{1,2})\b",
        q,
    ):
        explicit.extend(int(n) for n in re.findall(r"\d{1,2}", match.group(1)))

    for match in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)\s+grade\b", q):
        explicit.append(int(match.group(1)))
    for match in re.finditer(r"\bgrade\s+(\d{1,2})\b", q):
        explicit.append(int(match.group(1)))

    explicit = _grade_list(explicit)
    if explicit:
        grades = explicit
    elif bands:
        grades = []
        for band in bands:
            start, end = (int(part) for part in band.split("-", 1))
            grades.extend(range(start, end + 1))
        grades = _grade_list(grades)
    else:
        grades = []

    count_question = bool(re.search(
        r"\b(?:how\s+many|number\s+of|count|enrol(?:led|ment)?)\b", q
    ))
    grade_exists = (
        not count_question
        and bool(re.search(r"\bgrade\b|\b\d{1,2}(?:st|nd|rd|th)\s+grade\b", q))
        and bool(re.search(
            r"\b(?:is|are|does|do|has|have|any|exists?|there)\b", q
        ))
    )
    return {
        "grades": grades,
        "bands": bands,
        "count_question": count_question,
        "grade_exists": grade_exists,
        "grade_breakdown": bool(grades),
    }


def _strip_markdown_fences(text: str) -> str:
    """Remove ```json / ``` fences and surrounding prose braces."""
    cleaned = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    match = re.search(r"\{[\s\S]*\}", cleaned)
    return match.group(0) if match else cleaned


def extract_json_object(text: str) -> Optional[dict[str, Any]]:
    """Tolerantly extract the first JSON object from model text.

    Used by ``chat_json`` (fences and surrounding prose are common provider
    behaviour) and by the agent gateway's single repair attempt.  A JSON array
    or scalar is not a decision object and returns ``None``.
    """
    cleaned = _strip_markdown_fences(text)
    try:
        data = json.loads(cleaned)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _parse_json_object(text: str, required_keys: tuple[str, ...]) -> Optional[dict[str, Any]]:
    """Parse a model response into a dict carrying every required key."""
    data = extract_json_object(text)
    if data is None:
        return None
    if any(key not in data for key in required_keys):
        return None
    return data


def _normalise_fallback(fallback_fn: Callable[[], dict[str, Any]],
                        required_keys: tuple[str, ...]) -> dict[str, Any]:
    """Run the caller-owned fallback and return it unchanged.

    The fallback is code we own, so its schema is a unit-test responsibility.
    Returning it untouched keeps the contract exact: with external inference
    off, ``chat_json`` returns precisely ``fallback_fn()`` and performs no
    network I/O. ``required_keys`` is retained for signature symmetry.
    """
    try:
        data = fallback_fn()
    except Exception as exc:  # never raise into a request path
        return {"fallback_error": f"{type(exc).__name__}: {exc}"}
    return data if isinstance(data, dict) else {"fallback_value": data}


def _extract_iso_date(text: str) -> Optional[str]:
    """Best-effort date extraction used by the WhatsApp classifier."""
    raw = str(text or "")
    patterns = (
        (r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", (1, 2, 3)),
        (r"\b(\d{1,2})[/.](\d{1,2})[/.](20\d{2})\b", (3, 2, 1)),
        (r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2})\b", (0, 0, 0)),
    )
    for pattern, order in patterns:
        match = re.search(pattern, raw)
        if not match:
            continue
        try:
            if order == (0, 0, 0):
                day, month, year = (int(match.group(i)) for i in (1, 2, 3))
                year += 2000
            else:
                year = int(match.group(order[0]))
                month = int(match.group(order[1]))
                day = int(match.group(order[2]))
            return date(year, month, day).isoformat()
        except ValueError:
            continue
    lower = raw.lower()
    if re.search(r"\b(today|اليوم)\b", lower):
        return date.today().isoformat()
    if re.search(r"\b(yesterday|أمس|امس)\b", lower):
        return (date.today() - timedelta(days=1)).isoformat()
    return None


_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def _classify_parent_message_rules(text: str) -> dict[str, Any]:
    """Deterministic EN/AR fallback for inbound parent WhatsApp messages."""
    raw = str(text or "")
    lower = raw.lower()
    language = "ar" if _ARABIC_RE.search(raw) else "en"

    absence_terms = ("absent", "absence", "sick", "fever", "unwell", "ill",
                    "doctor", "medical", "excuse", "late", "غياب", "غائب",
                    "مريض", "مرض", "حرارة", "طبيب", "دكتور", "عذر", "عذراً")
    fee_terms = ("fee", "fees", "invoice", "payment", "tuition", "installment",
                 "receipt", "رسوم", "قسط", "أقساط", "فاتورة", "دفع", "سداد")
    consent_terms = ("consent", "agree", "approve", "permission", "accept",
                     "موافق", "أوافق", "موافقة", "إذن", "اقبل")

    def hit(terms: tuple[str, ...]) -> list[str]:
        return [term for term in terms if term.lower() in lower]

    absence_hits = hit(absence_terms)
    fee_hits = hit(fee_terms)
    consent_hits = hit(consent_terms)
    if consent_hits:
        intent = "CONSENT_REPLY"
        hits = consent_hits
        confidence = 0.78
    elif absence_hits:
        intent = "ABSENCE_NOTICE"
        hits = absence_hits
        confidence = 0.82
    elif fee_hits:
        intent = "FEE_QUERY"
        hits = fee_hits
        confidence = 0.76
    else:
        intent = "GENERAL_INQUIRY"
        hits = []
        confidence = 0.35

    reason = ", ".join(dict.fromkeys(hits)) if hits else "no rule matched"
    return {
        "intent": intent,
        "date": _extract_iso_date(raw),
        "reason": reason,
        "language": language,
        "confidence": confidence,
    }


class DeterministicLLM:
    """Rule-based language engine — offline, reproducible, citation-safe.

    Used as the sole engine when no API key is present, and as the
    fallback whenever Nemotron fails or emits ungrounded text.
    """

    provider = "deterministic"
    model = "msoe-deterministic-v1"

    @staticmethod
    def summarize_violations(violations: list[dict[str, Any]]) -> str:
        if not violations:
            return "No compliance violations detected in the current cohort."
        by_type: dict[str, int] = {}
        for v in violations:
            by_type[v["risk_type"]] = by_type.get(v["risk_type"], 0) + 1
        parts = [
            f"{count} student(s) flagged for {rtype}"
            for rtype, count in sorted(by_type.items())
        ]
        return (
            "Compliance audit identified " + "; ".join(parts) +
            ". Each case is linked to the governing regulatory clause and "
            "requires human review before any parent notification is released."
        )

    @staticmethod
    def draft_parent_notification(student: dict[str, Any], risk_type: str,
                                  clause: dict[str, Any]) -> str:
        templates = {
            "VACCINATION_EXPIRED": (
                "Dear {parent}, our records indicate that {name} (Grade {grade}, {school}) "
                "has an expired or incomplete vaccination record. Under {policy}, clause "
                "{clause_no} ({clause_heading}), students must maintain up-to-date "
                "immunisation documentation. Please submit the updated record to the "
                "school clinic within 14 days."
            ),
            "CHRONIC_ATTENDANCE": (
                "Dear {parent}, our records show that {name} (Grade {grade}, {school}) "
                "has an attendance rate below the 85% threshold. Under {policy}, clause "
                "{clause_no} ({clause_heading}), sustained attendance is monitored as a "
                "student-wellbeing indicator. We invite you to meet with the attendance "
                "officer this week."
            ),
            "FEE_OVERDUE": (
                "Dear {parent}, our finance office shows an outstanding fee balance "
                "more than 60 days past due for {name} (Grade {grade}, {school}). "
                "Under {policy}, clause {clause_no} ({clause_heading}), timely fee "
                "settlement supports continued enrolment. Please contact the bursar "
                "to arrange payment."
            ),
        }
        template = templates.get(
            risk_type,
            "Dear {parent}, a compliance matter requires your attention for {name}. "
            "Please contact the school office referencing {policy} clause {clause_no}.",
        )
        return template.format(
            parent=student.get("parent_full_name", "Parent/Guardian"),
            name=f"{student.get('first_name', '')} {student.get('last_name', '')}".strip(),
            grade=student.get("grade_level", "N/A"),
            school=student.get("school_name", "MSOE"),
            policy=clause.get("policy_title", "school policy"),
            clause_no=clause.get("clause_number", "—"),
            clause_heading=clause.get("heading", "compliance clause"),
        )

    @staticmethod
    def rewrite_lesson(lesson_plan: str, gaps: list[dict[str, Any]],
                       subject: str, grade_level: int) -> str:
        if not gaps:
            return lesson_plan
        enhancement_blocks = []
        for gap in gaps:
            enhancement_blocks.append(
                f"  • [{gap['code']}] {gap['name']}: {gap['description'][:180]}"
            )
        joined = "\n".join(enhancement_blocks)
        return (
            f"{lesson_plan}\n\n"
            f"---\n"
            f"## AI Competency Enhancement (auto-generated draft)\n\n"
            f"The following MoE AI Curriculum Framework competencies are not yet "
            f"explicitly evidenced in the original {subject} lesson for Grade "
            f"{grade_level}. Integrate at least one activity per strand:\n\n"
            f"{joined}\n\n"
            f"### Suggested integration points\n"
            f"1. Warm-up (10 min): pose a real-world problem that invites data "
            f"collection or pattern recognition relevant to today's {subject} topic.\n"
            f"2. Guided practice (15 min): have learners classify or sort examples, "
            f"then discuss how a simple algorithm could automate the step.\n"
            f"3. Closure (5 min): reflect on ethical considerations — fairness, "
            f"privacy, or bias — that connect to the {subject} concept.\n"
        )

    @staticmethod
    def classify_executive_query(query: str) -> dict[str, Any]:
        q = query.lower()

        def has(*words: str) -> bool:
            return any(re.search(rf"\b{re.escape(w)}\b", q) for w in words)

        intents: list[str] = []
        if has("attendance", "chronic", "absent", "truant", "absence"):
            intents.append("attendance")
        if has("fee", "fees", "payment", "payments", "overdue", "invoice", "bursar"):
            intents.append("fees")
        if has("vaccination", "immunisation", "immunization", "immun", "health", "medical"):
            intents.append("vaccination")
        if has("grade", "grades", "classroom", "year", "classes", "schoolers",
               "highschool", "middle school", "elementary"):
            intents.append("grade_breakdown")
        if has("policy", "clause", "compliance", "regulation", "khda", "adek"):
            intents.append("policy")
        if has("curriculum", "lesson", "ai", "competency", "syllabus"):
            intents.append("curriculum")
        scope = parse_grade_scope(query)
        if scope["count_question"] and scope["grade_breakdown"]:
            intents.append("roster_count")
        if scope["grade_exists"]:
            intents.append("grade_exists")
        return {"intents": list(dict.fromkeys(intents)) or ["general"],
                "grades": scope["grades"]}

    @staticmethod
    def answer_grounded(query: str, evidence: list[dict[str, Any]],
                        correlation_note: str = "",
                        intents: Optional[list[str]] = None) -> str:
        """Compose a grounded answer strictly from verified graph evidence."""
        if not evidence:
            return (
                "I cannot answer this query from verified sources. "
                "No matching student-risk-to-policy paths were found in the knowledge "
                "graph for the requested parameters. I will not generate an ungrounded "
                "answer."
            )
        risk_types = sorted({e.get("risk_type", "UNKNOWN") for e in evidence})
        sample_names = [e.get("student_name", "—") for e in evidence[:5]]
        grades = sorted({int(e["grade_level"]) for e in evidence if e.get("grade_level") is not None})
        grade_scope = f"Grade {', '.join(map(str, grades))}" if grades else "all grades"
        return (
            f"Based on verified knowledge-graph paths for {grade_scope}: "
            f"{len(evidence)} student(s) are flagged under [{', '.join(risk_types)}] "
            f"and linked to governing policy clauses. "
            f"Examples: {'; '.join(sample_names)}. "
            f"Every claim below is backed by an explicit Neo4j node path and "
            f"policy clause citation."
            f"{correlation_note}"
        )

    def chat_json(self, system_prompt: str, user_prompt: str, *,
                  required_keys: tuple[str, ...],
                  fallback_fn: Callable[[], dict[str, Any]],
                  task_tier: str = TASK_FAST_JSON,
                  timeout: Optional[float] = None,
                  raise_on_error: bool = False,
                  allow_fallback_model: bool = True) -> dict[str, Any]:
        """Deterministic JSON contract: return the caller-owned fallback."""
        return _normalise_fallback(fallback_fn, required_keys)

    def classify_parent_message(self, text: str) -> dict[str, Any]:
        return _classify_parent_message_rules(text)


# ---------------------------------------------------------------------------
# OpenRouter chat helper (OpenAI-compatible)
# ---------------------------------------------------------------------------

def _scrub_for_egress(text: Any, school_id: Optional[str]
                      ) -> tuple[str, dict[str, Any]]:
    """Scrub one prompt string at the model-egress boundary.

    Roster-aware when a school context is supplied, hard-ID-only otherwise.
    The scrub is pure and idempotent, so a payload a caller already scrubbed
    (grading) is unchanged. It never raises into the request path except when
    even the regex fallback fails: then the call is refused, because sending a
    raw prompt is worse than degrading to the deterministic engine.

    Only the redaction count and category leave this function — never the
    matched value.
    """
    raw = str(text or "")
    try:
        payload = pii_guard.scrub_for_model_egress(raw, school_id)
        return str(payload.get("sanitized_text") or ""), {
            "count": int(payload.get("redaction_count") or 0),
            "types": list(payload.get("redacted_types") or []),
            "school_scoped": bool(payload.get("school_scoped")),
        }
    except Exception:  # noqa: BLE001 - fail closed, never egress raw
        try:
            safe, count = pii_guard.redact_free_text(raw)
        except Exception as exc:  # pragma: no cover - regex on str cannot fail
            raise LLMTransportError(
                "PII scrub failed; external model call refused") from exc
        return safe, {"count": count, "types": [], "school_scoped": False}


def _accepts_kwarg(fn: Any, name: str) -> bool:
    """True when ``fn`` can be called with keyword ``name``."""
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return (
        name in signature.parameters
        or any(param.kind == inspect.Parameter.VAR_KEYWORD
               for param in signature.parameters.values())
    )


def _coerce_message_content(value: Any) -> str:
    """Return visible text only.

    Some OpenAI-compatible providers return a list of content parts instead of
    a string.  Only text parts are joined; anything else becomes empty, which
    callers treat as a protocol failure rather than a plausible answer.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            part["text"]
            for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


class LLMClient:
    """OpenRouter-backed Nemotron client with deterministic fallback.

    Public methods intentionally mirror :class:`DeterministicLLM` so callers
    can treat either implementation interchangeably.
    """

    def __init__(self, provider: Optional[str] = None) -> None:
        config = provider_config(provider)
        self.provider: str = config["provider"]
        self.provider_label = ("OpenCode Go" if self.provider == "opencode-go"
                               else "OpenRouter")
        self.api_key_env: str = config["api_key_env"]
        self.api_key: Optional[str] = (
            os.environ.get(config["api_key_env"])
            or (os.environ.get(config["fallback_api_key_env"])
                if config.get("fallback_api_key_env") else None)
            or None
        )
        self.external_allowed = external_inference_allowed()
        if not self.external_allowed:
            # Kill switch wins over any configured key — nothing leaves the box.
            self.api_key = None
        self.base_url: str = config["base_url"]
        self.model: str = config["model"]
        self.fallback_model: str = config["fallback_model"]
        self._task_models: dict[str, str] = dict(config["task_models"])
        self.timeout = REQUEST_TIMEOUT_S
        self.max_tokens = MAX_TOKENS
        self.temperature = TEMPERATURE
        self._fallback = DeterministicLLM()
        self.last_provider: str = "deterministic"
        self.last_model: str = self._fallback.model
        self.last_error: Optional[str] = None
        # Last prompt-scrub summary (count/category only, never a matched
        # value). Exposed at /health so an operator can see the choke working.
        self.last_pii_redaction: dict[str, Any] = {
            "count": 0, "types": [], "school_scoped": False,
        }
        # Provider request id for the most recent call (OpenRouter returns it
        # in the X-Request-Id header and as `id` in the body). Surfaced at
        # /health so a failed judge run can be traced with the provider, not
        # guessed at from a timestamp.
        self.last_request_id: Optional[str] = None
        # Services draft parent notifications concurrently; guard the
        # status fields so parallel call sites don't race on them.
        self._status_lock = threading.Lock()
        # OpenCode Go routes and caches per conversation. A stable process
        # session is enough for the first slice; a thread-scoped id can replace
        # it when the brain passes the chat thread through.
        self.session_id = os.environ.get("OPENCODE_GO_SESSION") or uuid.uuid4().hex

    # -- capability probe ---------------------------------------------------

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key) and self.external_allowed and external_inference_allowed()

    def model_for_task(self, task_tier: Optional[str] = None) -> str:
        """Return the provider-aware model for a task tier.

        Unknown or absent tiers resolve to the client's default model so a
        typo at one call site can never take a service offline.  No I/O.
        """
        if not task_tier:
            return self.model
        return self._task_models.get(
            str(task_tier).strip().upper(), self.model)

    def status(self) -> dict[str, Any]:
        """Non-secret status for /health and startup logs."""
        ext_ok = self.external_allowed and external_inference_allowed()
        routing = {
            "provider": self.provider,
            "default_model": self.model,
            "fallback_model": self.fallback_model,
            "fast_json_model": self._task_models.get(TASK_FAST_JSON, self.model),
            "vision_model": self._task_models.get(TASK_VISION_SANITY, self.model),
            "reasoning_model": self._task_models.get(TASK_POLICY_SYNTHESIS, self.model),
            "task_models": dict(self._task_models),
            "external_allowed": ext_ok,
            "external_env": LLM_EXTERNAL_ENV,
        }
        return {
            "provider": self.provider if self.has_api_key else "deterministic",
            "configured_provider": self.provider,
            "model": self.model if self.has_api_key else self._fallback.model,
            "fallback_model": self.fallback_model,
            "free_tier": self.model.endswith(":free"),
            "base_url": self.base_url,
            "api_key_configured": self.has_api_key,
            "api_key_env": self.api_key_env,
            "temperature": self.temperature,
            "external_allowed": ext_ok,
            "external_env": LLM_EXTERNAL_ENV,
            "last_provider": self.last_provider,
            "last_model": self.last_model,
            "last_request_id": self.last_request_id,
            "last_error": self.last_error,
            "last_pii_redaction": dict(self.last_pii_redaction),
            "model_routing": routing,
            "task_models": dict(self._task_models),
        }

    # -- raw chat -----------------------------------------------------------

    def chat(self, system: str, user: str,
             model: Optional[str] = None,
             timeout: Optional[float] = None,
             *,
             school_id: Optional[str] = None) -> dict[str, Any]:
        """Call the provider's chat/completions endpoint.

        This is the module's only external-model egress, so the PII scrub below
        is the central choke every caller goes through — there is no bypass
        flag. With ``school_id`` the scrub is roster-aware for that tenant;
        without it only e-mail, Emirates ID and phone are removed.

        Raises :class:`LLMTransportError` when no usable response exists and
        :class:`LLMProtocolError` when the response envelope cannot be read.
        Model *content* is never judged here: the safe metadata below lets the
        caller decide whether an empty or malformed answer is repairable.
        """
        if timeout is not None:
            try:
                timeout_s = float(timeout)
            except (TypeError, ValueError) as exc:
                raise LLMTransportError(
                    "timeout must be a number of seconds") from exc
            if timeout_s <= 0:
                # Fail before opening a socket: a non-positive budget is a
                # caller bug, not a provider problem.
                raise LLMTransportError(
                    "non-positive remaining timeout; provider call refused")
        else:
            timeout_s = self.timeout
        if not self.external_allowed or not external_inference_allowed():
            raise LLMTransportError(
                f"{LLM_EXTERNAL_ENV}=off — external inference is disabled by configuration"
            )
        if not self.api_key:
            raise LLMTransportError(
                f"{self.api_key_env} is not set — cannot call {self.provider_label}"
            )
        # Sandbox tenants never egress to an external model (PROD-READINESS
        # §4 / O3): same typed transport refusal as MSOE_LLM_EXTERNAL=off,
        # raised before the scrub and before any socket is opened, so
        # chat_json degrades to its caller fallback exactly like offline
        # mode. No behaviour change when school_id is absent or not sandbox
        # (the helper is fail-safe False on any registry error).
        if school_id and pii_guard.school_is_sandbox(school_id):
            raise LLMTransportError(
                "sandbox tenant: external model calls are disabled — this "
                "school is in sandbox mode, so no prompt leaves the platform "
                "for an external model. Use the deterministic/offline path, "
                "or ask a principal to turn sandbox mode off."
            )
        # --- central PII choke (do not move below the payload construction) ---
        # Every external model call in the process funnels through this method,
        # including chat_json and the agent planner/gateway, so a caller cannot
        # skip it. Nothing is logged but the count and category.
        system_safe, system_meta = _scrub_for_egress(system, school_id)
        user_safe, user_meta = _scrub_for_egress(user, school_id)
        redaction = {
            "count": system_meta["count"] + user_meta["count"],
            "types": sorted(set(system_meta["types"]) | set(user_meta["types"])),
            "school_scoped": bool(school_id),
        }
        with self._status_lock:
            self.last_pii_redaction = redaction
        if redaction["count"]:
            _LOGGER.info(
                "llm_egress_pii_redaction count=%d types=%s school_scoped=%s",
                redaction["count"],
                ",".join(redaction["types"]) or "unknown",
                redaction["school_scoped"],
            )
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": model or self.model,
            "messages": [
                {"role": "system", "content": system_safe},
                {"role": "user", "content": user_safe},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "alchemist-alan/2.1",
        }
        if self.provider == "opencode-go":
            # OpenCode Go requires a client identity and a stable session for
            # routing/prompt caching. Without these it is a Cloudflare 1010.
            headers["x-opencode-session"] = self.session_id
        else:
            # OpenRouter attribution: shown on the account's activity page and
            # used for rate-limit accounting.
            headers["HTTP-Referer"] = "https://msoe.local"
            headers["X-Title"] = "MSOE Agentic Backend"
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8")
                # The header is the canonical trace id; read it inside the
                # response context. HTTPMessage lookups are case-insensitive.
                request_id = (resp.headers.get("X-Request-Id") or "").strip() or None
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8")[:300]
            except Exception:
                pass
            raise LLMTransportError(
                f"{self.provider_label} HTTP {exc.code}: {detail}") from exc
        except Exception as exc:
            raise LLMTransportError(
                f"{self.provider_label} transport error: {exc}") from exc

        try:
            data = json.loads(raw)
            choice = data["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict):
                raise TypeError("message must be an object")
        except Exception as exc:
            # A broken envelope is a provider fault, not model output.
            raise LLMTransportError(
                f"{self.provider_label} response envelope parse error: {exc}"
            ) from exc

        content = _coerce_message_content(message.get("content"))
        finish_reason = choice.get("finish_reason") or message.get("finish_reason")
        # Diagnostics carry the length only: hidden reasoning must never be
        # persisted, returned, logged or reused as the visible answer.
        reasoning = message.get("reasoning_content")
        if not isinstance(reasoning, str):
            reasoning = message.get("reasoning")
        reasoning_length = len(reasoning) if isinstance(reasoning, str) else 0

        request_id = request_id or (str(data.get("id") or "").strip() or None)

        with self._status_lock:
            self.last_provider = self.provider
            self.last_model = model or self.model
            self.last_request_id = request_id
            self.last_error = None
        return {
            "content": content,
            "content_empty": not content.strip(),
            "finish_reason": finish_reason,
            "model": data.get("model", model or self.model),
            "provider": self.provider,
            "usage": data.get("usage"),
            "request_id": request_id,
            "reasoning_length": reasoning_length,
        }

    def _chat_or_none(self, system: str, user: str,
                      *, school_id: Optional[str] = None) -> Optional[str]:
        """Chat with model + fallback model; None if every attempt fails."""
        if not self.has_api_key:
            return None
        for candidate in (self.model, self.fallback_model):
            try:
                result = self.chat(system, user, model=candidate,
                                   school_id=school_id)
                text = (result.get("content") or "").strip()
                if text:
                    return text
            except Exception as exc:
                # Never log the API key; exception text is safe.
                with self._status_lock:
                    self.last_error = str(exc)[:400]
                    self.last_provider = "deterministic"
                continue
        return None

    # -- grounded helpers ---------------------------------------------------

    @staticmethod
    def _grounding_system(task: str) -> str:
        return (
            f"You are the MSOE institutional agent performing: {task}.\n"
            "HARD RULES (zero hallucination):\n"
            "1. Use ONLY the facts provided in the user message (graph paths, "
            "policy clauses, SIS fields). Do NOT invent names, numbers, policies, "
            "or citations.\n"
            "2. If the provided facts are insufficient, reply with exactly: "
            "REFUSED_INSUFFICIENT_DATA\n"
            "3. Never invent clause numbers, source_file paths, or node IDs.\n"
            "4. Keep the tone professional and suitable for UAE school governance.\n"
            "5. Return plain text only — no markdown fences, no JSON unless asked."
        )

    @staticmethod
    def _extract_json(text: str) -> Optional[dict[str, Any]]:
        """Pull the first JSON object from a model response, if any."""
        text = text.strip()
        if text.startswith("{"):
            try:
                return json.loads(text)
            except Exception:
                pass
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                return None
        return None

    def _validate_grounded_answer(self, answer: str,
                                  evidence: list[dict[str, Any]]) -> bool:
        """Reject answers that invent facts absent from the evidence pack."""
        if not answer or answer.strip() == "REFUSED_INSUFFICIENT_DATA":
            return False
        # Must mention at least one verifiable token from the evidence.
        tokens: list[str] = []
        for e in evidence:
            for key in ("student_name", "policy_title", "risk_type", "clause_number"):
                val = e.get(key)
                if val:
                    tokens.append(str(val))
        if not tokens:
            return False
        # At least one evidence token must appear in the answer.
        if not any(tok.lower() in answer.lower() for tok in tokens if len(str(tok)) > 3):
            return False
        # Numeric hallucination check: every non-trivial number must be grounded.
        blob = json.dumps(evidence, default=str)
        for num in re.findall(r"\b\d+(?:\.\d+)?\b", answer):
            try:
                val = float(num)
            except ValueError:
                return False
            if val <= 12 or val == len(evidence):
                continue
            if num not in blob:
                return False
        return True

    # -- service call sites (same signatures as DeterministicLLM) -----------

    def summarize_violations(self, violations: list[dict[str, Any]],
                             *, school_id: Optional[str] = None) -> str:
        det = self._fallback.summarize_violations(violations)
        if not self.has_api_key or not violations:
            return det
        system = self._grounding_system("compliance violation summary")
        # Data minimisation (Phase 6 / K.4): never send national IDs, contact
        # details or health/fee detail to the provider. Name, grade, school and
        # risk type are enough for the counts-by-risk summary this call writes.
        minimal = [
            {
                "student_name": v.get("student_name"),
                "grade_level": v.get("grade_level"),
                "school_name": v.get("school_name"),
                "risk_type": v.get("risk_type"),
            }
            for v in violations
        ]
        user = (
            "Summarise the following compliance violations for a UAE school "
            "leadership audience. Count by risk_type. Remind that parent "
            "notifications require human approval.\n\n"
            f"VIOLATIONS_JSON:\n{json.dumps(minimal, default=str)[:6000]}"
        )
        text = self._chat_or_none(system, user, school_id=school_id)
        if not text or "REFUSED_INSUFFICIENT_DATA" in text:
            return det
        # Keep summary short and grounded: require mention of a risk type
        # present in the payload, else fall back.
        risk_types = {v.get("risk_type", "") for v in violations}
        if any(rt and rt.lower() in text.lower() for rt in risk_types):
            return text.strip()
        return det

    def draft_parent_notification(self, student: dict[str, Any], risk_type: str,
                                  clause: dict[str, Any],
                                  *, school_id: Optional[str] = None) -> str:
        det = self._fallback.draft_parent_notification(student, risk_type, clause)
        if not self.has_api_key:
            return det
        system = self._grounding_system("parent compliance notification drafting")
        user = (
            "Draft a short, formal parent notification email body. Use ONLY "
            "the student and policy clause facts below. Do not invent policies.\n\n"
            f"STUDENT_JSON:\n{json.dumps(student, default=str)}\n"
            f"RISK_TYPE: {risk_type}\n"
            f"CLAUSE_JSON:\n{json.dumps(clause, default=str)}"
        )
        text = self._chat_or_none(system, user, school_id=school_id)
        if not text or "REFUSED_INSUFFICIENT_DATA" in text:
            return det
        # Grounding check: must reference the student name or the clause.
        name = f"{student.get('first_name', '')} {student.get('last_name', '')}".strip()
        clause_no = str(clause.get("clause_number") or "")
        grounded = (
            (name and name.lower() in text.lower())
            or (clause_no and clause_no in text)
        )
        return text.strip() if grounded else det

    def rewrite_lesson(self, lesson_plan: str, gaps: list[dict[str, Any]],
                       subject: str, grade_level: int,
                       *, school_id: Optional[str] = None) -> str:
        det = self._fallback.rewrite_lesson(lesson_plan, gaps, subject, grade_level)
        if not self.has_api_key or not gaps:
            return det
        system = self._grounding_system("MoE AI curriculum lesson enhancement")
        user = (
            f"Original {subject} lesson (Grade {grade_level}):\n{lesson_plan}\n\n"
            f"Missing MoE AI competencies (JSON):\n"
            f"{json.dumps(gaps, default=str)[:5000]}\n\n"
            "Rewrite/extend the lesson plan so each missing competency is "
            "addressed with a concrete classroom activity. Preserve the original "
            "lesson body. Cite competency codes exactly as given."
        )
        text = self._chat_or_none(system, user, school_id=school_id)
        if not text or "REFUSED_INSUFFICIENT_DATA" in text:
            return det
        # Must include at least one gap code and a slice of the original plan.
        codes = [str(g.get("code", "")) for g in gaps if g.get("code")]
        code_ok = any(c and c in text for c in codes)
        plan_ok = lesson_plan[:40].lower() in text.lower() or subject.lower() in text.lower()
        return text.strip() if (code_ok and plan_ok) else det

    def classify_executive_query(self, query: str,
                                 *, school_id: Optional[str] = None
                                 ) -> dict[str, Any]:
        det = self._fallback.classify_executive_query(query)
        if not self.has_api_key:
            return det
        system = self._grounding_system("executive query intent classification")
        user = (
            "Classify this executive query. Return STRICT JSON only, schema:\n"
            '{"intents": ["attendance"|"fees"|"vaccination"|"grade_breakdown"|'
            '"roster_count"|"grade_exists"|"policy"|"curriculum"|"general", ...], '
            '"grades": [int, ...]}\n\n'
            f"QUERY: {query}"
        )
        text = self._chat_or_none(system, user, school_id=school_id)
        if not text:
            return det
        parsed = self._extract_json(text)
        if not isinstance(parsed, dict):
            return det
        intents = parsed.get("intents")
        grades = parsed.get("grades")
        if not isinstance(intents, list) or not intents:
            return det
        if not isinstance(grades, list):
            grades = det.get("grades", [])
        clean_grades = []
        for g in grades:
            try:
                gi = int(g)
                if 1 <= gi <= 12:
                    clean_grades.append(gi)
            except Exception:
                continue
        return {
            "intents": list(dict.fromkeys(
                [str(i) for i in intents] + list(det.get("intents") or [])
            )),
            "grades": sorted(set(clean_grades + list(det.get("grades") or []))),
        }

    def answer_grounded(self, query: str, evidence: list[dict[str, Any]],
                        correlation_note: str = "",
                        intents: Optional[list[str]] = None,
                        *, school_id: Optional[str] = None) -> str:
        """Graph-Grounded RAG answer. Refuses when evidence is empty."""
        det = self._fallback.answer_grounded(
            query, evidence, correlation_note=correlation_note, intents=intents
        )
        if not evidence:
            return det
        if not self.has_api_key:
            return det

        # Compact evidence pack — only verified path facts.
        pack = [
            {
                "student_id": e.get("student_id"),
                "student_name": e.get("student_name"),
                "grade_level": e.get("grade_level"),
                "risk_type": e.get("risk_type"),
                "clause_number": e.get("clause_number"),
                "clause_heading": e.get("clause_heading"),
                "policy_title": e.get("policy_title"),
                "source_file": e.get("source_file"),
                "policy_reference": e.get("policy_reference"),
                "verified_path": e.get("verified_path"),
            }
            for e in evidence[:25]
        ]
        system = self._grounding_system("executive Graph-Grounded RAG answer")
        user = (
            f"EXECUTIVE QUERY ({intents or ['general']}):\n{query}\n\n"
            f"VERIFIED NEO4J PATHS (the ONLY permitted facts):\n"
            f"{json.dumps(pack, default=str)}\n\n"
            f"ADDITIONAL SIS CROSS-CHECK:\n{correlation_note or 'none'}\n\n"
            "Write a concise executive answer. Cite policy titles and clause "
            "numbers that appear above. If the paths do not answer the query, "
            "reply REFUSED_INSUFFICIENT_DATA."
        )
        text = self._chat_or_none(system, user, school_id=school_id)
        if not text or "REFUSED_INSUFFICIENT_DATA" in text:
            return det
        if not self._validate_grounded_answer(text, pack):
            return det
        return text.strip()

    # -- strict JSON task helpers (Epic 0) ---------------------------------

    def chat_json(self, system_prompt: str, user_prompt: str, *,
                  required_keys: tuple[str, ...],
                  fallback_fn: Callable[[], dict[str, Any]],
                  task_tier: str = TASK_FAST_JSON,
                  timeout: Optional[float] = None,
                  raise_on_error: bool = False,
                  allow_fallback_model: bool = True,
                  school_id: Optional[str] = None) -> dict[str, Any]:
        """Call the tier model and enforce a dict with every required key.

        Any transport error, fence/JSON failure, non-dict payload or missing
        key returns ``fallback_fn()``. With ``MSOE_LLM_EXTERNAL=off`` no socket
        is ever opened.

        ``school_id`` is forwarded to :meth:`chat` only, which is this module's
        single network egress and therefore the PII choke for this method too:
        the prompts are scrubbed there immediately before the request, so no
        caller can send PII by skipping a local scrub.

        With ``raise_on_error`` the failure is typed: an unusable provider
        answer raises :class:`LLMProtocolError` (carrying ``finish_reason`` and
        ``content_empty`` metadata so the caller can decide whether one schema
        repair is worthwhile), while a config/network/envelope failure raises
        :class:`LLMTransportError`.  A non-positive timeout is refused before
        any socket is opened.  ``allow_fallback_model`` is used by the AgentRun
        planner so a timeout degrades deterministically instead of being
        silently retried on a second model.
        """
        if timeout is not None:
            try:
                timeout_s = float(timeout)
            except (TypeError, ValueError) as exc:
                raise LLMTransportError(
                    "timeout must be a number of seconds") from exc
            if timeout_s <= 0:
                # A non-positive budget is a caller bug, not a provider
                # problem; refuse before opening a socket.
                raise LLMTransportError(
                    "non-positive timeout; provider call refused")
        else:
            timeout_s = None

        fallback = _normalise_fallback(fallback_fn, required_keys)
        if (not self.external_allowed or not external_inference_allowed()
                or not self.has_api_key):
            if raise_on_error:
                raise LLMTransportError(
                    "external inference is disabled or unconfigured")
            return fallback
        model = self.model_for_task(task_tier)
        candidates = [model]
        if allow_fallback_model and self.fallback_model and self.fallback_model != model:
            candidates.append(self.fallback_model)
        last_error: Optional[Exception] = None
        for candidate in candidates:
            try:
                chat_kwargs: dict[str, Any] = {"model": candidate}
                if timeout_s is not None:
                    chat_kwargs["timeout"] = timeout_s
                if school_id and _accepts_kwarg(self.chat, "school_id"):
                    chat_kwargs["school_id"] = school_id
                result = self.chat(system_prompt, user_prompt, **chat_kwargs)
            except Exception as exc:
                last_error = exc
                with self._status_lock:
                    self.last_error = str(exc)[:400]
                    self.last_provider = "deterministic"
                continue
            envelope = result if isinstance(result, dict) else {}
            content = str(envelope.get("content") or "")
            finish_reason = envelope.get("finish_reason")
            parsed = _parse_json_object(content, required_keys)
            if parsed is not None:
                with self._status_lock:
                    self.last_model = candidate
                return parsed
            if not content.strip() or envelope.get("content_empty"):
                last_error = LLMProtocolError(
                    "model returned empty content"
                    f" (finish_reason={finish_reason or 'unknown'},"
                    f" model={candidate})",
                    finish_reason=finish_reason,
                    content_empty=True,
                    content_length=len(content),
                )
            else:
                last_error = LLMProtocolError(
                    "model response was not a JSON object with the required "
                    f"keys {list(required_keys)}"
                    f" (finish_reason={finish_reason or 'unknown'},"
                    f" model={candidate})",
                    finish_reason=finish_reason,
                    content_empty=False,
                    content_length=len(content),
                )
            with self._status_lock:
                self.last_error = str(last_error)[:400]
                self.last_provider = "deterministic"
        if raise_on_error:
            if isinstance(last_error, LLMError):
                raise last_error
            if last_error is not None:
                raise LLMTransportError(str(last_error)) from last_error
            raise LLMTransportError("model call failed without a usable response")
        return fallback

    def classify_parent_message(self, text: str,
                                *, school_id: Optional[str] = None
                                ) -> dict[str, Any]:
        """Strict-JSON EN/AR intent classification with rule fallback."""
        det = _classify_parent_message_rules(text)
        system = (
            "You classify an inbound parent message for a UAE K-12 school. "
            "Return STRICT JSON only. Never invent a date."
        )
        user = (
            "Classify the message. Schema:\n"
            '{"intent": "ABSENCE_NOTICE"|"FEE_QUERY"|"CONSENT_REPLY"|'
            '"GENERAL_INQUIRY", "date": string|null (YYYY-MM-DD), '
            '"reason": string, "language": "ar"|"en", '
            '"confidence": number 0..1}\n\n'
            f"MESSAGE:\n{text}"
        )
        result = self.chat_json(
            system,
            user,
            required_keys=("intent", "date", "reason", "language", "confidence"),
            fallback_fn=lambda: det,
            task_tier=TASK_FAST_JSON,
            school_id=school_id,
        )
        # Normalise model output onto the same enum/type contract.
        intents = {"ABSENCE_NOTICE", "FEE_QUERY", "CONSENT_REPLY", "GENERAL_INQUIRY"}
        if result.get("intent") not in intents:
            return det
        if result.get("language") not in {"ar", "en"}:
            result["language"] = det["language"]
        try:
            result["confidence"] = max(0.0, min(1.0, float(result.get("confidence"))))
        except (TypeError, ValueError):
            result["confidence"] = det["confidence"]
        if result.get("date") is not None:
            try:
                date.fromisoformat(str(result["date"])[:10])
            except ValueError:
                result["date"] = det["date"]
        return result


# Compatibility alias — the plan names OpenRouterLLM; the implementation has
# always been LLMClient. Both names point at the same class.
OpenRouterLLM = LLMClient


# ---------------------------------------------------------------------------
# Singleton factory
# ---------------------------------------------------------------------------

_llm: Optional[LLMClient] = None


def get_llm() -> LLMClient:
    """Return the process-wide LLM client (OpenRouter if configured)."""
    global _llm
    if _llm is None:
        _llm = LLMClient()
    return _llm


def reset_llm() -> None:
    """Drop the singleton (used by tests / startup after env changes)."""
    global _llm
    _llm = None


def classify_parent_message(text: str, *,
                            school_id: Optional[str] = None) -> dict[str, Any]:
    """Classify an inbound parent message through the process LLM.

    Deterministic when ``MSOE_LLM_EXTERNAL=off`` — identical schema either way.
    """
    return get_llm().classify_parent_message(text, school_id=school_id)
