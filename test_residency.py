"""Data-residency assertion, including the synthetic-demo exception.

A production deployment must name a UAE region. The public judge demo runs on
Fly Frankfurt, so it may name `eu-central` — but only while
`MSOE_SYNTHETIC_DEMO=on` is set by that deployment. Without the flag, the EU
value is invalid and `/health` reports degraded.
"""

from __future__ import annotations

import pytest

import residency_check


@pytest.fixture()
def clean_env(monkeypatch):
    monkeypatch.delenv("MSOE_DATA_REGION", raising=False)
    monkeypatch.delenv("MSOE_SYNTHETIC_DEMO", raising=False)
    return monkeypatch


def test_uae_north_is_allowed_without_the_demo_flag(clean_env):
    result = residency_check.check_region("uae-north")
    assert result["allowed"] is True
    assert result["mode"] == "production"
    assert result["demo_enabled"] is False
    assert "eu-central" not in result["allowed_values"]


def test_uae_central_is_allowed_and_normalised(clean_env):
    assert residency_check.check_region("UAE Central")["allowed"] is True
    assert residency_check.check_region("uae_central")["mode"] == "production"


def test_eu_region_is_rejected_without_the_demo_flag(clean_env):
    result = residency_check.check_region("eu-central")
    assert result["allowed"] is False
    assert result["mode"] == "invalid"
    assert "eu-central" not in result["allowed_values"]


def test_eu_region_is_allowed_only_in_synthetic_demo_mode(clean_env):
    clean_env.setenv("MSOE_SYNTHETIC_DEMO", "on")
    result = residency_check.check_region("eu-central")
    assert result["allowed"] is True
    assert result["mode"] == "synthetic-demo"
    assert "eu-central" in result["allowed_values"]


def test_an_unknown_region_is_never_allowed(clean_env):
    clean_env.setenv("MSOE_SYNTHETIC_DEMO", "on")
    assert residency_check.check_region("us-east-1")["allowed"] is False
    assert residency_check.check_region("")["allowed"] is False
    assert residency_check.check_region(None)["configured"] is False


def test_verify_fails_loudly_for_eu_without_the_flag(clean_env, capsys):
    clean_env.setenv("MSOE_DATA_REGION", "eu-central")
    assert residency_check.verify() == 1
    assert "MSOE_SYNTHETIC_DEMO" in capsys.readouterr().err


def test_verify_passes_for_the_demo_region_with_the_flag(clean_env, capsys):
    clean_env.setenv("MSOE_DATA_REGION", "eu-central")
    clean_env.setenv("MSOE_SYNTHETIC_DEMO", "on")
    assert residency_check.verify() == 0
    assert "synthetic demo" in capsys.readouterr().out.lower()
