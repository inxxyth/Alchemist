#!/usr/bin/env python3
"""ALAN-1 Day 1 — render the four-format artifact spike.

Writes synthetic DOCX/XLSX/PPTX/PDF files plus ``spike_report.json`` into
``evidence/alan/spike/``.  The content is fabricated on purpose: no student,
parent or staff record is read, rendered or stored.

    python3 scripts/alan_artifact_spike.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alan import artifact_service, constants  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--now",
        default=os.environ.get("MSOE_ALAN_SPIKE_NOW", "2026-11-13T06:30:00+00:00"),
        help="Fixed render timestamp (ISO 8601). Defaults to the Day 1 date so "
             "the evidence filenames stay stable across runs.",
    )
    args = parser.parse_args()
    now = datetime.fromisoformat(args.now)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    out = ROOT / constants.EVIDENCE_ROOT / "spike"
    out.mkdir(parents=True, exist_ok=True)
    # Remove the bundle this script previously generated, so a re-run cannot
    # leave two generations of evidence side by side. These are our own
    # synthetic renders, never school data.
    for extension in ("docx", "xlsx", "pptx", "pdf"):
        for stale in out.glob(f"*.{extension}"):
            stale.unlink()

    report = artifact_service.spike(out, now)
    # Store repo-relative paths: the evidence bundle must be portable and must
    # not leak a workstation path into a committed artifact.
    for artifact in report["artifacts"]:
        try:
            artifact["path"] = str(
                Path(artifact["path"]).resolve().relative_to(ROOT)
            )
        except ValueError:
            pass
    (out / "spike_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    failures = 0
    for artifact in report["artifacts"]:
        reopened = artifact["reopened"]
        ok = (
            artifact["bytes"] == reopened["bytes"]
            and artifact["sha256"] == reopened["sha256"]
            and not artifact["has_macros"]
            and not artifact["has_external_links"]
        )
        failures += 0 if ok else 1
        print(
            f"{artifact['kind']:4} {artifact['filename']}\n"
            f"     bytes={artifact['bytes']} sha256={artifact['sha256']}\n"
            f"     pages={artifact['pages']} slides={artifact['slides']} "
            f"sheets={artifact['sheets']} spec={artifact['spec_hash'][:12]} "
            f"macros={artifact['has_macros']} links={artifact['has_external_links']} "
            f"reopened={'ok' if ok else 'FAIL'}"
        )
    print(f"report: {out / 'spike_report.json'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
