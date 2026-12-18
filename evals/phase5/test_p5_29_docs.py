"""P5.29 documentation, ADR, traceability and ledger checks."""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_p5_29_docs_adrs_user_guides_and_api_reference_exist() -> None:
    required = {
        "docs/api-reference.md": [
            "/api/enterprise/v1",
            "X-CSRF-Token",
            "PENDING_HUMAN_APPROVAL",
            "MSOE_LLM_EXTERNAL=off",
            "/approvals",
            "/threads",
            "/skills",
            "/graph/query",
            "/memory",
            "/admin/access-matrix",
            "benchmarks",
        ],
        "docs/operator-runbook.md": [
            "MSOE_DATABASE_URL",
            "MSOE_SESSION_SECRET",
            "python3 -m app.migrate",
            "infra/scripts/seed.sh",
            "infra/scripts/reset.sh",
            "infra/scripts/backup.sh",
            "not_certified",
        ],
        "docs/school-onboarding.md": [
            "DPA",
            "DPIA",
            "not_certified",
            "E1",
            "E4",
            "SCIM",
        ],
        "docs/IMPLEMENTATION-LEDGER.md": [
            "Implementation ledger",
            "not_certified",
            "E1",
            "P5.30",
        ],
        "docs/planning/alan/BLUEPRINT-TRACEABILITY.md": [
            "done-synthetic",
            "contract",
            "external gate",
            "E1",
            "E10",
        ],
        "docs/planning/alan/FINAL-GAP-CLOSURE.md": [
            "Final Phase 5 gap-closure report",
            "not a claim",
            "E1–E10",
            "Honest residual engineering gaps",
        ],
    }
    for rel, needles in required.items():
        path = REPO_ROOT / rel
        assert path.is_file(), f"missing doc {rel}"
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            assert needle.lower() in text.lower(), f"{rel} missing {needle!r}"

    guides = sorted((REPO_ROOT / "docs" / "user-guides").glob("*.md"))
    names = {path.name for path in guides}
    assert {
        "README.md",
        "today.md",
        "ask-and-work.md",
        "investigation-canvas.md",
        "work-queue-approvals.md",
        "library-skills-marketplace.md",
        "graph-memory.md",
        "connect-admin.md",
    } <= names

    for number, slug in (
        (25, "certified-connectors-and-bridge"),
        (26, "policy-memory-skills-runtime"),
        (27, "channel-and-ingestion-adapters"),
        (28, "inference-residency-gcc-persistence"),
        (29, "security-pack-and-deployment"),
        (30, "docs-traceability-and-acceptance"),
    ):
        adr = REPO_ROOT / "docs/planning/alan/adr" / f"00{number}-phase5-{slug}.md"
        assert adr.is_file(), f"missing ADR {adr.name}"
        assert text_has(adr, "Status")

    readme = (REPO_ROOT / "docs/planning/alan/README.md").read_text(encoding="utf-8")
    assert "P5.1–P5.30" in readme
    assert "ADR 0001–0030" in readme or "ADRs 0016–0030" in readme
    assert "evidence/phase-5.md" in readme

    evidence = (REPO_ROOT / "docs/planning/alan/evidence/phase-5.md").read_text(
        encoding="utf-8"
    )
    assert "P5.20" in evidence and "P5.30" in evidence and "Wave 6" in evidence

    # Never claim external certification; docs must keep the honest caveat.
    for path in list((REPO_ROOT / "docs").rglob("*.md")):
        lowered = path.read_text(encoding="utf-8").lower()
        if path.name == "FINAL-GAP-CLOSURE.md" or "not_certified" in lowered:
            continue
        # Security pack and ledger/runbooks must not claim certification.
        if "docs/security" in path.as_posix() or path.name in {
            "operator-runbook.md",
            "school-onboarding.md",
            "IMPLEMENTATION-LEDGER.md",
        }:
            assert "is certified" not in lowered, path


def text_has(path: Path, needle: str) -> bool:
    return needle.lower() in path.read_text(encoding="utf-8").lower()
