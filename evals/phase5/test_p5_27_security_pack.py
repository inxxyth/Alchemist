"""P5.27 security/compliance execution pack checks."""
from __future__ import annotations

from pathlib import Path

from app.security_scan import build_sbom, run_security_scan

REPO_ROOT = Path(__file__).resolve().parents[2]
PACK = REPO_ROOT / "docs" / "security"


def test_security_pack_documents_exist_and_are_honest_templates():
    required = {
        "README.md": ["not_certified", "DPIA.md", "DPA.md", "runbooks.md"],
        "DPIA.md": ["not executed", "E1", "Risk register", "sign-off"],
        "DPA.md": ["not executed", "subprocessor", "residency", "breach"],
        "subprocessors.md": ["no live subprocessors", "env"],
        "threat-model.md": ["Threat model", "red-team", "E4"],
        "runbooks.md": ["Incident response", "Breach notification", "Backup and restore", "Retention"],
        "secure-sdlc.md": ["Secure SDLC", "vulnerability", "python3 -m app.security_scan"],
        "iso-soc2-readiness.md": ["not_certified", "ISO 27001", "SOC 2", "E4"],
        "pen-test-scope.md": ["no independent test", "In scope", "Out of scope"],
    }
    for name, needles in required.items():
        path = PACK / name
        assert path.is_file(), f"missing security pack doc {name}"
        text = path.read_text(encoding="utf-8")
        for needle in needles:
            assert needle.lower() in text.lower(), f"{name} missing {needle!r}"
        # Never claim certification; templates clearly state pending external gates.
        lowered = text.lower()
        assert "is certified" not in lowered
        assert "certified by" not in lowered


def test_security_pack_links_executable_modules_and_scripts_exist():
    runbooks = (PACK / "runbooks.md").read_text(encoding="utf-8")
    readme = (PACK / "README.md").read_text(encoding="utf-8")
    combined = runbooks + "\n" + readme
    for module in ("app/security.py", "app/backup.py", "app/security_scan.py", "app/migrate.py"):
        assert module in combined
        assert (REPO_ROOT / module).is_file()
    assert "python3 -m app.backup" in combined
    assert "python3 -m app.security_scan" in combined
    # An actual backup drill test exists in the suite.
    assert (REPO_ROOT / "evals/phase5/test_p5_7_observability.py").is_file()


def test_repository_secret_scan_is_clean_and_sbom_is_deterministic():
    report = run_security_scan(REPO_ROOT, include_sbom=True)
    assert report.findings == (), [
        (finding.path, finding.line, finding.code) for finding in report.findings
    ]
    assert report.files_scanned >= 120
    assert report.ok is True
    payload = report.to_dict()
    assert payload["status"] == "ok"
    assert "sbom" in payload
    names = {component["name"] for component in payload["sbom"]["components"]}
    assert {"fastapi", "psycopg", "pydantic", "python-multipart"} <= names
    assert build_sbom(REPO_ROOT / "requirements.txt") == payload["sbom"]
    # No scanner finding or output leaks secret values.
    text = str(payload)
    assert "MSOE_SESSION_SECRET" not in text


def test_security_pack_update_does_not_claim_external_certification():
    readme = (PACK / "README.md").read_text(encoding="utf-8")
    assert "not_certified" in readme
    assert "E1/E4/E9" in readme
    assert (REPO_ROOT / "docs/planning/alan/evidence/phase-5.md").is_file()
