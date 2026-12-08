"""Residency proof (Phase 6 / K.7) — the deployment must run where it claims.

Checks that ``MSOE_DATA_REGION`` is set to an allowed UAE Azure region string
and fails loudly if unset or unknown. A public, synthetic-only demo may instead
run in ``eu-central``, but only with ``MSOE_SYNTHETIC_DEMO=on``; that keeps the
UAE requirement for anything that is not explicitly a demo. Wired into
``GET /health`` (``data_region`` + ``residency`` block) and runnable standalone:

    python residency_check.py        # exit 0 = claim holds, exit 1 = loud fail

Allowed values name the Azure UAE geographies — UAE North (Dubai) and
UAE Central (Abu Dhabi) — see
https://azure.microsoft.com/en-us/explore/global-infrastructure/geographies/

This asserts a *configuration* claim, not an infrastructure attestation.
It says the deployment is configured for a UAE region; it does not
certify where any given byte physically resides. See
``docs/compliance/DATA-RESIDENCY.md``.
"""

from __future__ import annotations

import os
import sys

REGION_ENV = "MSOE_DATA_REGION"
#: A public, synthetic-only demo may run outside the UAE, but only when the
#: deployment says so explicitly. Without this flag the check stays UAE-only, so
#: a production deployment cannot quietly pass with EU hosting.
DEMO_FLAG_ENV = "MSOE_SYNTHETIC_DEMO"
# Normalised forms of "UAE North" / "UAE Central" (Azure geography names).
ALLOWED_REGIONS = ("uae-north", "uae-central")
ALLOWED_LABELS = {
    "uae-north": "Azure UAE North (Dubai)",
    "uae-central": "Azure UAE Central (Abu Dhabi)",
}
#: Hosting accepted only with DEMO_FLAG_ENV=on. Synthetic data only.
DEMO_REGIONS = ("eu-central",)
DEMO_LABELS = {
    "eu-central": "Fly Frankfurt (EU) - public synthetic demo",
}


def _normalize(raw: str) -> str:
    return raw.strip().lower().replace("_", "-").replace(" ", "-")


def _demo_enabled() -> bool:
    return os.environ.get(DEMO_FLAG_ENV, "").strip().lower() in {
        "1", "on", "true", "yes",
    }


def check_region(value: str | None = None) -> dict:
    """Return the residency claim as a non-secret dict for /health."""
    raw = value if value is not None else os.environ.get(REGION_ENV, "")
    raw = (raw or "").strip()
    configured = bool(raw)
    normalized = _normalize(raw) if configured else ""
    demo_enabled = _demo_enabled()
    production = normalized in ALLOWED_REGIONS
    demo = demo_enabled and normalized in DEMO_REGIONS
    if production:
        mode = "production"
    elif demo:
        mode = "synthetic-demo"
    else:
        mode = "unset" if not configured else "invalid"
    return {
        "env": REGION_ENV,
        "configured": configured,
        "value": raw or None,
        "allowed": production or demo,
        "mode": mode,
        "allowed_values": list(ALLOWED_REGIONS) + (
            list(DEMO_REGIONS) if demo_enabled else []),
        "demo_env": DEMO_FLAG_ENV,
        "demo_enabled": demo_enabled,
        "source": (
            "Azure UAE geographies (UAE North / UAE Central); "
            "EU regions only in synthetic-demo mode"
        ),
    }


def verify() -> int:
    """CLI proof. Prints the result; exit 0 only when the claim holds."""
    result = check_region()
    if not result["configured"]:
        print(
            f"RESIDENCY CHECK FAILED: {REGION_ENV} is not set.\n"
            f"Set it to one of: {', '.join(ALLOWED_REGIONS)} "
            f"(Azure UAE North / UAE Central).",
            file=sys.stderr,
        )
        return 1
    if not result["allowed"]:
        detail = (
            f"Allowed: {', '.join(ALLOWED_REGIONS)} "
            f"(Azure UAE North / UAE Central)."
        )
        if not _demo_enabled():
            detail += (
                f" A public synthetic demo may use {', '.join(DEMO_REGIONS)} "
                f"only with {DEMO_FLAG_ENV}=on."
            )
        print(
            f"RESIDENCY CHECK FAILED: {REGION_ENV}={result['value']!r} is not "
            f"allowed.\n{detail}",
            file=sys.stderr,
        )
        return 1
    label = ALLOWED_LABELS.get(_normalize(result["value"])) or DEMO_LABELS.get(
        _normalize(result["value"]), "configured region")
    print(f"RESIDENCY OK: {REGION_ENV}={result['value']} — {label}")
    return 0


if __name__ == "__main__":
    sys.exit(verify())
