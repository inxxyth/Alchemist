"""Result-level grounding verification for the agentic planner.

A final result may synthesise prose, but every fact in it must be traceable to
evidence produced by an executed tool.  This module is deliberately free of
persistence: the caller passes the run's in-memory history items or persisted
``agent_steps`` rows, the normalised result and an optional catalogue of the
artifacts/proposals the run actually produced.

Invariants
----------
* Only ``EXECUTED`` steps contribute to the catalogue.
* An evidence identifier is ``id``, else ``clause_id``, else a stable
  ``path:`` identifier derived from a four-hop graph path.
* Every structured finding cites at least one resolvable evidence id.
* A number, date or clause in a finding must appear in the finding's *cited*
  evidence payload or its tied observation - never merely somewhere else in the
  run.  Comparison is normalised (``3`` does not match ``30``).
* Interpretations, recommendations and the answer need no evidence ids, but
  their concrete tokens must appear somewhere in the run-wide evidence
  catalogue.
* Violations never echo finding text; identifiers and tokens are scrubbed with
  :mod:`pii_guard` and the list is capped.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import pii_guard

MAX_VIOLATIONS = 20
_TOKEN_LIMIT = 80

# ---------------------------------------------------------------------------
# Token extraction
# ---------------------------------------------------------------------------

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?![0-9])")
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_YEAR_SLASH_DATE_RE = re.compile(r"\b(\d{4})/(\d{1,2})/(\d{1,2})\b")
_CLAUSE_RE = re.compile(r"(?:\bclause\s+|§\s*)(\d+(?:\.\d+)*)", re.IGNORECASE)
#: A quoted ``as_of`` timestamp is provenance, not a school fact. Mask the
#: whole stamp so its hour/minute/second digits are never read as counts; the
#: date portion is still tokenised by ``_ISO_DATE_RE`` above.
_ISO_DATETIME_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
)
_NUMBER_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![A-Za-z0-9])(\s*%)?"
)
_WORD_RE = re.compile(r"[A-Za-z]+")

_GRADE_CONTEXT_RE = re.compile(r"\bgrade\s*:?\s*$", re.IGNORECASE)
#: "Last 30 days" is the requested window, not a measured school value.
_TIME_WINDOW_RE = re.compile(
    r"\b(?:last|past|next|previous|within|over|for)\s+\d+\s+"
    r"(?:day|days|week|weeks|month|months|year|years)\b",
    re.IGNORECASE,
)
_IDENTIFIER_CONTEXT_RE = re.compile(
    r"\b(?:student|episode|submission|assessment|staff|family|leave)"
    r"(?:\s+(?:id|ref|reference|number|no\.?))?"
    r"\s*#?\s*:?\s*$",
    re.IGNORECASE,
)

# Spelled counts are only enforced for the small range that prose actually
# uses; "one" is too often a pronoun/article to be a useful signal.
_SPELLED_NUMBERS = {
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "eleven": 11.0,
    "twelve": 12.0,
    "thirteen": 13.0,
    "fourteen": 14.0,
    "fifteen": 15.0,
    "sixteen": 16.0,
    "seventeen": 17.0,
    "eighteen": 18.0,
    "nineteen": 19.0,
    "twenty": 20.0,
}


@dataclass(frozen=True)
class _Token:
    kind: str  # "number" | "date" | "clause"
    raw: str
    values: frozenset[Any]
    # Identifier or grade context: resolve against every numeric value in the
    # cited payload, not only count-like numbers.
    broad: bool = False


def _safe_date(year: Any, month: Any, day: Any) -> date | None:
    try:
        return date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return None


def _slash_date_values(first: str, second: str, year: str) -> frozenset[date]:
    """Return every plausible date for an ambiguous D/M/Y token.

    School data is day-first, but a model occasionally emits month-first.  A
    token supports a claim when any interpretation matches; two clearly
    different dates never collide.
    """
    a, b = int(first), int(second)
    y = int(year)
    values: set[date] = set()
    candidates: list[tuple[int, int]] = []
    if a > 12:
        candidates.append((b, a))  # a is the day
    elif b > 12:
        candidates.append((a, b))  # b is the day
    else:
        candidates.append((b, a))  # day-first
        candidates.append((a, b))  # month-first
    for month, day in candidates:
        parsed = _safe_date(y, month, day)
        if parsed is not None:
            values.add(parsed)
    return frozenset(values)


def _canonical_clause(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    parts: list[str] = []
    for part in text.split("."):
        if not part.isdigit():
            return text
        parts.append(str(int(part)))
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def _clause_from_identifier(text: str) -> str:
    """Extract a clause number from ``source.md:4.2`` or ``clause 4.2``."""
    tail = text.rsplit(":", 1)[-1].strip()
    if re.fullmatch(r"\d+(?:\.\d+)*", tail):
        return _canonical_clause(tail)
    match = _CLAUSE_RE.search(text)
    return _canonical_clause(match.group(1)) if match else ""


def _overlaps(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    start, end = span
    return any(start < other_end and other_start < end
               for other_start, other_end in spans)


def _extract_tokens(text: Any) -> list[_Token]:
    """Extract concrete, checkable tokens from free text.

    Dates and clause references are masked before numbers are read so
    ``clause 4.2`` is one clause token, not a clause plus a stray number.
    """
    source = str(text or "")
    if not source.strip():
        return []

    tokens: list[_Token] = []
    spans: list[tuple[int, int]] = []

    for match in _ISO_DATE_RE.finditer(source):
        parsed = _safe_date(match.group(1), match.group(2), match.group(3))
        if parsed is not None:
            tokens.append(_Token("date", match.group(0), frozenset({parsed})))
            spans.append(match.span())

    for match in _SLASH_DATE_RE.finditer(source):
        values = _slash_date_values(
            match.group(1), match.group(2), match.group(3))
        if values:
            tokens.append(_Token("date", match.group(0), values))
            spans.append(match.span())

    for match in _YEAR_SLASH_DATE_RE.finditer(source):
        parsed = _safe_date(match.group(1), match.group(2), match.group(3))
        if parsed is not None:
            tokens.append(_Token("date", match.group(0), frozenset({parsed})))
            spans.append(match.span())

    for match in _CLAUSE_RE.finditer(source):
        clause = _canonical_clause(match.group(1))
        if clause:
            tokens.append(_Token("clause", match.group(0).strip(),
                                 frozenset({clause})))
            spans.append(match.span())

    # Mask datetime stamps *after* the date token was captured: the date is a
    # checkable claim, the clock time is not.
    for match in _ISO_DATETIME_RE.finditer(source):
        spans.append(match.span())
    for match in _TIME_WINDOW_RE.finditer(source):
        spans.append(match.span())

    for match in _NUMBER_RE.finditer(source):
        if _overlaps(match.span(), spans):
            continue
        raw = match.group(1).replace(",", "")
        if match.group(2):
            raw = f"{raw}.{match.group(2)}"
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        prefix = source[max(0, match.start() - 16):match.start()]
        broad = bool(
            _GRADE_CONTEXT_RE.search(prefix)
            or _IDENTIFIER_CONTEXT_RE.search(prefix)
        )
        tokens.append(_Token("number", match.group(0).strip(),
                             frozenset({value}), broad=broad))
    return tokens


def _unique_tokens(tokens: Sequence[_Token]) -> list[_Token]:
    seen: set[tuple[str, frozenset[Any]]] = set()
    result: list[_Token] = []
    for token in tokens:
        key = (token.kind, token.values)
        if key in seen:
            continue
        seen.add(key)
        result.append(token)
    return result


def _spelled_numbers(text: Any) -> list[tuple[str, float]]:
    found: dict[str, float] = {}
    for word in _WORD_RE.findall(str(text or "")):
        value = _SPELLED_NUMBERS.get(word.lower())
        if value is not None:
            found.setdefault(word.lower(), value)
    return list(found.items())


# ---------------------------------------------------------------------------
# Evidence catalogue
# ---------------------------------------------------------------------------

# Keys whose values are identifiers or technical metadata, never a count.
# Identifiers still resolve "student 42" but cannot support "42 students".
_IDENTIFIER_KEYS = frozenset({
    "id", "student_id", "attendance_id", "episode_id", "submission_id",
    "assessment_id", "staff_id", "leave_id", "family_id", "action_id",
    "approval_id", "proposal_id", "artifact_id", "outbox_id", "run_id",
    "school_id", "step_no", "query_hash", "args_digest", "path",
    "verified_path",
})
# Timestamps contribute a date, never the hour/minute numbers inside them.
_DATE_ONLY_KEYS = frozenset({
    "as_of", "created_at", "opened_at", "closed_at", "resolved_at",
    "attendance_date", "enrollment_date", "leave_date", "date",
    "timestamp_iso", "start_date", "end_date",
})
_GRADE_KEYS = frozenset({"grade_level", "grade"})
_CLAUSE_KEYS = frozenset({"clause_number", "clause_id"})


@dataclass
class _Support:
    dates: set[date] = field(default_factory=set)
    clauses: set[str] = field(default_factory=set)
    numbers: set[float] = field(default_factory=set)
    counts: set[float] = field(default_factory=set)

    def merge(self, other: "_Support") -> None:
        self.dates.update(other.dates)
        self.clauses.update(other.clauses)
        self.numbers.update(other.numbers)
        self.counts.update(other.counts)


def _add_number(value: float, key: str, support: _Support) -> None:
    if key in _DATE_ONLY_KEYS:
        return
    support.numbers.add(value)
    if key in _IDENTIFIER_KEYS or key in _GRADE_KEYS or key in _CLAUSE_KEYS:
        return
    support.counts.add(value)


def _add_text(text: str, key: str, support: _Support) -> None:
    cleaned = str(text or "")
    if not cleaned.strip():
        return
    if key in _CLAUSE_KEYS:
        clause = _clause_from_identifier(cleaned)
        if clause:
            support.clauses.add(clause)
        return
    if key in _IDENTIFIER_KEYS:
        return

    tokens = _extract_tokens(cleaned)
    if key in _DATE_ONLY_KEYS:
        for token in tokens:
            if token.kind == "date":
                support.dates.update(token.values)
        return

    for token in tokens:
        if token.kind == "date":
            support.dates.update(token.values)
        elif token.kind == "clause":
            support.clauses.update(token.values)
        else:
            value = next(iter(token.values))
            support.numbers.add(value)
            if key not in _GRADE_KEYS and not token.broad:
                support.counts.add(value)


def _collect(value: Any, *, key: str, support: _Support) -> None:
    """Walk a payload/observation and accumulate every checkable fact."""
    if isinstance(value, Mapping):
        for child_key, child in value.items():
            _collect(child, key=str(child_key).strip().lower(), support=support)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _collect(item, key=key, support=support)
        return
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        _add_number(float(value), key, support)
        return
    if isinstance(value, str):
        _add_text(value, key, support)


# ---------------------------------------------------------------------------
# Domain derivation
# ---------------------------------------------------------------------------

_DOMAIN_WORDS = {
    "clinic": "clinic",
    "nurse": "clinic",
    "medical": "clinic",
    "attendance": "attendance",
    "absence": "attendance",
    "absent": "attendance",
    "grading": "grading",
    "rubric": "grading",
    "assessment": "grading",
    "sen": "sen",
    "iep": "sen",
    "inclusion": "sen",
    "policy": "policy",
    "clause": "policy",
    "regulation": "policy",
    "graph": "policy",
    "roster": "roster",
    "enrolment": "roster",
    "enrollment": "roster",
    "staff": "staff",
    "substitute": "staff",
    "family": "family",
    "families": "family",
    "guardian": "family",
    "parent": "family",
    "approval": "approvals",
    "approvals": "approvals",
}

_VIEW_DOMAINS = {
    "students_active": "roster",
    "attendance_daily": "attendance",
    "clinic_episodes_coded": "clinic",
    "grading_submissions_safe": "grading",
    "staff_leave_safe": "staff",
    "approval_actions_safe": "approvals",
}

_TOOL_FIRST_SEGMENT_DOMAINS = {
    "clinic": "clinic",
    "attendance": "attendance",
    "grading": "grading",
    "sen": "sen",
    "inclusion": "sen",
    "policy": "policy",
    "graph": "policy",
    "roster": "roster",
    "staff": "staff",
    "substitute": "staff",
    "family": "family",
    "families": "family",
    "approvals": "approvals",
}

_TOOL_EXACT_DOMAINS = {
    "comms.parent_plan": "family",
    "comms.whatsapp": "family",
    "campaigns.preview": "family",
}


def _domains_from_words(value: Any) -> set[str]:
    domains: set[str] = set()
    for word in re.split(r"[^a-z0-9]+", str(value or "").lower()):
        domain = _DOMAIN_WORDS.get(word)
        if domain:
            domains.add(domain)
    return domains


def _domains_from_explicit(value: Any) -> set[str]:
    if isinstance(value, str):
        values: Sequence[Any] = (value,)
    elif isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
    else:
        return set()
    domains: set[str] = set()
    for item in values:
        domains |= _domains_from_words(item)
    return domains


def _tool_domains(value: Any) -> set[str]:
    name = str(value or "").strip().lower()
    if not name:
        return set()
    if name in _TOOL_EXACT_DOMAINS:
        return {_TOOL_EXACT_DOMAINS[name]}
    first = re.split(r"[._:\s]", name, maxsplit=1)[0]
    domain = _TOOL_FIRST_SEGMENT_DOMAINS.get(first)
    return {domain} if domain else set()


def _entry_domains(entry: Mapping[str, Any], step: Mapping[str, Any],
                   observation: Any) -> frozenset[str]:
    domains = _domains_from_explicit(entry.get("domain"))
    domains |= _domains_from_explicit(entry.get("domains"))
    domains |= _domains_from_words(entry.get("kind"))
    domains |= _domains_from_words(entry.get("source"))
    for key in ("risk_type", "heading", "policy_title"):
        domains |= _domains_from_words(entry.get(key))
    if str(entry.get("kind") or "").strip().lower() == "policy_clause":
        # A clause that names staff, family or attendance responsibilities is
        # evidence for that domain. The finding still has to match the clause
        # text token-for-token; this only stops the domain guard from
        # rejecting a direct quotation of the cited clause.
        domains |= _domains_from_words(entry.get("text_content"))
    domains |= _tool_domains(entry.get("tool"))
    domains |= _tool_domains(step.get("tool"))
    if isinstance(observation, Mapping):
        view = str(observation.get("view") or "").strip().lower()
        domain = _VIEW_DOMAINS.get(view)
        if domain:
            domains.add(domain)
    return frozenset(domains)


# Conservative lexicon for findings that *clearly* name a domain.  Generic
# words such as "students", "teacher" and "grade 7" are deliberately absent.
_DOMAIN_TERMS = {
    "clinic": (
        "clinic", "clinics", "nurse", "nurses", "sick bay", "medical",
        "medication", "triage", "allergy", "allergies",
    ),
    "attendance": (
        "attendance", "absence", "absences", "absent", "truancy", "truant",
        "lateness", "late arrival", "late arrivals",
    ),
    "grading": (
        "grading", "rubric", "rubrics", "moderation", "marks", "scores",
        "submission", "submissions", "assessment", "assessments",
    ),
    "sen": (
        "sen", "iep", "ieps", "inclusion", "students of determination",
        "determination plan",
    ),
    "policy": (
        "policy", "policies", "clause", "clauses", "regulation",
        "regulations", "ministry of education", "adek", "khda",
        # A bare "MoE" is also a curriculum-track name. Only the spelled-out
        # ministry is a policy signal; "MoE policy" still matches "policy".
    ),
    "roster": (
        "roster", "enrolment", "enrollment", "headcount", "student count",
        "student total", "students per grade", "active students",
    ),
    "staff": (
        "staff", "substitute", "substitutes", "leave request",
        "leave requests", "teacher absence", "teachers on leave",
        "staff leave",
    ),
    "family": (
        "family", "families", "guardian", "guardians", "parent", "parents",
        "sibling", "siblings", "household",
    ),
    "approvals": (
        "approval", "approvals", "outbox", "approval queue",
        "pending approval", "pending approvals",
    ),
}


def _named_domains(text: Any) -> set[str]:
    lowered = " ".join(str(text or "").lower().split())
    found: set[str] = set()
    for domain, terms in _DOMAIN_TERMS.items():
        for term in terms:
            # `clinic_episode` is an audit event key, not a prose claim
            # about the clinic domain. Only free-standing words name a domain.
            if re.search(
                rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])", lowered
            ):
                found.add(domain)
                break
    return found


#: A finding may state that a source is absent; that is a gap, not a claim
#: about the domain. Only allowed when the domain has no evidence at all.
_GAP_PATTERNS = (
    re.compile(r"\bno\b[^.]{0,60}\b(evidence|data|record|records|information)\b"),
    re.compile(
        r"\b(evidence|data|record|records|information)\b[^.]{0,60}"
        r"\b(not available|unavailable|missing|not recorded|unknown)\b"
    ),
    re.compile(
        r"\b(not available|unavailable|missing|not recorded|cannot be "
        r"determined)\b"
    ),
    # A source the run did not read is a gap, not a claim about the domain.
    re.compile(
        r"\b(not|never|did not|didn't)\b[^.]{0,40}"
        r"\b(read|assessed|checked|examined|reviewed)\b"
    ),
    re.compile(r"\bno\b[^.]{0,40}\b(source|tool|read)\b[^.]{0,20}\b(read|run)\b"),
    re.compile(r"\b(not in scope|outside this run|not covered by this run)\b"),
)


def _is_gap_statement(text: Any) -> bool:
    lowered = " ".join(str(text or "").lower().split())
    return any(pattern.search(lowered) for pattern in _GAP_PATTERNS)


#: A disclaimer about side effects ("no messages were sent to parents") is a
#: statement about this run, not a claim about the family domain. Strip those
#: clauses before checking which domains the answer names.
_ACTION_DISCLAIMER_RE = re.compile(
    r"\b(?:no|nothing|not)\b[^.,;]{0,100}\b"
    r"(?:sent|submitted|executed|approved|changed|written|delivered|"
    r"created|staged|queued|recorded|triggered|initiated)\b"
    r"[^.,;]{0,100}"
    r"|"
    r"\b(?:sent|submitted|executed|approved|changed|written|delivered|"
    r"created|staged|queued|recorded|triggered|initiated)\b"
    r"\s+(?:no|nothing)\b[^.,;]{0,100}",
    re.IGNORECASE,
)


#: A sentence that recommends or requests work may name a domain without
#: claiming a fact about it ("ask the clinic to follow up"). This is narrower
#: than "any sentence in recommendations": a factual claim hidden in an
#: advisory field must not widen what the answer may assert.
_ACTION_SENTENCE_RE = re.compile(
    r"\b(?:recommend|recommendation|recommended|should|advise|suggest|"
    r"ask|request|follow(?:\s|-)?up|review|escalate|contact|notify|"
    r"consider|next\s+step|action(?:s)?(?:\s+required)?|plan\s+to)\b",
    re.IGNORECASE,
)


def _is_action_sentence(text: Any) -> bool:
    return bool(_ACTION_SENTENCE_RE.search(str(text or "")))


def _answer_domain_problems(
    answer: str,
    allowed: set[str],
) -> list[str]:
    """Domain words in the answer must be covered by executed evidence.

    This is coverage, not entailment: it stops the answer from introducing a
    domain the run never touched (for example a clinic or family claim backed
    only by roster evidence). A sentence that states a gap or recommends an
    action may name the domain without evidence; a factual claim may not.
    """
    cleaned = _ACTION_DISCLAIMER_RE.sub(" ", str(answer or ""))
    problems: list[str] = []
    seen: set[str] = set()
    for sentence in re.split(r"(?<=[.!?])\s+", cleaned):
        if _is_gap_statement(sentence) or _is_action_sentence(sentence):
            continue
        for domain in sorted(_named_domains(sentence) - allowed):
            if domain in seen:
                continue
            seen.add(domain)
            problems.append(
                f"answer names domain '{domain}' but no evidence, finding, "
                "recommendation or gap covers it")
    return problems


# ---------------------------------------------------------------------------
# Catalogue construction
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Occurrence:
    evidence_id: str
    support: _Support
    domains: frozenset[str]


def _as_json(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "[{":
            try:
                return json.loads(stripped)
            except (TypeError, ValueError):
                return value
    return value


def _path_identifier(entry: Mapping[str, Any]) -> str:
    path = entry.get("path")
    if isinstance(path, (list, tuple)):
        parts = [str(part).strip() for part in path if str(part or "").strip()]
        if parts:
            return "path:" + "|".join(parts)
    verified = str(entry.get("verified_path") or "").strip()
    if verified:
        return "path:" + verified
    return ""


def _evidence_id(entry: Mapping[str, Any]) -> str:
    for key in ("id", "clause_id"):
        value = entry.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            identifier = str(value).strip()
            if identifier:
                return identifier
    return _path_identifier(entry)


def _occurrences(steps: Sequence[Mapping[str, Any]] | None) -> list[_Occurrence]:
    occurrences: list[_Occurrence] = []
    for raw_step in steps or ():
        if not isinstance(raw_step, Mapping):
            continue
        if str(raw_step.get("status") or "").strip().upper() != "EXECUTED":
            continue

        observation = _as_json(raw_step.get("observation"))
        evidence_items = _as_json(raw_step.get("evidence"))
        if isinstance(evidence_items, (str, bytes, Mapping)):
            continue
        if not isinstance(evidence_items, Sequence):
            continue

        for item in evidence_items:
            if not isinstance(item, Mapping):
                continue
            evidence_id = _evidence_id(item)
            if not evidence_id:
                continue
            support = _Support()
            _collect(item, key="", support=support)
            if observation is not None:
                _collect(observation, key="", support=support)
            occurrences.append(_Occurrence(
                evidence_id=evidence_id,
                support=support,
                domains=_entry_domains(item, raw_step, observation),
            ))
    return occurrences


def _merge_support(occurrences: Sequence[_Occurrence]) -> _Support:
    merged = _Support()
    for occurrence in occurrences:
        merged.merge(occurrence.support)
    return merged


def read_domains(steps: Sequence[Mapping[str, Any]] | None) -> set[str]:
    """Domains the run actually read, derived from executed evidence.

    The planner prompt uses this to state which domain words are admissible.
    It is the same derivation the verifier applies, so the model is told the
    exact coverage the answer will be checked against.
    """
    return {
        domain
        for occurrence in _occurrences(steps)
        for domain in occurrence.domains
    }


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def _token_supported(token: _Token, support: _Support) -> bool:
    if token.kind == "date":
        return bool(token.values & support.dates)
    if token.kind == "clause":
        return bool(token.values & support.clauses)
    value = next(iter(token.values))
    if token.broad:
        return value in support.numbers
    # A bare year is calendar context when a cited date carries that year.
    if 1900 <= value <= 2100 and any(
            parsed.year == int(value) for parsed in support.dates):
        return True
    return value in support.counts


def _short(value: Any, limit: int = _TOKEN_LIMIT) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def _clean(value: Any, limit: int = 300) -> str:
    text = " ".join(str(value or "").split())
    text, _ = pii_guard.redact_free_text(text)
    return text[:limit]


def _token_violation(label: str, token: _Token, suffix: str) -> str:
    if token.kind == "clause":
        shown = _short(next(iter(token.values)), 40)
        return f"{label} clause '{shown}' {suffix}"
    shown = _short(token.raw, 40)
    return f"{label} {token.kind} '{shown}' {suffix}"


def _check_text(label: str, text: Any, support: _Support, suffix: str,
                violations: list[str]) -> None:
    for token in _unique_tokens(_extract_tokens(text)):
        if not _token_supported(token, support):
            violations.append(_token_violation(label, token, suffix))
    for word, value in _spelled_numbers(text):
        if value not in support.counts:
            violations.append(
                f"{label} number word '{word}' {suffix}")


def _normalise_ids(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    identifiers: list[str] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            continue
        identifier = str(item).strip()
        if identifier and identifier not in identifiers:
            identifiers.append(identifier)
    return identifiers


def _bare_id(identifier: str, prefix: str) -> str:
    """Accept both ``artifact:<id>`` and the bare registry id."""
    text = str(identifier or "").strip()
    return text[len(prefix):] if text.startswith(prefix) else text


def _catalogue(value: Sequence[str] | None) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        return {value.strip()} if value.strip() else set()
    identifiers: set[str] = set()
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            continue
        identifier = str(item).strip()
        if identifier:
            identifiers.add(identifier)
    return identifiers


def _findings(result: Mapping[str, Any]) -> list[Any]:
    value = result.get("findings")
    return list(value) if isinstance(value, list) else []


def _finding_problems(
    label: str,
    text: str,
    support: _Support,
    domains: set[str],
    domain_ids: Mapping[str, list[str]],
) -> list[str]:
    problems: list[str] = []
    _check_text(label, text, support,
                "is not present in its cited evidence", problems)
    # "No approval was created" is a statement about this run's side effects,
    # not a claim about the approvals domain or a request for approval.
    domain_text = _ACTION_DISCLAIMER_RE.sub(" ", str(text or ""))
    for domain in sorted(_named_domains(domain_text)):
        if domain in domains:
            continue
        if not domain_ids.get(domain) and _is_gap_statement(text):
            continue
        available = sorted(set(domain_ids.get(domain, [])))[:4]
        hint = (
            "; available ids: " + ", ".join(available)
            if available else
            "; no evidence from that domain exists in this run"
        )
        problems.append(
            f"{label} names domain '{domain}' but cites no "
            f"evidence from that domain{hint}")
    return problems


def _rebind_finding(
    text: str,
    occurrences: Sequence[_Occurrence],
    domain_ids: Mapping[str, list[str]],
) -> list[str] | None:
    """Find the evidence ids that actually support a finding's claims.

    A weak model sometimes copies the right fact under the wrong id (the
    overview id for a proactive attendance line, or the clinic id for a
    policy quote). The claim is still grounded in the run. Select the smallest
    greedy set of real occurrences that covers every date, number, clause and
    named domain in the finding; return ``None`` when no such set exists.
    """
    tokens = _unique_tokens(_extract_tokens(text))
    words = _spelled_numbers(text)
    named = _named_domains(_ACTION_DISCLAIMER_RE.sub(" ", str(text or "")))
    if not tokens and not words and not named:
        return None

    support = _Support()
    domains: set[str] = set()
    selected: list[_Occurrence] = []
    remaining_tokens = list(tokens)
    remaining_words = list(words)
    remaining_domains = {
        domain for domain in named
        if domain_ids.get(domain) or not _is_gap_statement(text)
    }
    # A finding that names a domain may only borrow evidence from that domain.
    # Otherwise two unrelated sources could jointly "support" a cross-domain
    # claim (roster count + attendance domain) that neither supports alone.
    candidates = (
        [occurrence for occurrence in occurrences
         if occurrence.domains & named]
        if named else list(occurrences)
    )
    if not candidates:
        return None

    while remaining_tokens or remaining_words or remaining_domains:
        best: _Occurrence | None = None
        best_score = 0
        for occurrence in candidates:
            if occurrence in selected:
                continue
            score = sum(
                1 for token in remaining_tokens
                if _token_supported(token, occurrence.support))
            score += sum(
                1 for _word, value in remaining_words
                if value in occurrence.support.counts)
            score += len(remaining_domains & occurrence.domains)
            if score > best_score:
                best, best_score = occurrence, score
        if best is None or best_score <= 0:
            return None
        selected.append(best)
        support.merge(best.support)
        domains |= best.domains
        remaining_tokens = [
            token for token in remaining_tokens
            if not _token_supported(token, support)
        ]
        remaining_words = [
            (word, value) for word, value in remaining_words
            if value not in support.counts
        ]
        remaining_domains = {
            domain for domain in remaining_domains if domain not in domains
        }

    identifiers: list[str] = []
    for occurrence in selected:
        if occurrence.evidence_id not in identifiers:
            identifiers.append(occurrence.evidence_id)
    if not identifiers:
        return None
    if _finding_problems(
            "finding", text, support, domains, domain_ids):
        return None
    return identifiers


def verify_result_grounding(
    *,
    answer: str,
    result: Mapping[str, Any],
    steps: Sequence[Mapping[str, Any]],
    artifact_ids: Sequence[str] | None = None,
    proposal_ids: Sequence[str] | None = None,
    as_of: str | None = None,
) -> tuple[bool, list[str]]:
    """Verify that a final result is grounded in executed evidence.

    ``steps`` accepts both in-memory history items and persisted
    ``agent_steps`` rows; only rows with ``status == 'EXECUTED'`` are read.
    ``artifact_ids`` and ``proposal_ids`` are the catalogues of identifiers
    this run actually produced.  Pass ``None`` to skip that validation.
    ``as_of`` is the run's own timestamp: its date may appear in the answer as
    provenance, but it never supports a finding or an invented school date.

    Returns ``(ok, violations)``.  Violations are bounded, deterministic and
    PII-scrubbed; they never repeat the finding's prose.
    """
    result_map = result if isinstance(result, Mapping) else {}
    violations: list[str] = []

    occurrences = _occurrences(steps)
    by_id: dict[str, list[_Occurrence]] = {}
    domain_ids: dict[str, list[str]] = {}
    for occurrence in occurrences:
        by_id.setdefault(occurrence.evidence_id, []).append(occurrence)
        for domain in occurrence.domains:
            bucket = domain_ids.setdefault(domain, [])
            if occurrence.evidence_id not in bucket:
                bucket.append(occurrence.evidence_id)
    run_support = _merge_support(occurrences)
    if as_of:
        # The timestamp may be ISO with a literal ``T``; the token regex needs
        # a boundary, so read the leading YYYY-MM-DD directly.
        match = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(as_of))
        if match:
            parsed = _safe_date(match.group(1), match.group(2), match.group(3))
            if parsed is not None:
                run_support.dates.add(parsed)
                # "Today", "tomorrow" and "yesterday" are calendar context,
                # not school facts. Adjacent dates are therefore admissible in
                # narrative fields; a finding still has to cite its own date.
                run_support.dates.add(parsed - timedelta(days=1))
                run_support.dates.add(parsed + timedelta(days=1))

    for index, item in enumerate(_findings(result_map)):
        label = f"finding[{index}]"
        if isinstance(item, str):
            violations.append(
                f"{label} is unstructured text without evidence_ids")
            continue
        if not isinstance(item, Mapping):
            violations.append(
                f"{label} is not an object with evidence_ids")
            continue

        text = item.get("text") or item.get("finding") or ""
        cited = _normalise_ids(item.get("evidence_ids"))
        if not cited:
            violations.append(f"{label} has no evidence_ids")
            continue

        resolved: list[str] = []
        for evidence_id in cited:
            if evidence_id not in by_id:
                violations.append(
                    f"{label} cites unknown evidence id "
                    f"'{_short(evidence_id)}'")
            else:
                resolved.append(evidence_id)
        if not resolved:
            continue

        support = _merge_support(
            [occurrence for evidence_id in resolved
             for occurrence in by_id[evidence_id]])
        domains: set[str] = set()
        for evidence_id in resolved:
            for occurrence in by_id[evidence_id]:
                domains |= occurrence.domains

        problems = _finding_problems(label, text, support, domains, domain_ids)
        if problems:
            # The claim may be real but bound to the wrong id. Rebinding is a
            # citation correction, never a text correction: every token and
            # domain must still be covered by the selected evidence.
            rebound = _rebind_finding(text, occurrences, domain_ids)
            if rebound:
                rebound_occurrences = [
                    occurrence for evidence_id in rebound
                    for occurrence in by_id[evidence_id]
                ]
                rebound_support = _merge_support(rebound_occurrences)
                rebound_domains: set[str] = set()
                for occurrence in rebound_occurrences:
                    rebound_domains |= occurrence.domains
                if not _finding_problems(
                        label, text, rebound_support, rebound_domains,
                        domain_ids):
                    item["evidence_ids"] = rebound
                    raw_findings = result_map.get("findings")
                    if (isinstance(raw_findings, list)
                            and index < len(raw_findings)
                            and isinstance(raw_findings[index], dict)):
                        raw_findings[index]["evidence_ids"] = rebound
                    problems = []
        violations.extend(problems)

    for field_name, singular in (
        ("interpretations", "interpretation"),
        ("recommendations", "recommendation"),
    ):
        values = result_map.get(field_name)
        if not isinstance(values, list):
            continue
        for index, value in enumerate(values):
            if not isinstance(value, str):
                continue
            _check_text(f"{singular}[{index}]", value, run_support,
                        "has no evidence anywhere in the run", violations)

    answer_text = str(answer or "").strip()
    if not answer_text:
        violations.append("answer is empty")
    else:
        _check_text("answer", answer_text, run_support,
                    "has no evidence anywhere in the run", violations)
        run_domains = {
            domain
            for occurrence in occurrences
            for domain in occurrence.domains
        }
        violations.extend(_answer_domain_problems(answer_text, run_domains))

    if artifact_ids is not None:
        catalogue = {
            _bare_id(identifier, "artifact:")
            for identifier in _catalogue(artifact_ids)
        }
        for identifier in _normalise_ids(result_map.get("artifact_ids")):
            if _bare_id(identifier, "artifact:") not in catalogue:
                violations.append(
                    f"artifact id '{_short(identifier)}' was not produced "
                    f"by this run")

    if proposal_ids is not None:
        catalogue = {
            _bare_id(_bare_id(identifier, "approval:"), "proposal:")
            for identifier in _catalogue(proposal_ids)
        }
        for identifier in _normalise_ids(result_map.get("proposal_ids")):
            if (_bare_id(_bare_id(identifier, "approval:"), "proposal:")
                    not in catalogue):
                violations.append(
                    f"proposal id '{_short(identifier)}' was not produced "
                    f"by this run")

    cleaned: list[str] = []
    seen: set[str] = set()
    for violation in violations:
        text = _clean(violation)
        if text and text not in seen:
            seen.add(text)
            cleaned.append(text)
    return not cleaned, cleaned[:MAX_VIOLATIONS]


__all__ = ["MAX_VIOLATIONS", "verify_result_grounding"]
