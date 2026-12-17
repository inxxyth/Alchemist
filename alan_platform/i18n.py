"""P2.7 bilingual AR/EN helpers: direction, templates, policy citations, dates."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo

SUPPORTED_LOCALES = ("en", "ar")
DEFAULT_LOCALE = "en"
RTL_LOCALES = frozenset({"ar"})

_EN_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_AR_MONTHS = (
    "يناير",
    "فبراير",
    "مارس",
    "أبريل",
    "مايو",
    "يونيو",
    "يوليو",
    "أغسطس",
    "سبتمبر",
    "أكتوبر",
    "نوفمبر",
    "ديسمبر",
)

_PARENT_TEMPLATES: dict[str, dict[str, dict[str, str]]] = {
    "attendance_notice": {
        "en": {
            "subject": "Attendance notice for {school_name}",
            "body": (
                "{family_label}, our records show an attendance matter that needs "
                "your attention. {details} Please contact the school office if you "
                "have questions."
            ),
        },
        "ar": {
            "subject": "إشعار حضور من {school_name}",
            "body": (
                "{family_label}، تشير سجلاتنا إلى وجود مسألة حضور تحتاج إلى "
                "اهتمامكم. {details} يرجى التواصل مع مكتب المدرسة عند وجود أي "
                "استفسار."
            ),
        },
    },
    "fee_reminder": {
        "en": {
            "subject": "School fee reminder for {school_name}",
            "body": (
                "{family_label}, this is a reminder about {details}. Please contact "
                "the finance office to arrange payment or discuss a plan."
            ),
        },
        "ar": {
            "subject": "تذكير بالرسوم المدرسية من {school_name}",
            "body": (
                "{family_label}، هذا تذكير بخصوص {details}. يرجى التواصل مع "
                "المكتب المالي لترتيب الدفع أو مناقشة خطة مناسبة."
            ),
        },
    },
    "clinic_consent_renewal": {
        "en": {
            "subject": "Clinic consent renewal for {school_name}",
            "body": (
                "{family_label}, please renew the clinic consent record for "
                "{details}. Contact the clinic team if you need help."
            ),
        },
        "ar": {
            "subject": "تجديد موافقة العيادة المدرسية من {school_name}",
            "body": (
                "{family_label}، يرجى تجديد سجل موافقة العيادة بخصوص {details}. "
                "تواصلوا مع فريق العيادة عند الحاجة إلى المساعدة."
            ),
        },
    },
}


def resolve_locale(locale: Optional[str]) -> str:
    """English remains the default unless the school locale is Arabic."""
    if not locale:
        return DEFAULT_LOCALE
    normalized = str(locale).strip().lower().replace("_", "-")
    if normalized in (
        "ar",
        "ar-ae",
        "ar-sa",
        "ar-eg",
        "ar-qa",
        "ar-kw",
        "ar-bh",
        "ar-om",
        "ar-gulf",
    ):
        return "ar"
    return "en"


def direction(locale: Optional[str]) -> str:
    return "rtl" if resolve_locale(locale) in RTL_LOCALES else "ltr"


def is_rtl(locale: Optional[str]) -> bool:
    return direction(locale) == "rtl"


def bilingual_text(english: str, arabic: str, locale: Optional[str] = None) -> str:
    if not isinstance(english, str) or not isinstance(arabic, str):
        raise TypeError("bilingual text requires strings")
    if resolve_locale(locale) == "ar":
        return arabic
    return english


def format_local_datetime(
    value: datetime | str,
    *,
    locale: Optional[str] = None,
    timezone: str = "Asia/Dubai",
) -> str:
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"invalid ISO datetime: {value!r}") from exc
    elif isinstance(value, datetime):
        dt = value
    else:
        raise TypeError("value must be a datetime or ISO datetime string")
    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    local = dt.astimezone(ZoneInfo(timezone))
    offset = local.strftime("%z")
    offset_label = f"UTC{offset[:3]}:{offset[3:]}"
    loc = resolve_locale(locale)
    month = (_AR_MONTHS if loc == "ar" else _EN_MONTHS)[local.month - 1]
    if loc == "ar":
        zone_label = "بتوقيت الخليج" if timezone == "Asia/Dubai" else timezone
        return (
            f"{local.day} {month} {local.year}، "
            f"{local.hour:02d}:{local.minute:02d} {zone_label} ({offset_label})"
        )
    zone_label = "GST" if timezone == "Asia/Dubai" else timezone
    return (
        f"{local.day} {month} {local.year}, "
        f"{local.hour:02d}:{local.minute:02d} {zone_label} ({offset_label})"
    )


def format_policy_citation(
    citation: Any, *, locale: Optional[str] = None
) -> str:
    if hasattr(citation, "to_dict"):
        data = dict(citation.to_dict())
    elif isinstance(citation, Mapping):
        data = dict(citation)
    else:
        raise TypeError("citation must be a mapping or citeable object")
    for required in ("source", "revision", "effective_date"):
        if not str(data.get(required, "")).strip():
            raise ValueError(f"policy citation requires {required}")
    loc = resolve_locale(locale)
    labels = (
        {
            "source": "المصدر",
            "revision": "المراجعة",
            "effective": "تاريخ السريان",
            "clause": "البند",
            "document": "الوثيقة",
            "snapshot": "النسخة",
            "sep": " • ",
        }
        if loc == "ar"
        else {
            "source": "Source",
            "revision": "Revision",
            "effective": "Effective",
            "clause": "Clause",
            "document": "Document",
            "snapshot": "Snapshot",
            "sep": " • ",
        }
    )
    parts = [
        f"{labels['source']}: {data['source']}",
        f"{labels['revision']}: {data['revision']}",
        f"{labels['effective']}: {data['effective_date']}",
    ]
    if str(data.get("clause_id", "")).strip():
        parts.append(f"{labels['clause']}: {data['clause_id']}")
    if str(data.get("document_id", "")).strip():
        parts.append(f"{labels['document']}: {data['document_id']}")
    if str(data.get("snapshot_id", "")).strip():
        parts.append(f"{labels['snapshot']}: {data['snapshot_id']}")
    return labels["sep"].join(parts)


def render_parent_template(
    template_id: str,
    *,
    locale: Optional[str] = None,
    values: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    if template_id not in _PARENT_TEMPLATES:
        raise KeyError(f"unknown bilingual template: {template_id!r}")
    loc = resolve_locale(locale)
    template = _PARENT_TEMPLATES[template_id][loc]
    context = dict(values or {})
    try:
        subject = template["subject"].format_map(context)
        body = template["body"].format_map(context)
    except KeyError as exc:
        raise ValueError(f"missing template value: {exc.args[0]}") from exc
    if template_id in body or template_id in subject:
        raise ValueError("machine template id must not leak into user-facing text")
    return {
        "template_id": template_id,
        "locale": loc,
        "direction": direction(loc),
        "subject": subject,
        "body": body,
    }


def fit_text(text: str, max_chars: int, *, locale: Optional[str] = None) -> str:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if len(text) <= max_chars:
        return text
    if max_chars == 1:
        return "…"
    if is_rtl(locale):
        return "…" + text[-(max_chars - 1) :]
    return text[: max_chars - 1] + "…"
