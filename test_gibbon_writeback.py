"""G4 write-back tests.

Adapter writes run on a real MySQL connection inside a transaction and are
rolled back, so the demo database is never mutated by the unit-style cases.
Approval/outbox cases go through the live API and clean up both databases.

Run inside the API container:
    python3 test_gibbon_writeback.py
"""

from __future__ import annotations

import json
import os
import time
import unittest
import urllib.error
import urllib.request

import pymysql
import psycopg2

os.environ.setdefault("MSOE_API_KEYS", "default:demo-api-key-2026")
os.environ.setdefault("GIBBON_MYSQL_HOST", "gibbon_db")
os.environ.setdefault("GIBBON_MYSQL_USER", "gibbon")
os.environ.setdefault("GIBBON_MYSQL_PASSWORD", "msoe_gibbon_2026")
os.environ.setdefault("GIBBON_WRITE_MYSQL_USER", "msoe_write")
os.environ.setdefault("GIBBON_WRITE_MYSQL_PASSWORD", "msoe_gibbon_write_2026")
os.environ.setdefault("MSOE_SMTP_HOST", "mailhog")
os.environ.setdefault("MSOE_SMTP_PORT", "1025")
os.environ.setdefault("MSOE_MAILHOG_API", "http://mailhog:8025")

from integrations.gibbon import write  # noqa: E402  (env first)
import main  # noqa: E402
from rbac_test_support import session_headers  # noqa: E402

