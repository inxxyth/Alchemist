"""P2.7 — bilingual AR/EN refusals, templates, policy citations and GST dates."""

from __future__ import annotations

import pytest

from agent_core.refusal import (
    is_bare_machine_code,
    refuse,
    refusal_message,
    supported_codes,
)
from alan_platform.i18n import (
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    bilingual_text,
    direction,
    fit_text,
    format_local_datetime,
    format_policy_citation,
    is_rtl,
    render_parent_template,
    resolve_locale,
)
from evals.phase0.helpers import Clock
from evals.synthetic import AS_OF

ARABIC_RANGE = range(0x0600, 0x06FF)


def _has_arabic(text: str) -> bool:
    return any(ord(ch) in ARABIC_RANGE for ch in text)


def test_all_refusal_codes_have_arabic_plain_language_messages_without_machine_codes():
    assert SUPPORTED_LOCALES == ("en", "ar")
    codes = supported_codes()
    assert len(codes) >= 20
    for code in codes:
        en = refusal_message(code)
        ar = refusal_message(code, locale="ar")
        assert en != ar
        assert _has_arabic(ar), code
        assert code not in ar
        assert is_bare_machine_code(ar) is False
        assert is_bare_machine_code(en) is False
        # Unknown locale falls back to English default.
        assert refusal_message(code, locale="fr") == en
    envelope = refuse(
        "STALE_DATA",
        locale="ar",
        missing=["مزامنة الحضور الحديثة"],
        next_steps=["تحديث المزامنة ثم المحاولة مرة أخرى"],
        detail="لن أحسب من بيانات قديمة.",
    )
    assert envelope.code == "STALE_DATA"
    assert _has_arabic(envelope.message)
    assert "STALE_DATA" not in envelope.message
    assert "المطلوب: مزامنة الحضور الحديثة" in envelope.message
    assert "ما يمكنك تجربته: تحديث المزامنة ثم المحاولة مرة أخرى" in envelope.message
    assert "What's missing" not in envelope.message
    assert is_bare_machine_code(envelope.message) is False
    # English default labels remain unchanged.
    english = refuse("STALE_DATA", missing=["fresh sync"], next_steps=["refresh sync"])
    assert "What's missing: fresh sync." in english.message
    assert "What you can try: refresh sync." in english.message


def test_locale_defaults_direction_bilingual_text_and_gst_date_formatting():
    assert DEFAULT_LOCALE == "en"
    assert resolve_locale(None) == "en"
    assert resolve_locale("en-AE") == "en"
    assert resolve_locale("fr") == "en"
    assert resolve_locale("ar") == "ar"
    assert resolve_locale("ar_AE") == "ar"
    assert direction("ar") == "rtl" and is_rtl("ar") is True
    assert direction("en") == "ltr" and is_rtl("en") is False
    assert bilingual_text("Hello", "مرحبا", "en") == "Hello"
    assert bilingual_text("Hello", "مرحبا", "ar") == "مرحبا"
    assert bilingual_text("Hello", "مرحبا", None) == "Hello"
    en = format_local_datetime(AS_OF, locale="en")
    ar = format_local_datetime(AS_OF.isoformat(), locale="ar")
    assert "10 Dec 2026" in en and "14:00 GST (UTC+04:00)" in en
    assert _has_arabic(ar) and "14:00" in ar and "UTC+04:00" in ar
    assert "ديسمبر" in ar
    with pytest.raises(ValueError):
        format_local_datetime("2026-12-10T14:00:00")
    # A UTC instant is converted into Dubai local time.
    utc_iso = "2026-12-10T10:00:00+00:00"
    assert format_local_datetime(utc_iso, locale="en") == "10 Dec 2026, 14:00 GST (UTC+04:00)"


def test_policy_citation_display_templates_and_rtl_safe_truncation():
    citation = {
        "source": "synthetic-moe",
        "revision": "2026.1",
        "effective_date": "2026-09-01",
        "document_id": "policy-syn-attendance",
        "clause_id": "clause-1",
        "snapshot_id": "snap-syn-001",
    }
    en = format_policy_citation(citation, locale="en")
    ar = format_policy_citation(citation, locale="ar")
    assert "Source: synthetic-moe" in en
    assert "Revision: 2026.1" in en
    assert "Effective: 2026-09-01" in en
    assert "Clause: clause-1" in en
    assert "المصدر: synthetic-moe" in ar
    assert "المراجعة: 2026.1" in ar
    assert "تاريخ السريان: 2026-09-01" in ar
    assert "البند: clause-1" in ar
    assert ar != en
    with pytest.raises(ValueError):
        format_policy_citation({"source": "only-source"})
    with pytest.raises(TypeError):
        format_policy_citation("not-a-citation")  # type: ignore[arg-type]

    values = {
        "school_name": "Synthetic School",
        "family_label": "Synthetic Family",
        "details": "Review the attendance record.",
    }
    en_template = render_parent_template("attendance_notice", locale="en", values=values)
    ar_template = render_parent_template(
        "attendance_notice",
        locale="ar",
        values={
            "school_name": "مدرسة تجريبية",
            "family_label": "أسرة تجريبية",
            "details": "يرجى مراجعة سجل الحضور.",
        },
    )
    assert en_template["locale"] == "en" and en_template["direction"] == "ltr"
    assert "Attendance notice" in en_template["subject"]
    assert "Synthetic School" in en_template["subject"]
    assert ar_template["locale"] == "ar" and ar_template["direction"] == "rtl"
    assert _has_arabic(ar_template["subject"])
    assert _has_arabic(ar_template["body"])
    assert "attendance_notice" not in ar_template["subject"]
    assert "attendance_notice" not in ar_template["body"]
    with pytest.raises(KeyError):
        render_parent_template("unknown_template", locale="ar", values={})
    with pytest.raises(ValueError):
        render_parent_template("attendance_notice", locale="ar", values={"school_name": "x"})

    long_en = "A very long attendance heading that must be clipped safely"
    clipped_en = fit_text(long_en, 20, locale="en")
    assert len(clipped_en) <= 20 and clipped_en.endswith("…")
    long_ar = "عنوان طويل جدًا يحتاج إلى اختصار حتى لا يفيض في الواجهة"
    clipped_ar = fit_text(long_ar, 18, locale="ar")
    assert len(clipped_ar) <= 18 and clipped_ar.startswith("…")
    assert fit_text("short", 10, locale="ar") == "short"
