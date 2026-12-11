"""Handwritten Arabic scan triage — legibility and CER estimation.

Lunero-class vendors claim handwritten Arabic grading without publishing scan
triage or error rates. This module computes the step before OCR: is the scan
clean enough to grade automatically, or must a human triage it?

The deterministic scorer inspects physical-script flags supplied by the scan
pipeline (crossed-out ratio, margin overflow, multiple handwriting styles,
stripped diacritics, contrast). When an image payload is present and external
inference is enabled, the same task is offered to the vision model tier; any
failure returns the deterministic result with the identical schema.
"""

from __future__ import annotations

from typing import Any, Optional

from llm_client import TASK_VISION_SANITY, get_llm

MANUAL_CER_THRESHOLD = 0.08
MANUAL_LEGIBILITY_THRESHOLD = 0.80
MANUAL_CROSSED_OUT_THRESHOLD = 0.30


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _deterministic_triage(scan_metadata: dict[str, Any]) -> dict[str, Any]:
    meta = scan_metadata if isinstance(scan_metadata, dict) else {}
    crossed = _clamp(_num(meta.get("crossed_out_ratio")))
    margin = _clamp(_num(meta.get("margin_overflow")))
    multi = bool(meta.get("multi_handwriting_detected"))
    diacritics = bool(meta.get("diacritics_stripped"))
    contrast = _clamp(_num(meta.get("contrast_score"), 1.0))
    arabic = bool(meta.get("arabic_script_flag", True))
    page_count = max(1, int(_num(meta.get("page_count"), 1)))

    cer = 0.015
    cer += crossed * 0.28
    cer += margin * 0.06
    cer += 0.07 if multi else 0.0
    cer += 0.045 if diacritics else 0.0
    cer += (1.0 - contrast) * 0.14
    cer += 0.012 if arabic else 0.0
    cer += min(0.05, max(0, page_count - 1) * 0.01)
    cer = round(_clamp(cer, 0.0, 0.95), 4)

    legibility = _clamp(1.0 - (cer * 2.25) - (crossed * 0.12)
                        - (0.10 if multi else 0.0))
    legibility = round(legibility, 4)

    reasons: list[str] = []
    if multi:
        reasons.append("MULTI_HANDWRITING_DETECTED")
    if crossed > MANUAL_CROSSED_OUT_THRESHOLD:
        reasons.append("CROSSED_OUT_RATIO_HIGH")
    if margin > 0.20:
        reasons.append("MARGIN_OVERFLOW")
    if diacritics:
        reasons.append("DIACRITICS_STRIPPED")
    if contrast < 0.55:
        reasons.append("LOW_CONTRAST")
    if cer > MANUAL_CER_THRESHOLD:
        reasons.append("OCR_CER_HIGH_RISK")
    if legibility < MANUAL_LEGIBILITY_THRESHOLD:
        reasons.append("SCAN_LEGIBILITY_LOW")

    manual = bool(
        multi
        or crossed > MANUAL_CROSSED_OUT_THRESHOLD
        or cer > MANUAL_CER_THRESHOLD
        or legibility < MANUAL_LEGIBILITY_THRESHOLD
    )
    confidence = round(_clamp(1.0 - cer - (0.1 if manual else 0.0)), 4)
    return {
        "ocr_cer_estimate": cer,
        "cer_estimate": cer,
        "scan_legibility": legibility,
        "manual_triage_required": manual,
        "manual_review_required": manual,
        "triage_required": manual,
        "triage_reasons": reasons,
        "estimated_grade_confidence": confidence,
        "arabic_script_flag": arabic,
        "engine": "deterministic_heuristic",
    }


def evaluate_handwritten_scan(scan_metadata: dict[str, Any],
                              *, school_id: Optional[str] = None
                              ) -> dict[str, Any]:
    """Estimate Arabic handwritten-script CER and whether a human must triage.

    Returns a stable schema with ``ocr_cer_estimate``, ``scan_legibility``,
    ``manual_triage_required`` and ``triage_reasons``. With
    ``MSOE_LLM_EXTERNAL=off`` no provider call is made.

    ``school_id`` is the authenticated tenant (never a metadata field), used
    only to make the LLM client's egress scrub roster-aware. Absent means the
    choke falls back to hard-identifier scrubbing.
    """
    fallback = _deterministic_triage(scan_metadata)
    meta = scan_metadata if isinstance(scan_metadata, dict) else {}
    has_image = bool(
        meta.get("image_payload") or meta.get("image_base64")
        or meta.get("scan_image_uri")
    )
    if not has_image:
        return fallback

    system = (
        "You are a UAE school assessment scan-triage engine. Return STRICT "
        "JSON only. Estimate Arabic handwritten OCR character error rate and "
        "legibility from the supplied metadata; never invent student identity."
    )
    user = (
        "Assess whether this script needs human grading triage. Schema:\n"
        '{"ocr_cer_estimate": number 0..1, "scan_legibility": number 0..1, '
        '"manual_triage_required": boolean, "triage_reasons": [string]}\n\n'
        f"SCAN_METADATA:\n{meta}"
    )
    result = get_llm().chat_json(
        system,
        user,
        required_keys=("ocr_cer_estimate", "scan_legibility", "manual_triage_required"),
        fallback_fn=lambda: fallback,
        task_tier=TASK_VISION_SANITY,
        **({"school_id": school_id} if school_id else {}),
    )
    try:
        cer = round(_clamp(float(result.get("ocr_cer_estimate"))), 4)
        legibility = round(_clamp(float(result.get("scan_legibility"))), 4)
    except (TypeError, ValueError):
        return fallback
    reasons = result.get("triage_reasons")
    if not isinstance(reasons, list):
        reasons = fallback["triage_reasons"]
    manual = bool(result.get("manual_triage_required")) or fallback["manual_triage_required"]
    return {
        "ocr_cer_estimate": cer,
        "cer_estimate": cer,
        "scan_legibility": legibility,
        "manual_triage_required": manual,
        "manual_review_required": manual,
        "triage_required": manual,
        "triage_reasons": [str(r) for r in reasons],
        "estimated_grade_confidence": round(_clamp(1.0 - cer), 4),
        "arabic_script_flag": bool(meta.get("arabic_script_flag", True)),
        "engine": "vision_model" if reason_is_model(result) else "deterministic_heuristic",
    }


def reason_is_model(result: dict[str, Any]) -> bool:
    """True when the payload did not come from the deterministic fallback."""
    return "engine" not in result or result.get("engine") != "deterministic_heuristic"
