#!/usr/bin/env python3
"""ALAN-1 Day 1 — render the four-format artifact spike.

Writes synthetic DOCX/XLSX/PPTX/PDF files plus ``spike_report.json`` into
``evidence/alan/spike/``.  The content is fabricated on purpose: no student,
parent or staff record is read, rendered or stored.

    python3 scripts/alan_artifact_spike.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alan import artifact_service, constants  # noqa: E402


def main() -> int:
    out = ROOT / constants.EVIDENCE_ROOT / "spike"
    report = artifact_service.spike(out)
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
