"""Arabic script detection and localized refusal labels.

The concierge and the evidence builder share one deterministic detector so an
Arabic question gets an Arabic refusal label without translating any school
fact, clause or count.  This module has no I/O and no model call.
"""

from __future__ import annotations

import re

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")

#: Closed refusal labels.  The code remains the contract; only the human
#: sentence is localized.  A missing code falls back to the generic sentence.
_ARABIC_REFUSAL_REASONS = {
    "NO_EVIDENCE": "لا توجد أدلة مقبولة لهذا السؤال.",
    "CROSS_SCHOOL_DENIED": "هذا السؤال يخص مدرسة أخرى؛ لا يمكن الإجابة عنه.",
    "TOOL_FAILURE_BUDGET": "تعذّر إكمال الأدلة بعد تكرار فشل الأداة.",
    "BUDGET_EXCEEDED": "توقف التشغيل قبل إنتاج إجابة موثّقة.",
}

_ARABIC_FALLBACK_REASON = "تعذّر إنتاج إجابة موثّقة من بيانات المدرسة."


def has_arabic(text: object) -> bool:
    """True when ``text`` contains Arabic script."""
    return bool(_ARABIC_RE.search(str(text or "")))


def arabic_refusal_reason(code: object, fallback: object = "") -> str:
    """Localized refusal sentence for ``code``.

    ``fallback`` is used only when the code is not in the closed map and it is
    already Arabic; otherwise the generic Arabic sentence is returned.  The
    fallback is never machine-translated.
    """
    key = str(code or "NO_EVIDENCE")
    if key in _ARABIC_REFUSAL_REASONS:
        return _ARABIC_REFUSAL_REASONS[key]
    text = str(fallback or "").strip()
    if text and has_arabic(text):
        return text
    return _ARABIC_FALLBACK_REASON


__all__ = ["arabic_refusal_reason", "has_arabic"]
