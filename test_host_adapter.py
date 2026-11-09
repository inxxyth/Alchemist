"""G7.1-G7.3 — host adapter contract, manifest config, and a second host."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from integrations.host import (
    HostAdapter,
    HostAdapterError,
    create_adapter,
    load_host_config,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_MANIFEST = ROOT / "client.manifest.yml"
GIBBON_MANIFEST = ROOT / "fixtures" / "host" / "gibbon.manifest.yml"
SYNTHETIC_MANIFEST = ROOT / "fixtures" / "host" / "synthetic.manifest.yml"
SYNTHETIC_SECRET = "synthetic-test-secret-0123456789"


class HostAdapterContractTest(unittest.TestCase):
    def test_gibbon_and_synthetic_adapters_satisfy_protocol(self):
        gibbon = create_adapter(load_host_config(GIBBON_MANIFEST))
        synthetic = create_adapter(load_host_config(SYNTHETIC_MANIFEST))
        self.assertIsInstance(gibbon, HostAdapter)
        self.assertIsInstance(synthetic, HostAdapter)
        for name in ("launch_token", "read_roster", "write_leave",
                     "write_coverage", "write_message", "theme"):
            self.assertTrue(callable(getattr(gibbon, name)), name)
            self.assertTrue(callable(getattr(synthetic, name)), name)

    def test_default_manifest_is_the_synthetic_stage(self):
        # Q-HOST (DECIDED): a judge pressing `make demo` gets synthetic data
        # with no PHP/MySQL/Apache to install or break.
        config = load_host_config(DEFAULT_MANIFEST)
        self.assertEqual(config.adapter, "synthetic")
        self.assertEqual(config.display_name, "Synthetic SIS")
        self.assertEqual(config.launch_param, "launch")
        self.assertEqual(config.launch_secret_env, "MSOE_SYNTHETIC_SHARED_SECRET")
        self.assertEqual(config.exchange_path, "/api/v1/auth/launch")
        self.assertEqual(config.theme["mode"], "synthetic")
        self.assertEqual(config.branding["product_name"], "MSOE Alchemist")
        self.assertEqual(config.policy_pack_path, "policy_vault")

    def test_gibbon_profile_stays_selectable(self):
        config = load_host_config(GIBBON_MANIFEST)
        self.assertEqual(config.adapter, "gibbon")
        adapter = create_adapter(config)
        self.assertIsInstance(adapter, HostAdapter)
        self.assertEqual(adapter.name, "gibbon")

    def test_manifest_drives_host_settings(self):
        config = load_host_config(GIBBON_MANIFEST)
        self.assertEqual(config.adapter, "gibbon")
        self.assertEqual(config.display_name, "Gibbon")
        self.assertEqual(config.launch_param, "gibbon")
        self.assertEqual(config.launch_secret_env, "MSOE_GIBBON_SHARED_SECRET")
        self.assertEqual(config.exchange_path, "/api/v1/auth/launch")
        self.assertEqual(config.role_map["gibbon_admin"], "admin")
        self.assertEqual(config.theme["primary"], "#2a78d6")
        self.assertEqual(config.branding["product_name"], "MSOE Alchemist")
        self.assertEqual(config.policy_pack_path, "policy_vault")

    def test_public_payload_never_exposes_secret_names_or_values(self):
        config = load_host_config(GIBBON_MANIFEST)
        payload = config.public_payload()
        rendered = json.dumps(payload)
        self.assertNotIn("MSOE_GIBBON_SHARED_SECRET", rendered)
        self.assertNotIn("secret", rendered.lower())
        self.assertEqual(payload["launch"]["param"], "gibbon")
        self.assertEqual(payload["launch"]["exchange_path"], "/api/v1/auth/launch")
        self.assertIn("branding", payload)
        self.assertIn("theme", payload)

    def test_unknown_adapter_is_rejected(self):
        with self.assertRaises(HostAdapterError):
            create_adapter(load_host_config(SYNTHETIC_MANIFEST, overrides={"adapter": "nope"}))


class SyntheticHostTest(unittest.TestCase):
    def setUp(self):
        self.config = load_host_config(SYNTHETIC_MANIFEST)
        self.adapter = create_adapter(self.config)

    def test_second_host_reads_a_canonical_roster(self):
        batch = self.adapter.read_roster()
        self.assertEqual(batch.source, "synthetic")
        self.assertEqual(batch.school_id, "synthetic")
        self.assertEqual(len(batch.students), 50)
        self.assertEqual(len(batch.staff), 10)
        self.assertEqual(len(batch.attendance), 500)
        self.assertEqual(len(batch.fees), 50)
        self.assertEqual(len(batch.leave_requests), 10)
        self.assertEqual(batch.meta["timetable_rows"], 250)

    def test_writes_are_idempotent_per_key(self):
        payload = {"staff_id": "SYN-T-01", "date": "2026-10-07"}
        first = self.adapter.write_leave(payload, idempotency_key="k-1")
        replay = self.adapter.write_leave(payload, idempotency_key="k-1")
        second = self.adapter.write_leave(payload, idempotency_key="k-2")
        self.assertFalse(first["idempotent"])
        self.assertTrue(replay["idempotent"])
        self.assertEqual(first["leave_id"], replay["leave_id"])
        self.assertNotEqual(first["leave_id"], second["leave_id"])
        self.assertEqual(first["table"], "syntheticLeave")

    def test_launch_roundtrip_and_role_map(self):
        with mock.patch.dict(os.environ, {"MSOE_SYNTHETIC_SHARED_SECRET": SYNTHETIC_SECRET}):
            token = self.adapter.launch_token({
                "person_id": "P-9", "role": "admin", "name": "Synthetic Admin",
                "school_id": "synthetic",
            })
            claims = self.adapter.verify_launch_token(token)
        self.assertEqual(claims["person_id"], "P-9")
        self.assertEqual(claims["role"], "principal")
        self.assertEqual(claims["school_id"], "synthetic")

    def test_wrong_secret_is_rejected(self):
        with mock.patch.dict(os.environ, {"MSOE_SYNTHETIC_SHARED_SECRET": "one-secret-123456"}):
            token = self.adapter.launch_token({
                "person_id": "P-9", "role": "teacher", "school_id": "synthetic",
            })
        with mock.patch.dict(os.environ, {"MSOE_SYNTHETIC_SHARED_SECRET": "other-secret-12345"}):
            with self.assertRaises(Exception):
                self.adapter.verify_launch_token(token)

    def test_theme_is_host_specific(self):
        theme = self.adapter.theme()
        self.assertNotEqual(theme["primary"], "#2a78d6")
        self.assertEqual(theme["mode"], "synthetic")


class WebHostAgnosticTest(unittest.TestCase):
    def test_web_source_has_no_host_specific_copy(self):
        offenders = []
        for path in sorted((ROOT / "web" / "src").rglob("*")):
            if path.suffix not in {".ts", ".tsx"} or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            if "gibbon" in text.lower():
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], "web/ must stay host-agnostic")


if __name__ == "__main__":
    unittest.main(verbosity=2)
