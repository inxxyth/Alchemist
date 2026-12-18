"""P5.28 deployment topology, manifests and runbook validation."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from alan_platform.deployment import (
    DEFAULT_PROFILES,
    DeploymentConfig,
    validate_deployment_profile,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_deployment_profiles_validate_and_on_prem_requires_byok():
    for name in ("cloud", "private_cloud", "on_prem"):
        report = validate_deployment_profile(DEFAULT_PROFILES[name])
        assert report["ready"] is True, (name, report["blockers"])
        assert report["inbound_ports"] == []
    bad = DeploymentConfig(
        profile=DEFAULT_PROFILES["on_prem"].profile,
        control_plane_in_tenant=False,
        data_residency="customer-site",
        local_encryption=False,
        bridge_outbound_only=False,
        inbound_ports=(8080,),
        byok_enabled=False,
    )
    report = validate_deployment_profile(bad)
    assert report["ready"] is False
    assert len(report["blockers"]) >= 4


def test_dockerfiles_and_compose_manifests_are_secretless_and_hardened():
    api_docker = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    web_docker = (REPO_ROOT / "web/Dockerfile").read_text(encoding="utf-8")
    compose = (REPO_ROOT / "infra/compose/compose.yaml").read_text(encoding="utf-8")
    env_template = (REPO_ROOT / "infra/compose/env.template").read_text(encoding="utf-8")

    assert "USER alan" in api_docker
    assert "HEALTHCHECK" in api_docker
    assert 'CMD ["python3", "-m", "app"]' in api_docker
    assert "npm run build" in web_docker
    assert "nginx:1.27-alpine" in web_docker
    for service in ("postgres:", "api:", "worker:", "web:"):
        assert service in compose
    for profile in ('"dev"', '"staging"', '"private-cloud"', '"on-prem"'):
        assert profile in compose
    assert "privileged: true" not in compose
    assert "MSOE_LLM_EXTERNAL:-off" in compose
    assert '127.0.0.1:8000:8000' in compose
    assert '127.0.0.1:8080:80' in compose
    # Environment template lists names with empty values only.
    for line in env_template.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, _, value = stripped.partition("=")
        assert key.isupper()
        assert value == "", f"env.template must not commit a value for {key}"


def test_compose_config_validates_with_podman_compose():
    compose_path = REPO_ROOT / "infra/compose/compose.yaml"
    env = dict(os.environ)
    env.update(
        {
            "MSOE_POSTGRES_PASSWORD": "synthetic-compose-pass-0123456789",
            "MSOE_SESSION_SECRET": "synthetic-compose-session-secret-0123456789abcdef",
            "MSOE_DATABASE_URL": "postgresql://alan:synthetic-compose-pass-0123456789@postgres:5432/alan",
        }
    )
    result = subprocess.run(
        ["podman-compose", "-f", str(compose_path), "--profile", "dev", "config"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, "compose config validation failed"
    assert "services:" in result.stdout
    assert "api:" in result.stdout and "worker:" in result.stdout and "web:" in result.stdout


def test_runbook_scripts_syntax_and_executable_bits():
    scripts = sorted((REPO_ROOT / "infra/scripts").glob("*.sh"))
    assert {path.name for path in scripts} == {
        "migrate.sh",
        "worker.sh",
        "backup.sh",
        "restore.sh",
        "seed.sh",
        "reset.sh",
        "demo.sh",
    }
    for path in scripts:
        text = path.read_text(encoding="utf-8")
        assert "set -Eeuo pipefail" in text
        assert os.access(path, os.X_OK)
        result = subprocess.run(
            ["bash", "-n", str(path)], capture_output=True, text=True, timeout=10, check=False
        )
        assert result.returncode == 0, f"{path.name} failed bash -n"

    readme = (REPO_ROOT / "infra/README.md").read_text(encoding="utf-8")
    for needle in (
        "Compose profiles",
        "migrate.sh",
        "worker.sh",
        "backup.sh",
        "restore.sh",
        "Observability hooks",
        "Blue/green and rollback",
        "No DROP/TRUNCATE",
    ):
        assert needle in readme
    assert (REPO_ROOT / "infra/local-gpu/compose.yaml").is_file()
    assert (REPO_ROOT / "web/nginx.conf").is_file()
    assert "proxy_pass http://api:8000" in (REPO_ROOT / "web/nginx.conf").read_text(encoding="utf-8")
