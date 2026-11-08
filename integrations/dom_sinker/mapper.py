"""Portal selector profiles and DOM field resolution for the visual sinker.

The four audited portals do not offer public write APIs. Their field names and
CSS classes also drift between releases. This module keeps a versioned selector
profile per portal and resolves canonical payload keys against an HTML snapshot:
an exact selector wins; otherwise a token/label heuristic proposes a field. The
resolved field set is what :mod:`integrations.dom_sinker.sinker` verifies before
a Save click is ever allowed.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

from llm_client import TASK_VISION_SANITY, external_inference_allowed, get_llm

_PORTAL_FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "portals"


def default_portal_html(portal_target: str) -> str:
    """Return the built-in portal HTML snapshot fixture for ``portal_target``."""
    target = str(portal_target or "").strip().lower()
    path = _PORTAL_FIXTURES_DIR / f"{target}.html"
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return ""


class DOMParityMismatchError(RuntimeError):
    """A populated DOM field did not read back the approved payload value."""

    def __init__(self, message: str, *, mismatches: Optional[list[dict[str, Any]]] = None,
                 portal_target: str = "", action_id: str = "") -> None:
        super().__init__(message)
        self.mismatches = mismatches or []
        self.portal_target = portal_target
        self.action_id = action_id


# Canonical field -> ordered selector candidates + heuristic tokens.
# Selector syntax is intentionally small: tag[attr='value'] or #id.
PORTAL_SELECTOR_MAPS: dict[str, dict[str, dict[str, Any]]] = {
    "adek_esis": {
        "student_id": {
            "selectors": ["input[name='studentId']", "input[name='emisId']", "#studentId"],
            "tokens": ["student", "emis", "pupil", "learner"],
        },
        "source_student_id": {
            "selectors": ["input[name='emisId']", "input[name='studentId']"],
            "tokens": ["student", "emis", "pupil"],
        },
        "attendance_date": {
            "selectors": ["input[name='attendanceDate']", "input[name='date']", "#attendanceDate"],
            "tokens": ["attendance", "date", "absent"],
        },
        "status": {
            "selectors": ["select[name='attendanceStatus']", "select[name='status']", "#status"],
            "tokens": ["status", "attendance", "present", "absent"],
        },
        "minutes_present": {
            "selectors": ["input[name='minutesPresent']", "input[name='minutes']"],
            "tokens": ["minutes", "present", "duration"],
        },
        "grade_level": {
            "selectors": ["select[name='gradeLevel']", "input[name='gradeLevel']"],
            "tokens": ["grade", "year", "class"],
        },
        "course_code": {
            "selectors": ["input[name='courseCode']", "select[name='courseCode']"],
            "tokens": ["course", "subject", "code"],
        },
        "raw_score": {
            "selectors": ["input[name='mark']", "input[name='score']", "#mark"],
            "tokens": ["mark", "score", "result"],
        },
        "max_score": {
            "selectors": ["input[name='maxMark']", "input[name='total']"],
            "tokens": ["max", "total", "out of"],
        },
        "notes": {
            "selectors": ["textarea[name='notes']", "textarea[name='comments']"],
            "tokens": ["notes", "comment", "remark"],
        },
    },
    "adek_pass": {
        "student_id": {
            "selectors": ["input[name='studentId']", "input[name='pupilId']"],
            "tokens": ["student", "pupil", "emis"],
        },
        "source_student_id": {
            "selectors": ["input[name='emisId']", "input[name='studentId']"],
            "tokens": ["student", "emis", "pupil"],
        },
        "sen_category": {
            "selectors": ["select[name='senCategory']", "select[name='category']"],
            "tokens": ["sen", "category", "determination", "need"],
        },
        "iep_status": {
            "selectors": ["select[name='iepStatus']", "input[name='iepStatus']"],
            "tokens": ["iep", "plan", "status"],
        },
        "individual_assistant_hours": {
            "selectors": ["input[name='assistantHours']", "input[name='iaHours']"],
            "tokens": ["assistant", "hours", "ia", "support"],
        },
        "accommodations": {
            "selectors": ["textarea[name='accommodations']", "textarea[name='support']"],
            "tokens": ["accommodation", "support", "adjustment"],
        },
        "tier": {
            "selectors": ["select[name='supportTier']", "select[name='tier']"],
            "tokens": ["tier", "level", "support"],
        },
        "notes": {
            "selectors": ["textarea[name='notes']", "textarea[name='comments']"],
            "tokens": ["notes", "comment", "remark"],
        },
    },
    "phoenix_rise": {
        "student_id": {
            "selectors": ["input[name='pupilId']", "input[name='studentId']"],
            "tokens": ["pupil", "student", "rise"],
        },
        "source_student_id": {
            "selectors": ["input[name='pupilId']", "input[name='studentId']"],
            "tokens": ["pupil", "student", "id"],
        },
        "attendance_date": {
            "selectors": ["input[name='attendanceDate']", "input[name='date']"],
            "tokens": ["attendance", "date", "register"],
        },
        "status": {
            "selectors": ["select[name='attendanceCode']", "select[name='status']"],
            "tokens": ["status", "code", "attendance"],
        },
        "pastoral_note": {
            "selectors": ["textarea[name='pastoralNote']", "textarea[name='notes']"],
            "tokens": ["pastoral", "note", "welfare"],
        },
        "notes": {
            "selectors": ["textarea[name='notes']", "textarea[name='comments']"],
            "tokens": ["notes", "comment", "remark"],
        },
    },
    "moe_spea_portal": {
        "student_id": {
            "selectors": ["input[name='studentId']", "input[name='moeId']"],
            "tokens": ["student", "moe", "pupil"],
        },
        "source_student_id": {
            "selectors": ["input[name='moeId']", "input[name='studentId']"],
            "tokens": ["moe", "student", "id"],
        },
        "attendance_date": {
            "selectors": ["input[name='attendanceDate']", "input[name='date']"],
            "tokens": ["attendance", "date"],
        },
        "status": {
            "selectors": ["select[name='attendanceStatus']", "select[name='status']"],
            "tokens": ["status", "attendance"],
        },
        "grade_level": {
            "selectors": ["select[name='gradeLevel']", "input[name='gradeLevel']"],
            "tokens": ["grade", "year", "class"],
        },
        "course_code": {
            "selectors": ["input[name='courseCode']", "select[name='subject']"],
            "tokens": ["course", "subject"],
        },
        "raw_score": {
            "selectors": ["input[name='mark']", "input[name='score']"],
            "tokens": ["mark", "score", "result"],
        },
        "max_score": {
            "selectors": ["input[name='maxMark']", "input[name='total']"],
            "tokens": ["max", "total"],
        },
        "notes": {
            "selectors": ["textarea[name='notes']", "textarea[name='comments']"],
            "tokens": ["notes", "comment", "remark"],
        },
    },
}

PORTAL_TARGETS = tuple(PORTAL_SELECTOR_MAPS)

# Payload keys that control the sinker, not portal form fields.
_CONTROL_PAYLOAD_KEYS = frozenset({
    "school_id", "portal_target", "action_id", "idempotency_key",
    "basis", "source", "notes_meta", "student_name", "previous_status",
    "reason", "message_text", "language", "excuse_validation",
    "pass_sync_status", "iep_review_date", "anomaly_reasons", "sla_due_at",
    "assessment_ref", "source_system",
})


class _DOMCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[dict[str, Any]] = []
        self._label_for: Optional[str] = None
        self._label_text: list[str] = []
        self.labels: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        data = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if tag.lower() == "label":
            self._label_for = data.get("for") or None
            self._label_text = []
        if tag.lower() in {"input", "select", "textarea", "button"}:
            self.elements.append({
                "tag": tag.lower(),
                "name": data.get("name", ""),
                "id": data.get("id", ""),
                "type": data.get("type", ""),
                "value": data.get("value", ""),
                "placeholder": data.get("placeholder", ""),
                "aria_label": data.get("aria-label", ""),
            })

    def handle_data(self, data: str) -> None:
        if self._label_for is not None:
            self._label_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "label" and self._label_for is not None:
            self.labels[self._label_for] = " ".join(self._label_text).strip()
            self._label_for = None
            self._label_text = []


def _parse_dom(html_snapshot: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    parser = _DOMCollector()
    try:
        parser.feed(str(html_snapshot or ""))
    except Exception:
        pass
    for element in parser.elements:
        label = parser.labels.get(element["id"]) or parser.labels.get(element["name"]) or ""
        element["label"] = label
    return parser.elements, parser.labels


def _selector_matches(element: dict[str, Any], selector: str) -> bool:
    text = selector.strip()
    by_name = re.fullmatch(r"(input|select|textarea|button)\[name=['\"]([^'\"]+)['\"]\]", text)
    if by_name:
        return (element["tag"] == by_name.group(1)
                and element["name"] == by_name.group(2))
    by_id = re.fullmatch(r"#([A-Za-z0-9_\-]+)", text)
    if by_id:
        return element["id"] == by_id.group(1)
    return False


def _element_selector(element: dict[str, Any]) -> str:
    if element.get("name"):
        return f"{element['tag']}[name='{element['name']}']"
    if element.get("id"):
        return f"#{element['id']}"
    return element.get("tag", "input")


def _field_tokens(key: str, profile: dict[str, Any]) -> list[str]:
    tokens = [t for t in re.split(r"[^a-z0-9]+", key.lower()) if t]
    tokens.extend(str(t).lower() for t in profile.get("tokens") or [])
    return list(dict.fromkeys(tokens))


def _heuristic_match(elements: list[dict[str, Any]], key: str,
                     profile: dict[str, Any]) -> Optional[dict[str, Any]]:
    tokens = _field_tokens(key, profile)
    best: Optional[tuple[int, dict[str, Any]]] = None
    for element in elements:
        haystack = " ".join([
            element.get("name", ""), element.get("id", ""),
            element.get("label", ""), element.get("placeholder", ""),
            element.get("aria_label", ""),
        ]).lower()
        norm = re.sub(r"[^a-z0-9]+", " ", haystack)
        score = sum(1 for token in tokens if token in norm)
        if score and (best is None or score > best[0]):
            best = (score, element)
    return best[1] if best else None


def _vlm_or_heuristic_match(elements: list[dict[str, Any]], key: str,
                            profile: dict[str, Any],
                            portal_target: str) -> tuple[Optional[dict[str, Any]], str]:
    """Resolve shifted DOM classes via TASK_VISION_SANITY with heuristic fallback."""
    heuristic = _heuristic_match(elements, key, profile)
    fallback_sel = _element_selector(heuristic) if heuristic is not None else ""
    if not external_inference_allowed():
        return heuristic, ("heuristic_fallback" if heuristic is not None else "")
    candidates = [
        {"selector": _element_selector(el), "tag": el.get("tag"),
         "name": el.get("name"), "id": el.get("id"), "label": el.get("label")}
        for el in elements
    ]
    res = get_llm().chat_json(
        "You map a canonical school SIS field key to a portal DOM element selector. "
        "Return STRICT JSON: {\"selector\": string}.",
        f"Portal: {portal_target}\nField key: {key}\nCandidates: {candidates}",
        required_keys=("selector",),
        fallback_fn=lambda: {"selector": fallback_sel, "source": "heuristic"},
        task_tier=TASK_VISION_SANITY,
    )
    chosen_sel = str(res.get("selector") or "").strip()
    if chosen_sel:
        for el in elements:
            if _element_selector(el) == chosen_sel or _selector_matches(el, chosen_sel):
                strategy = ("heuristic_fallback"
                            if res.get("source") == "heuristic"
                            else "vlm_vision_fallback")
                return el, strategy
    return heuristic, ("heuristic_fallback" if heuristic is not None else "")


def resolve_form_fields(html_snapshot: str, portal_target: str,
                        payload: dict[str, Any]) -> dict[str, Any]:
    """Map canonical payload keys to portal DOM selectors.

    Exact profile selectors are preferred. When a portal has renamed a field, a
    VLM / deterministic token-label heuristic resolves it and labels the match
    as ``vlm_vision_fallback`` or ``heuristic_fallback``. A field that cannot
    be found is returned in ``unresolved`` — the sinker must abort rather than
    silently skip it.
    """
    target = str(portal_target or "").strip().lower()
    if target not in PORTAL_SELECTOR_MAPS:
        raise ValueError(
            f"unknown portal_target '{portal_target}' (known: {list(PORTAL_TARGETS)})"
        )
    profile = PORTAL_SELECTOR_MAPS[target]
    elements, _labels = _parse_dom(html_snapshot)
    fields: dict[str, dict[str, Any]] = {}
    unresolved: list[str] = []

    for key, value in (payload or {}).items():
        if key in _CONTROL_PAYLOAD_KEYS or str(key).startswith("_"):
            continue
        field_profile = profile.get(key) or {}
        resolved: Optional[dict[str, Any]] = None
        strategy = ""
        selector = ""
        for candidate in field_profile.get("selectors", []):
            for element in elements:
                if _selector_matches(element, candidate):
                    resolved = element
                    strategy = "exact_selector"
                    selector = candidate
                    break
            if resolved is not None:
                break
        if resolved is None and elements and field_profile:
            fallback_el, fallback_strategy = _vlm_or_heuristic_match(
                elements, key, field_profile, target)
            if fallback_el is not None:
                resolved = fallback_el
                strategy = fallback_strategy
                selector = _element_selector(fallback_el)
        if resolved is None:
            unresolved.append(key)
            continue
        fields[key] = {
            "selector": selector or _element_selector(resolved or {}),
            "dom_name": (resolved or {}).get("name", ""),
            "dom_id": (resolved or {}).get("id", ""),
            "element_tag": (resolved or {}).get("tag", ""),
            "match_strategy": strategy,
            "value": value,
            "existing_value": (resolved or {}).get("value", ""),
        }

    return {
        "portal_target": target,
        "profile_version": "2026.1",
        "dom_element_count": len(elements),
        "fields": fields,
        "selectors": {key: field["selector"] for key, field in fields.items()},
        "values": {key: field["value"] for key, field in fields.items()},
        "unresolved": unresolved,
    }
