"""G5 operational sync tests: backoff, dead-letter, status shape, outbox due.

Run inside the API container: python3 test_sync_operational.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import psycopg2

from action_outbox import ActionOutbox
from connectors.state import (MemoryStateStore, read_sync_run,
                              record_sync_run)

os.environ.setdefault("MSOE_API_KEYS", "default:demo-api-key-2026")

ROOT = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location(
    "sync_loop", ROOT / "scripts" / "gibbon" / "sync_loop.py"
)
sync_loop = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(sync_loop)

BASE = os.environ.get("MSOE_TEST_BASE", "http://127.0.0.1:8000")
PG_CONFIG = {
    "host": os.environ.get("PGHOST", "msoe_postgres"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
    "connect_timeout": 5,
}


def _api_key() -> str:
    return os.environ["MSOE_API_KEYS"].split(",")[0].split(":", 1)[1]


def _call(path: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        BASE + path,
        headers={"X-API-Key": _api_key(), "Connection": "close"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}")


class SyncLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStateStore()

    def test_success_records_counts_watermark_and_clears_failures(self) -> None:
        summary = {"rows_in_last_sync": {"students": 3, "staff": 1},
                   "watermark": "42"}
        result = sync_loop.run_once(
            school_id="default", store=self.store,
            sync_func=lambda: summary,
            outbox_retry_func=lambda: {"attempted": 0},
        )
        self.assertEqual(result["status"], "OK")
        record = read_sync_run(self.store, "gibbon", "default")
        self.assertEqual(record["rows_in_last_sync"], {"students": 3, "staff": 1})
        self.assertEqual(record["watermark"], "42")
        self.assertIsNone(record["last_error"])
        self.assertEqual(self.store.get("gibbon", "default", "sync.failures"), "0")

    def test_failures_back_off_then_dead_letter(self) -> None:
        def boom():
            raise RuntimeError("gibbon down")

        delays = []
        for expected in (5, 10, 20):
            result = sync_loop.run_once(
                school_id="default", store=self.store, sync_func=boom,
                outbox_retry_func=lambda: {"attempted": 0},
                base_delay_s=5, max_delay_s=20, max_failures=3,
            )
            delays.append(result["retry_in_s"])
            self.assertIn("gibbon down", result["last_error"])
        self.assertEqual(delays, [5, 10, 20])
        self.assertEqual(result["status"], "DEAD_LETTER")
        dead = sync_loop.read_dead_letter(self.store, "default")
        self.assertIsNotNone(dead)
        self.assertEqual(dead["attempts"], 3)

        skipped = sync_loop.run_once(
            school_id="default", store=self.store,
            sync_func=boom, outbox_retry_func=lambda: {"attempted": 0},
            base_delay_s=5, max_delay_s=20, max_failures=3,
        )
        self.assertEqual(skipped["status"], "DEAD_LETTER")
        self.assertTrue(skipped["skipped"])

        reset = sync_loop.reset_dead_letter(self.store, "default")
        self.assertTrue(reset)
        self.assertIsNone(sync_loop.read_dead_letter(self.store, "default"))

    def test_success_after_failures_resets_counter(self) -> None:
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("transient")
            return {"rows_in_last_sync": {"students": 1}, "watermark": "9"}

        for _ in range(2):
            sync_loop.run_once(
                school_id="default", store=self.store, sync_func=flaky,
                outbox_retry_func=lambda: {"attempted": 0},
                base_delay_s=1, max_delay_s=4, max_failures=5,
            )
        self.assertEqual(self.store.get("gibbon", "default", "sync.failures"), "2")
        result = sync_loop.run_once(
            school_id="default", store=self.store, sync_func=flaky,
            outbox_retry_func=lambda: {"attempted": 0},
            base_delay_s=1, max_delay_s=4, max_failures=5,
        )
        self.assertEqual(result["status"], "OK")
        self.assertEqual(self.store.get("gibbon", "default", "sync.failures"), "0")


class OutboxBackoffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pg = psycopg2.connect(**PG_CONFIG)
        self.pg.autocommit = True
        self.outbox = ActionOutbox(max_attempts=2, base_delay_s=60,
                                   max_delay_s=60)
        self.action_id = f"ACT-T{time.time_ns() % 10**8:08d}"

    def tearDown(self) -> None:
        with self.pg.cursor() as cur:
            cur.execute("DELETE FROM action_outbox WHERE action_id=%s",
                        (self.action_id,))
        self.pg.close()

    def test_backoff_then_dead_letter(self) -> None:
        row = self.outbox.start(self.action_id, "gibbonMessenger", {"to": "x"})
        self.assertFalse(row["dead_letter"])
        row = self.outbox.fail(row["id"], "WritebackError: boom")
        self.assertEqual(row["status"], "FAILED")
        self.assertFalse(row["dead_letter"])
        self.assertIsNotNone(row["next_attempt_at"])

        row = self.outbox.start(self.action_id, "gibbonMessenger", {"to": "x"})
        self.assertEqual(row["attempts"], 2)
        row = self.outbox.fail(row["id"], "WritebackError: boom again")
        self.assertTrue(row["dead_letter"])
        self.assertIsNone(row["next_attempt_at"])
        # Assert this test's dead letter is excluded.  Other live demo rows may
        # be due at the same time, so the queue itself is not expected empty.
        due_ids = [item["action_id"] for item in self.outbox.due_failed()]
        self.assertNotIn(self.action_id, due_ids)


class StatusShapeTests(unittest.TestCase):
    def test_sis_status_exposes_sync_health(self) -> None:
        status, body = _call("/api/v1/sis/status")
        self.assertEqual(status, 200, body)
        self.assertIn("sync", body)
        sync = body["sync"]
        for key in ("connector", "school_id", "last_success_at", "last_error",
                    "rows_in_last_sync", "watermark", "failures", "dead_letter"):
            self.assertIn(key, sync)
        self.assertEqual(sync["connector"], "gibbon")
        self.assertIn("connectors", body)
        self.assertIn("gibbon", body["connectors"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
