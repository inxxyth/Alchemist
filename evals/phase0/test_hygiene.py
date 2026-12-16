"""Phase 0 hygiene: no hardcoded policy, no demo story, no production secrets."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

PRODUCTION_PY_DIRS = (
    "alan_platform",
    "agent_core",
    "gate",
    "domain_engines",
    "data",
    "connectors/sdk",
    "connectors/registry",
    "connectors/certified",
    "connectors/universal",
    "connectors/bridge",
)

BANNED_POLICY_TOKENS = (
    "khda",
    "adek",
    "ministry of education",
    "federal law",
    "cabinet resolution",
    "united arab emirates",
    "moe policy",
)

BANNED_DEMO_TOKENS = (
    "grade 8",
    "grade8",
    "grade_8",
    "94.1",
    "86.8",
    "76.4",
    "69.1",
    "64.8",
    "problem student",
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SECRET_RE = re.compile(r"sk-[A-Za-z0-9]{16,}")


def test_no_hardcoded_policy_or_demo_story_in_production_modules():
    files: list[Path] = []
    for rel in PRODUCTION_PY_DIRS:
        files.extend(sorted((REPO_ROOT / rel).rglob("*.py")))
    enterprise_web = REPO_ROOT / "web" / "src" / "enterprise"
    for suffix in ("*.ts", "*.tsx"):
        files.extend(sorted(enterprise_web.rglob(suffix)))
    assert len(files) > 30
    for path in files:
        if path.name.endswith(".test.ts"):
            # Test fixtures may use synthetic sample values, never policy text.
            text = path.read_text(encoding="utf-8").lower()
            for token in BANNED_POLICY_TOKENS:
                assert token not in text, f"{path}: hardcoded policy token {token!r}"
            continue
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        for token in BANNED_POLICY_TOKENS:
            assert token not in lowered, f"{path}: hardcoded policy token {token!r}"
        for token in BANNED_DEMO_TOKENS:
            assert token not in lowered, f"{path}: demo story token {token!r}"


def test_new_production_files_contain_no_real_looking_pii_or_secret():
    for rel in PRODUCTION_PY_DIRS:
        for path in sorted((REPO_ROOT / rel).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for match in EMAIL_RE.findall(text):
                if not match.endswith("@example.invalid"):
                    raise AssertionError(f"{path}: non-synthetic email pattern {match!r}")
            assert not SECRET_RE.search(text), f"{path}: secret-looking literal"


def test_refusal_messages_never_equal_machine_codes_in_production_source():
    from agent_core.refusal import refuse, supported_codes

    for code in supported_codes():
        envelope = refuse(code)
        assert envelope.message.strip() != code
        assert code not in envelope.message
        assert envelope.status == "refused"