BASE = os.environ.get("MSOE_TEST_BASE", "http://127.0.0.1:8000")
MAILHOG_API = os.environ["MSOE_MAILHOG_API"].rstrip("/")
PG_CONFIG = {
    "host": os.environ.get("PGHOST", "msoe_postgres"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
    "connect_timeout": 5,
}


def _call(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    body = None if payload is None else json.dumps(payload).encode()
    headers = {
        **session_headers("principal", "default",
                          person_id="pytest-writeback-principal"),
        "Connection": "close",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, data=body, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}")


def _read_conn():
    return pymysql.connect(
        host=os.environ["GIBBON_MYSQL_HOST"],
        port=int(os.environ.get("GIBBON_MYSQL_PORT", "3306")),
        user=os.environ["GIBBON_MYSQL_USER"],
        password=os.environ["GIBBON_MYSQL_PASSWORD"],
        database=os.environ.get("GIBBON_MYSQL_DB", "gibbon"),
        charset="utf8mb4",
        connect_timeout=8,
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )


def _write_conn():
    return pymysql.connect(
        host=os.environ["GIBBON_MYSQL_HOST"],
        port=int(os.environ.get("GIBBON_MYSQL_PORT", "3306")),
        user=os.environ["GIBBON_WRITE_MYSQL_USER"],
        password=os.environ["GIBBON_WRITE_MYSQL_PASSWORD"],
        database=os.environ.get("GIBBON_MYSQL_DB", "gibbon"),
        charset="utf8mb4",
        connect_timeout=8,
        autocommit=False,
        cursorclass=pymysql.cursors.DictCursor,
    )


def _pg():
    return psycopg2.connect(**PG_CONFIG)


def _marker() -> str:
    return f"TEST-{time.time_ns()}"


class AdapterTransactionTests(unittest.TestCase):
    """Each case writes on one connection and rolls it back."""

    def setUp(self) -> None:
        self.conn = _write_conn()
        self.conn.begin()
        self.ref = _marker()

    def tearDown(self) -> None:
        self.conn.rollback()
        self.conn.close()

    def test_create_leave_request_and_dates(self) -> None:
        result = write.create_leave_request(
            {
                "person_id": "119",
                "leave_date": "2026-02-10",
                "reason": "Medical appointment",
            },
            conn=self.conn,
            idempotency_key=self.ref,
        )
        self.assertEqual(result["table"], "gibbonStaffAbsence")
        self.assertFalse(result["idempotent"])
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT gibbonPersonID, status, coverageRequired, comment "
                "FROM gibbonStaffAbsence WHERE gibbonStaffAbsenceID=%s",
                (result["absence_id"],),
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT date FROM gibbonStaffAbsenceDate "
                "WHERE gibbonStaffAbsenceID=%s",
                (result["absence_id"],),
            )
            dates = [r["date"].isoformat() for r in cur.fetchall()]
        self.assertEqual(row["gibbonPersonID"], 119)
        self.assertEqual(row["status"], "Approved")
        self.assertEqual(row["coverageRequired"], "Y")
        self.assertIn(self.ref, row["comment"])
        self.assertEqual(dates, ["2026-02-10"])

        again = write.create_leave_request(
            {"person_id": "119", "leave_date": "2026-02-10",
             "reason": "Medical appointment"},
            conn=self.conn,
            idempotency_key=self.ref,
        )
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["absence_id"], result["absence_id"])
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n FROM gibbonStaffAbsence WHERE comment LIKE %s",
                (f"%{self.ref}%",),
            )
            self.assertEqual(cur.fetchone()["n"], 1)

    def test_assign_substitute_creates_coverage_and_date(self) -> None:
        absence = write.create_leave_request(
            {"person_id": "119", "leave_date": "2026-02-11",
             "reason": "Training"},
            conn=self.conn,
            idempotency_key=self.ref + "-leave",
        )
        result = write.assign_substitute(
            {
                "person_id": "119",
                "substitute_person_id": "120",
                "leave_date": "2026-02-11",
                "absence_id": absence["absence_id"],
                "subject_needed": "Mathematics",
                "status": "Requested",
            },
            conn=self.conn,
            idempotency_key=self.ref + "-cover",
        )
        self.assertEqual(result["table"], "gibbonStaffCoverage")
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT gibbonPersonID, gibbonPersonIDCoverage, status, requestType, "
                "notesCoverage FROM gibbonStaffCoverage "
                "WHERE gibbonStaffCoverageID=%s",
                (result["coverage_id"],),
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT date FROM gibbonStaffCoverageDate "
                "WHERE gibbonStaffCoverageID=%s",
                (result["coverage_id"],),
            )
            dates = [r["date"].isoformat() for r in cur.fetchall()]
        self.assertEqual(row["gibbonPersonID"], 119)
        self.assertEqual(row["gibbonPersonIDCoverage"], 120)
        self.assertEqual(row["status"], "Requested")
        self.assertEqual(row["requestType"], "Assigned")
        self.assertIn(self.ref, row["notesCoverage"])
        self.assertEqual(dates, ["2026-02-11"])

        again = write.assign_substitute(
            {"person_id": "119", "substitute_person_id": "120",
             "leave_date": "2026-02-11", "absence_id": absence["absence_id"],
             "subject_needed": "Mathematics"},
            conn=self.conn,
            idempotency_key=self.ref + "-cover",
        )
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["coverage_id"], result["coverage_id"])
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n FROM gibbonStaffCoverage "
                "WHERE notesCoverage LIKE %s",
                (f"%{self.ref}%",),
            )
            self.assertEqual(cur.fetchone()["n"], 1)

    def test_create_messenger_draft_with_target_and_receipt(self) -> None:
        subject = f"Writeback {self.ref}"[:60]
        result = write.create_messenger_draft(
            {
                "to": "520@gibbon.localhost",
                "subject": subject,
                "body": "Parent letter draft used by the G4 test.",
            },
            conn=self.conn,
            idempotency_key=self.ref,
        )
        self.assertEqual(result["table"], "gibbonMessenger")
        self.assertEqual(result["status"], "Draft")
        self.assertEqual(result["recipient_person_ids"], [520])
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT status, email, emailReport FROM gibbonMessenger "
                "WHERE gibbonMessengerID=%s",
                (result["messenger_id"],),
            )
            messenger = cur.fetchone()
            cur.execute(
                "SELECT COUNT(*) AS n FROM gibbonMessengerTarget "
                "WHERE gibbonMessengerID=%s",
                (result["messenger_id"],),
            )
            targets = cur.fetchone()["n"]
            cur.execute(
                "SELECT COUNT(*) AS n FROM gibbonMessengerReceipt "
                "WHERE gibbonMessengerID=%s AND sent='N'",
                (result["messenger_id"],),
            )
            receipts = cur.fetchone()["n"]
        self.assertEqual(messenger["status"], "Draft")
        self.assertEqual(messenger["email"], "Y")
        self.assertIn(self.ref, messenger["emailReport"])
        self.assertEqual((targets, receipts), (1, 1))

        again = write.create_messenger_draft(
            {"to": "520@gibbon.localhost", "subject": subject,
             "body": "Parent letter draft used by the G4 test."},
            conn=self.conn,
            idempotency_key=self.ref,
        )
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["messenger_id"], result["messenger_id"])

    def test_messenger_draft_resolves_family_parent_for_placeholder_email(self) -> None:
        result = write.create_messenger_draft(
            {
                "to": "parent0@synthetic.example",
                "student_person_id": "518",
                "subject": f"Family {self.ref}"[:60],
                "body": "Placeholder email must resolve through the Gibbon family.",
            },
            conn=self.conn,
            idempotency_key=self.ref + "-family",
        )
        self.assertEqual(result["recipient_person_ids"], [520])
        self.assertEqual(result["recipient_emails"], ["520@gibbon.localhost"])


    def test_non_numeric_student_person_id_is_rejected_cleanly(self) -> None:
        with self.assertRaises(write.WritebackError):
            write.create_messenger_draft(
                {
                    "to": "parent0@synthetic.example",
                    "student_person_id": "SEED-0096",
                    "subject": f"Bad person {self.ref}"[:60],
                    "body": "A seed-only student must not crash the adapter.",
                },
                conn=self.conn,
                idempotency_key=self.ref + "-bad-person",
            )


class MailHogTests(unittest.TestCase):
    def test_send_notification_reaches_mailhog(self) -> None:
        subject = f"MailHog {_marker()}"
        result = write.send_notification(
            {"to": "parent@example.invalid", "subject": subject,
             "body": "MailHog delivery proof."}
        )
        self.assertTrue(result["message_id"].startswith("<"))
        found = False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not found:
            with urllib.request.urlopen(MAILHOG_API + "/api/v2/messages", timeout=5) as r:
                found = subject in r.read().decode("utf-8", "replace")
            if not found:
                time.sleep(0.25)
        self.assertTrue(found, f"{subject!r} not present in MailHog")


class LiveApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ref = _marker()
        self.action_ids: list[str] = []
        self.cleanup_sql: list[tuple[str, tuple]] = []
        self.pg = _pg()
        self.pg.autocommit = True
        self.gibbon = _read_conn()

    def tearDown(self) -> None:
        with self.pg.cursor() as cur:
            for action_id in self.action_ids:
                cur.execute("DELETE FROM action_outbox WHERE action_id=%s", (action_id,))
                cur.execute("DELETE FROM approval_actions WHERE action_id=%s", (action_id,))
            cur.execute(
                "DELETE FROM audit_log WHERE detail->>'action_id' = ANY(%s)",
                (self.action_ids,),
            )
        with self.gibbon.cursor() as cur:
            for action_id in self.action_ids:
                marker = f"%[msoe:{action_id}]%"
                cur.execute("SELECT gibbonStaffAbsenceID FROM gibbonStaffAbsence WHERE comment LIKE %s",
                            (marker,))
                absence_ids = [r["gibbonStaffAbsenceID"] for r in cur.fetchall()]
                cur.execute("SELECT gibbonStaffCoverageID FROM gibbonStaffCoverage WHERE notesCoverage LIKE %s",
                            (marker,))
                coverage_ids = [r["gibbonStaffCoverageID"] for r in cur.fetchall()]
                cur.execute("SELECT gibbonMessengerID FROM gibbonMessenger WHERE emailReport LIKE %s",
                            (marker,))
                messenger_ids = [r["gibbonMessengerID"] for r in cur.fetchall()]
                for cid in coverage_ids:
                    cur.execute("DELETE FROM gibbonStaffCoverageDate WHERE gibbonStaffCoverageID=%s", (cid,))
                    cur.execute("DELETE FROM gibbonStaffCoverage WHERE gibbonStaffCoverageID=%s", (cid,))
                for aid in absence_ids:
                    cur.execute("DELETE FROM gibbonStaffAbsenceDate WHERE gibbonStaffAbsenceID=%s", (aid,))
                    cur.execute("DELETE FROM gibbonStaffAbsence WHERE gibbonStaffAbsenceID=%s", (aid,))
                for mid in messenger_ids:
                    cur.execute("DELETE FROM gibbonMessengerReceipt WHERE gibbonMessengerID=%s", (mid,))
                    cur.execute("DELETE FROM gibbonMessengerTarget WHERE gibbonMessengerID=%s", (mid,))
                    cur.execute("DELETE FROM gibbonMessenger WHERE gibbonMessengerID=%s", (mid,))
        self.pg.close()
        self.gibbon.close()

    @staticmethod
    def _marker(action_id: str) -> str:
        return f"[msoe:{action_id}]"

    def stage(self, action: str, payload: dict) -> str:
        record = main.approval_store.stage(
            action, "WRITE",
            f"G4 test {self.ref}", {**payload, "school_id": "default"}
        )
        self.action_ids.append(record)
        return record

    def approve(self, action_id: str, force: bool = False) -> dict:
        status, body = _call(
            "POST", f"/api/v1/approvals/{action_id}/execute",
            {"decision": "approve", "reviewer": "g4-test", "force": force},
        )
        self.assertEqual(status, 200, body)
        return body

    def test_leave_approval_writes_absence_and_is_idempotent(self) -> None:
        action_id = self.stage("CREATE_LEAVE_REQUEST", {
            "person_id": "119", "leave_date": "2026-02-12",
            "reason": f"G4 leave {self.ref}",
        })
        body = self.approve(action_id)
        self.assertEqual(body["status"], "EXECUTED")
        result = body["executed_result"]
        self.assertEqual(result["table"], "gibbonStaffAbsence")
        self.assertFalse(result["failed"])
        with self.gibbon.cursor() as cur:
            cur.execute(
                "SELECT gibbonPersonID, status, comment FROM gibbonStaffAbsence "
                "WHERE gibbonStaffAbsenceID=%s", (result["absence_id"],)
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT date FROM gibbonStaffAbsenceDate WHERE gibbonStaffAbsenceID=%s",
                (result["absence_id"],)
            )
            dates = [r["date"].isoformat() for r in cur.fetchall()]
        self.assertEqual(row["gibbonPersonID"], 119)
        self.assertEqual(row["status"], "Approved")
        self.assertIn(self._marker(action_id), row["comment"])
        self.assertEqual(dates, ["2026-02-12"])

        repeat = self.approve(action_id)
        self.assertTrue(repeat["executed_result"]["idempotent"])
        self.assertEqual(repeat["executed_result"]["absence_id"], result["absence_id"])
        with self.gibbon.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM gibbonStaffAbsence WHERE comment LIKE %s",
                        (f"%{self._marker(action_id)}%",))
            self.assertEqual(cur.fetchone()["n"], 1)

        with self.pg.cursor() as cur:
            cur.execute("SELECT event_type, outcome FROM audit_log "
                        "WHERE detail->>'action_id'=%s ORDER BY id", (action_id,))
            events = [(r[0], r[1]) for r in cur.fetchall()]
        self.assertIn(("approval_decision", "APPROVED"), events)
        self.assertIn(("side_effect", "EXECUTED"), events)

    def test_substitute_approval_writes_coverage(self) -> None:
        action_id = self.stage("ASSIGN_SUBSTITUTE", {
            "person_id": "119", "substitute_person_id": "120",
            "leave_date": "2026-02-13", "subject_needed": "Science",
            "reason": f"G4 cover {self.ref}",
        })
        body = self.approve(action_id)
        result = body["executed_result"]
        self.assertEqual(result["table"], "gibbonStaffCoverage")
        self.assertFalse(result["failed"])
        with self.gibbon.cursor() as cur:
            cur.execute(
                "SELECT gibbonPersonID, gibbonPersonIDCoverage, status, requestType "
                "FROM gibbonStaffCoverage WHERE gibbonStaffCoverageID=%s",
                (result["coverage_id"],)
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT date FROM gibbonStaffCoverageDate WHERE gibbonStaffCoverageID=%s",
                (result["coverage_id"],)
            )
            dates = [r["date"].isoformat() for r in cur.fetchall()]
        self.assertEqual(row["gibbonPersonID"], 119)
        self.assertEqual(row["gibbonPersonIDCoverage"], 120)
        self.assertEqual(row["status"], "Requested")
        self.assertEqual(row["requestType"], "Assigned")
        self.assertEqual(dates, ["2026-02-13"])

        repeat = self.approve(action_id)
        self.assertTrue(repeat["executed_result"]["idempotent"])
        with self.gibbon.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM gibbonStaffCoverage WHERE notesCoverage LIKE %s",
                        (f"%{self._marker(action_id)}%",))
            self.assertEqual(cur.fetchone()["n"], 1)

    def test_parent_letter_approval_creates_draft_and_mailhog_email(self) -> None:
        subject = f"G4 letter {self.ref}"[:60]
        action_id = self.stage("SEND_PARENT_NOTIFICATION", {
            "to": "parent0@synthetic.example", "student_person_id": "518",
            "subject": subject,
            "body": "Approved parent letter for the G4 proof.",
            "channel": "email",
        })
        body = self.approve(action_id)
        result = body["executed_result"]
        self.assertEqual(result["table"], "gibbonMessenger")
        self.assertFalse(result["failed"])
        self.assertEqual(result["status"], "Draft")
        with self.gibbon.cursor() as cur:
            cur.execute(
                "SELECT status, email FROM gibbonMessenger WHERE gibbonMessengerID=%s",
                (result["messenger_id"],)
            )
            messenger = cur.fetchone()
        self.assertEqual((messenger["status"], messenger["email"]), ("Draft", "Y"))

        found = False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not found:
            with urllib.request.urlopen(MAILHOG_API + "/api/v2/messages", timeout=5) as r:
                found = subject in r.read().decode("utf-8", "replace")
            if not found:
                time.sleep(0.25)
        self.assertTrue(found, f"{subject!r} not delivered to MailHog")

        repeat = self.approve(action_id)
        self.assertTrue(repeat["executed_result"]["idempotent"])
        with self.gibbon.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM gibbonMessenger WHERE emailReport LIKE %s",
                        (f"%{self._marker(action_id)}%",))
            self.assertEqual(cur.fetchone()["n"], 1)

    def test_failed_write_is_visible_in_outbox_and_retryable(self) -> None:
        action_id = self.stage("SEND_PARENT_NOTIFICATION", {
            "to": "nobody@invalid.example", "subject": "G4 failure",
            "body": "This recipient cannot be resolved in Gibbon.",
        })
        # Force the write so this exercises outbox failure visibility rather
        # than the preflight blocker that now rejects unresolvable recipients.
        body = self.approve(action_id, force=True)
        self.assertEqual(body["status"], "EXECUTED")
        result = body["executed_result"]
        self.assertTrue(result["failed"])
        self.assertIn("outbox_id", result)

        status, listing = _call("GET", "/api/v1/outbox?status=FAILED")
        self.assertEqual(status, 200, listing)
        rows = [r for r in listing["outbox"] if r["action_id"] == action_id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "FAILED")
        self.assertTrue(rows[0]["last_error"])

        status, retry = _call("POST", f"/api/v1/outbox/{rows[0]['id']}/retry")
        self.assertEqual(status, 200, retry)
        self.assertEqual(retry["outbox"]["status"], "FAILED")
        self.assertGreaterEqual(retry["outbox"]["attempts"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
