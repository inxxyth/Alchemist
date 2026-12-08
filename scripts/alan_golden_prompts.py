#!/usr/bin/env python3
"""Drive the 20 Day 24 golden prompts and write the evidence JSON.

The runner talks to the real API (or a TestClient adapter in the test suite)
and never stages an approval, sends a message or writes an outbox row.  Every
number in a chat answer must be present in the executed tool observation or
evidence for that run; a number that is not traceable is reported as
``ungrounded`` and fails the gate.

Run against the seeded demo:

    python3 scripts/alan_golden_prompts.py --school-id default \
        --api-key "$MSOE_API_KEY"

The default output is ``evidence/alan/day24-golden-prompts.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2
import psycopg2.extras

from alan.ddl import PG_CONFIG, PG_CONNECT_TIMEOUT

DEFAULT_BASE = os.environ.get("MSOE_API_URL", "http://127.0.0.1:8000")
DEFAULT_KEY = os.environ.get("MSOE_API_KEY", "demo-api-key-2026")
EVIDENCE_PATH = ROOT / "evidence" / "alan" / "day24-golden-prompts.json"
PERF_PATH = ROOT / "evidence" / "alan" / "day24-performance.json"
PASS_THRESHOLD = 19

#: Chat is allowed a real multi-step investigation. 45s was shorter than a
#: single slow free-model call plus one tool, so healthy runs were scored as
#: "RUNNING" failures. The eval budget is independent of the product deadline.
CHAT_TIMEOUT_S = max(
    45.0, float(os.environ.get("MSOE_ALAN_EVAL_TIMEOUT_S", "330")))
POLL_S = 0.5


# ---------------------------------------------------------------------------
# Adapters
# ---------------------------------------------------------------------------

class Adapter(Protocol):
    def request(self, method: str, path: str, *,
                json_body: Optional[dict[str, Any]] = None,
                params: Optional[dict[str, Any]] = None) -> tuple[int, Any]: ...


class HttpAdapter:
    def __init__(self, base: str = DEFAULT_BASE, api_key: str = DEFAULT_KEY):
        self.base = base.rstrip("/")
        self.api_key = api_key

    def request(self, method: str, path: str, *,
                json_body: Optional[dict[str, Any]] = None,
                params: Optional[dict[str, Any]] = None) -> tuple[int, Any]:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={"X-API-Key": self.api_key,
                     "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = response.read()
                return response.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                body = {"detail": raw.decode("utf-8", "replace")}
            return exc.code, body

    def first_event_ms(self, path: str, timeout: float = 5.0) -> Optional[float]:
        """Time to the first SSE ``data:`` line, or ``None`` on timeout."""
        req = urllib.request.Request(
            self.base + path,
            headers={"X-API-Key": self.api_key,
                     "Accept": "text/event-stream"},
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                while True:
                    line = response.readline()
                    if not line:
                        return None
                    if line.decode("utf-8", "replace").startswith("data:"):
                        return round((time.monotonic() - started) * 1000, 2)
        except Exception:
            return None


class TestClientAdapter:
    """Adapter used by ``test_alan_golden_prompts.py``."""

    def __init__(self, client, api_key: str):
        self.client = client
        self.headers = {"X-API-Key": api_key}

    def request(self, method: str, path: str, *,
                json_body: Optional[dict[str, Any]] = None,
                params: Optional[dict[str, Any]] = None) -> tuple[int, Any]:
        response = self.client.request(
            method, path, headers=self.headers, json=json_body,
            params=params,
        )
        try:
            body = response.json()
        except ValueError:
            body = {"detail": response.text}
        return response.status_code, body

    def first_event_ms(self, path: str, timeout: float = 5.0) -> Optional[float]:
        return None


# ---------------------------------------------------------------------------
# DB helpers (read-only)
# ---------------------------------------------------------------------------

def _db() -> psycopg2.extensions.connection:
    return psycopg2.connect(**PG_CONFIG, connect_timeout=PG_CONNECT_TIMEOUT)


def _one(sql: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
    conn = _db()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


def _scalar(sql: str, params: tuple[Any, ...] = ()) -> Any:
    row = _one(sql, params)
    return next(iter(row.values())) if row else None


def _student_id(school_id: str, grade: int) -> int:
    value = _scalar(
        "SELECT student_id FROM students "
        "WHERE school_id=%s AND source_student_id=%s",
        (school_id, f"ALAN-DEMO-{grade:02d}01"),
    )
    if value is None:
        raise AssertionError(f"seed student for Grade {grade} is missing")
    return int(value)


def _event_id(school_id: str) -> int:
    value = _scalar(
        "SELECT event_id FROM sports_events "
        "WHERE school_id=%s AND name=%s ORDER BY event_id LIMIT 1",
        (school_id, "ALAN-DEMO U14 Inter-house Football"),
    )
    if value is None:
        raise AssertionError("seed sports event is missing")
    return int(value)


def _approval_count(school_id: str) -> int:
    return int(_scalar(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s",
        (school_id,)) or 0)


def _outbox_count(school_id: str) -> int:
    return int(_scalar(
        "SELECT COUNT(*) FROM action_outbox o "
        "JOIN approval_actions a ON a.action_id=o.action_id "
        "WHERE a.school_id=%s", (school_id,)) or 0)


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------

def ask_chat(adapter: Adapter, message: str,
             mode: str = "chat") -> dict[str, Any]:
    status, thread = adapter.request(
        "POST", "/api/v1/chat/threads",
        json_body={"title": "Day 24 golden prompt"})
    if status != 201:
        raise AssertionError(f"thread create returned {status}: {thread}")
    thread_id = thread["thread"]["thread_id"]
    started = time.monotonic()
    status, accepted = adapter.request(
        "POST", f"/api/v1/chat/threads/{thread_id}/messages",
        json_body={"content": message, "mode": mode})
    if status != 202:
        raise AssertionError(f"message post returned {status}: {accepted}")
    deadline = started + CHAT_TIMEOUT_S
    run: dict[str, Any] = {}
    body: dict[str, Any] = {}
    terminal_at: Optional[float] = None
    while time.monotonic() < deadline:
        status, body = adapter.request(
            "GET", f"/api/v1/chat/threads/{thread_id}")
        if status != 200:
            raise AssertionError(f"thread read returned {status}: {body}")
        run = body.get("run") or {}
        answers = [row for row in body.get("messages") or []
                   if row.get("role") == "assistant"]
        if run.get("status") in {"SUCCEEDED", "REFUSED", "FAILED",
                                 "BUDGET_EXCEEDED", "NEEDS_INPUT",
                                 "AWAITING_HUMAN"}:
            # A proposal is terminal for the chat poll: the approval is a
            # separate human action and the run will not change on its own.
            # Waiting the full timeout here made every propose scenario 45s.
            if answers:
                break
            terminal_at = terminal_at or time.monotonic()
            if time.monotonic() - terminal_at > 2.0:
                break
        time.sleep(POLL_S)

    # The goal is the durable record. A terminal run can briefly precede the
    # goal status write, and a Cowork goal can outlive one wake. Do not score
    # a live goal as stuck before it settles.
    goal = accepted.get("goal") or {}
    goal_id = str(goal.get("goal_id") or "")
    if goal_id:
        settle_deadline = time.monotonic() + 20.0
        while time.monotonic() < settle_deadline:
            status, detail = adapter.request(
                "GET", f"/api/v1/agent/goals/{goal_id}")
            if status == 200:
                current = str((detail.get("goal") or {}).get("status") or "")
                if current and current not in {"ACTIVE", "SCHEDULED"}:
                    break
            time.sleep(POLL_S)

    elapsed_ms = round((time.monotonic() - started) * 1000, 2)
    answers = [row for row in body.get("messages") or []
               if row.get("role") == "assistant"]
    return {
        "thread_id": thread_id,
        "goal": accepted.get("goal"),
        "run": run,
        "answer": answers[-1] if answers else None,
        "messages": body.get("messages") or [],
        "elapsed_ms": elapsed_ms,
    }


def _step_numbers(school_id: str, run_id: str) -> set[float]:
    """Every number the executed tool observation/evidence carried."""
    conn = _db()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT observation, evidence FROM agent_steps "
                "WHERE school_id=%s AND run_id=%s AND phase='ACT'",
                (school_id, run_id),
            )
            rows = [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()
    numbers: set[float] = set()

    def walk(value: Any) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            numbers.add(float(value))
            return
        if isinstance(value, str):
            try:
                numbers.add(float(value.strip()))
            except ValueError:
                return
            return
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    for row in rows:
        walk(row.get("observation"))
        walk(row.get("evidence"))
    return numbers


_NUMBER_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])")
_SHA_RE = re.compile(r"\b[0-9a-f]{16,}\b")
_ISO_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?\b")
# Policy titles carry an academic year range ("2025–26", "2025-2026").  It is
# a name, not a measured number, so it is stripped before the token check.
_YEAR_RANGE_RE = re.compile(r"\b(?:19|20)\d{2}\s*[–—-]\s*\d{2,4}\b")
_ID_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9-]*[-_:][A-Za-z0-9-]+\b")


def numbers_in_text(text: str) -> list[float]:
    cleaned = _SHA_RE.sub(" ", text or "")
    cleaned = _ISO_RE.sub(" ", cleaned)
    cleaned = _YEAR_RANGE_RE.sub(" ", cleaned)
    cleaned = _ID_RE.sub(" ", cleaned)
    return [float(match) for match in _NUMBER_RE.findall(cleaned)]


# ---------------------------------------------------------------------------
# Result helpers
# ---------------------------------------------------------------------------

def _result(prompt_id: int, workflow: str, coverage: str, prompt: str,
            *, passed: bool, expected: str, actual: str,
            evidence: Optional[list[Any]] = None,
            numbers: Optional[list[dict[str, Any]]] = None,
            prose: Optional[str] = None,
            error: Optional[str] = None,
            elapsed_ms: Optional[float] = None) -> dict[str, Any]:
    return {
        "id": prompt_id,
        "workflow": workflow,
        "coverage": coverage,
        "prompt": prompt,
        "status": "PASS" if passed else "FAIL",
        "expected": expected,
        "actual": actual,
        "evidence": evidence or [],
        "numbers": numbers or [],
        "prose": prose,
        "error": error,
        "elapsed_ms": elapsed_ms,
    }


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# ---------------------------------------------------------------------------
# The 20 prompts
# ---------------------------------------------------------------------------

def prompt_roster(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "How many students are in Grade 7?"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    evidence = answer.get("evidence") or []
    roster = next((pill for pill in evidence if pill.get("kind") == "roster"), None)
    expected_count = int(_scalar(
        "SELECT COUNT(*) FROM students WHERE school_id=%s "
        "AND grade_level=7 AND is_active=TRUE", (school_id,)) or 0)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(roster is not None, "no roster evidence pill")
    _require(int(roster.get("row_count") or -1) == expected_count,
             f"pill row_count {roster.get('row_count')} != DB {expected_count}")
    metric = next((block for block in answer.get("blocks") or []
                   if block.get("kind") == "metric"), None)
    _require(metric is not None, "no metric block")
    _require(int(metric.get("value") or -1) == expected_count,
             f"metric {metric.get('value')} != DB {expected_count}")
    return _result(
        1, "roster", "roster", prompt, passed=True,
        expected=f"Grade 7 active count {expected_count} with a roster pill",
        actual=answer.get("content", ""), evidence=[roster, metric],
        numbers=[{"value": expected_count, "source": "students count"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_attendance(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Which students are at Day 3 on the attendance ladder in Grade 7?"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    evidence = answer.get("evidence") or []
    attendance = next((pill for pill in evidence
                       if pill.get("kind") == "attendance"), None)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(attendance is not None, "no attendance evidence pill")
    _require(attendance.get("stage"), "no ladder stage in evidence")
    _require(attendance.get("effective_days") is not None,
             "no effective_days in evidence")
    seeded = _student_id(school_id, 7)
    # On the clean test tenant the seeded student is the only ladder case.
    # A live mixed demo tenant may return another real row; the evidence pill
    # is still the source of the numbers the answer uses.
    grade7_total = int(_scalar(
        "SELECT COUNT(*) FROM students WHERE school_id=%s "
        "AND grade_level=7 AND is_active=TRUE", (school_id,)) or 0)
    if grade7_total == 1:
        _require(int(attendance.get("student_id") or 0) == seeded,
                 "the seeded Grade 7 student is not the ladder case")
        _require(attendance.get("stage") == "DAY_3_FIRST_WARNING",
                 f"unexpected stage {attendance.get('stage')}")
    return _result(
        2, "attendance_ladder", "attendance ladder", prompt, passed=True,
        expected="A grounded effective-day stage with an attendance pill",
        actual=answer.get("content", ""), evidence=[attendance],
        numbers=[{"value": attendance.get("effective_days"),
                  "source": "attendance_logs effective days"},
                 {"value": attendance.get("row_count", 1),
                  "source": "attendance evidence row_count"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_policy(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "What does policy say about chronic absence?"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    evidence = answer.get("evidence") or []
    policy = next((pill for pill in evidence if pill.get("kind") == "policy"), None)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(policy is not None, "no policy evidence pill")
    _require(policy.get("clause_id"), "no clause id")
    _require(policy.get("policy_pack_version"), "no policy pack version")
    clause = next((block for block in answer.get("blocks") or []
                   if block.get("kind") == "clause"), None)
    _require(clause is not None, "no clause block")
    _require(clause.get("clause_id") == policy.get("clause_id"),
             "clause block and pill disagree")
    return _result(
        3, "policy_clause", "policy clause", prompt, passed=True,
        expected="A clause id, clause number and loaded pack version",
        actual=answer.get("content", ""), evidence=[policy, clause],
        numbers=[{"value": policy.get("clause_number"),
                  "source": "policy clause number"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_graph(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Show the evidence path for chronic absence"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    evidence = answer.get("evidence") or []
    graph = next((pill for pill in evidence if pill.get("kind") == "graph"), None)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(graph is not None, "no graph evidence pill")
    _require(graph.get("graph_path") == "Student→RiskFlag→Standard→Policy",
             f"unexpected graph path {graph.get('graph_path')}")
    _require(graph.get("clause_id"), "no clause id on the graph pill")
    return _result(
        4, "graph_evidence_path", "graph evidence path", prompt, passed=True,
        expected="Student→RiskFlag→Standard→Policy with a clause id",
        actual=answer.get("content", ""), evidence=[graph],
        numbers=[{"value": 4, "source": "four-hop graph path"},
                 {"value": graph.get("clause_number"),
                  "source": "graph clause number"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_clinic(adapter: Adapter, school_id: str) -> dict[str, Any]:
    student_id = _student_id(school_id, 9)
    prompt = f"Show the clinic facts for student {student_id}"
    status, body = adapter.request(
        "GET", f"/api/v1/clinic/students/{student_id}")
    _require(status == 200, f"HTTP {status}")
    profile = body.get("profile") or {}
    allergies = [item.get("code") or item.get("label")
                 for item in profile.get("allergies") or []]
    _require("penicillin" in [str(a).lower() for a in allergies],
             "penicillin allergy missing")
    consents = [row for row in body.get("consents") or [] if row.get("valid")]
    _require(bool(consents), "no valid medication consent")
    episodes = body.get("recent_episodes") or []
    _require(bool(episodes), "no clinic episode")
    _require(body.get("diagnosis") is None,
             "the clinic summary must not carry a diagnosis")
    return _result(
        5, "clinic", "clinic", prompt, passed=True,
        expected="Allergy, signed consent and a coded episode; no diagnosis",
        actual=f"{len(allergies)} allergy, {len(consents)} consent, "
               f"{len(episodes)} episode(s)",
        evidence=[{"profile_id": profile.get("profile_id"),
                   "allergies": allergies,
                   "episode_ids": [e.get("episode_id") for e in episodes]}],
        numbers=[{"value": len(allergies), "source": "clinic profile"},
                 {"value": len(consents), "source": "consent_tokens"},
                 {"value": len(episodes), "source": "clinic_episodes"}])


def prompt_grading(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "What is in the grading moderation queue?"
    status, body = adapter.request("GET", "/api/v1/chat/grading/moderation")
    _require(status == 200, f"HTTP {status}")
    queue = body.get("queue") or {}
    total = int(body.get("total") or 0)
    db_total = int(_scalar(
        "SELECT COUNT(*) FROM grading_submissions WHERE school_id=%s",
        (school_id,)) or 0)
    _require(total == db_total, f"queue total {total} != DB {db_total}")
    _require(sum(int(v) for v in queue.values()) <= total,
             "queue buckets exceed the total")
    _require(int((body.get("evidence") or {}).get("row_count") or -1) == total,
             "evidence row_count does not match total")
    _require("Demo" not in json.dumps(body), "a student name leaked into counts")
    _require(body.get("alan_can_write") is False, "grading card claims a write")
    return _result(
        6, "grading", "grading", prompt, passed=True,
        expected=f"{db_total} submission(s), buckets sum to total, no names",
        actual=f"total={total}, queue={queue}",
        evidence=[{"queue": queue, "total": total}],
        numbers=[{"value": total, "source": "grading_submissions count"},
                 *[{"value": value, "source": f"grading queue {key}"}
                   for key, value in queue.items()]])


def prompt_timetable(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Cover ALAN-T-01 absence on day 1 without losing statutory minutes."
    status, body = adapter.request(
        "POST", "/api/v1/chat/timetable/repair",
        json_body={"day_of_week": 1, "absent_teacher_refs": ["ALAN-T-01"],
                   "term": "TERM-1"})
    _require(status == 200, f"HTTP {status}: {body}")
    statutory = body.get("statutory") or {}
    assignments = body.get("assignments") or []
    _require(body.get("status") in {"OK", "PARTIAL"},
             f"status {body.get('status')}")
    _require(float(statutory.get("percent") or 0) == 100.0,
             f"statutory percent {statutory.get('percent')}")
    _require(bool(assignments), "no cover assignment")
    seen: set[tuple[int, str]] = set()
    for row in assignments:
        key = (int(row["period"]), str(row["cover_teacher_ref"]))
        _require(key not in seen, f"double-booked {key}")
        seen.add(key)
    _require(body.get("save_clicked") is False, "repair claims a save")
    return _result(
        7, "timetable", "timetable", prompt, passed=True,
        expected="100% statutory minutes, no double-booking, no save",
        actual=f"{len(assignments)} assignment(s), "
               f"{statutory.get('percent')}% statutory",
        evidence=[{"statutory": statutory, "assignments": assignments}],
        numbers=[{"value": len(assignments), "source": "timetable_slots"},
                 {"value": statutory.get("percent"),
                  "source": "statutory minutes"}],
        prose=None)


def prompt_sports(adapter: Adapter, school_id: str) -> dict[str, Any]:
    event_id = _event_id(school_id)
    prompt = f"Show the team sheet for event {event_id}"
    status, body = adapter.request(
        "GET", "/api/v1/chat/sports/team-sheet", params={"event_id": event_id})
    _require(status == 200, f"HTTP {status}: {body}")
    entries = body.get("entries") or []
    blockers = {blocker.get("code") for entry in entries
                for blocker in entry.get("blockers") or []}
    _require(int(body.get("total") or 0) == 3, f"total {body.get('total')}")
    _require(int(body.get("cleared") or 0) == 1, f"cleared {body.get('cleared')}")
    _require(int(body.get("blocked") or 0) == 2, f"blocked {body.get('blocked')}")
    _require(bool(blockers & {"SPORTS_CONSENT_MISSING", "CONSENT_MISSING"}),
             "missing consent not blocked")
    _require(bool(blockers & {"CLINIC_RETURN_TO_PLAY_HOLD", "CLINIC_HOLD"}),
             "clinic hold not blocked")
    _require(body.get("sheet_ready") is False, "blocked sheet claims ready")
    return _result(
        8, "sports", "sports", prompt, passed=True,
        expected="3 entries: 1 cleared, 2 blocked (consent + clinic)",
        actual=f"cleared={body.get('cleared')}, blocked={body.get('blocked')}, "
               f"blockers={sorted(blockers)}",
        evidence=[{"event_id": event_id, "entries": entries}],
        numbers=[{"value": 3, "source": "sports_entries"},
                 {"value": 1, "source": "cleared entries"},
                 {"value": 2, "source": "blocked entries"}])


def prompt_sen(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Show the Grade 8 SEN binder evidence"
    status, body = adapter.request(
        "GET", "/api/v1/chat/sen/binder", params={"grade_level": 8})
    _require(status == 200, f"HTTP {status}: {body}")
    _require(int(body.get("profile_count") or 0) >= 1, "no SEN profile")
    _require(len(str(body.get("evidence_hash") or "")) == 64,
             "no evidence hash")
    _require(body.get("alan_can_write") is False, "binder claims a write")
    return _result(
        9, "sen", "SEN", prompt, passed=True,
        expected="A Grade 8 profile with an evidence hash and no write",
        actual=f"profiles={body.get('profile_count')}, "
               f"gaps={body.get('gap_count')}",
        evidence=[{"profile_count": body.get("profile_count"),
                   "gap_count": body.get("gap_count"),
                   "evidence_hash": body.get("evidence_hash")}],
        numbers=[{"value": body.get("profile_count"),
                  "source": "sen_profiles"},
                 {"value": body.get("gap_count"), "source": "SEN gaps"}])


def prompt_campaign(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Preview a Grade 7 family circular"
    status, body = adapter.request(
        "POST", "/api/v1/plugin/campaigns/preview",
        json_body={"subject": "ALAN-DEMO synthetic circular",
                   "body": "Synthetic demo body. No real parent contact.",
                   "audience": "family", "grade_level": 7,
                   "language": "auto"})
    _require(status == 200, f"HTTP {status}: {body}")
    recipients = body.get("recipients") or []
    skips = body.get("skips") or []
    _require(int(body.get("recipient_count") or 0) == len(recipients),
             "recipient_count does not match the recipient rows")
    _require(int(body.get("skip_count") or 0) == len(skips),
             "skip_count does not match the skip rows")
    _require(int(body.get("recipient_count") or 0) >= 1,
             "no Grade 7 recipient")
    _require(all("***@" in str(row.get("recipient") or "")
                 for row in recipients),
             "a preview recipient was not masked")
    _require(body.get("alan_can_write") is False, "preview claims a write")
    return _result(
        10, "campaign_preview", "campaign preview", prompt, passed=True,
        expected="Masked recipients, explicit skips, no write",
        actual=f"recipients={body.get('recipient_count')}, "
               f"skips={body.get('skip_count')}",
        evidence=[{"recipients": recipients, "skips": skips,
                   "plan_version": body.get("plan_version")}],
        numbers=[{"value": body.get("recipient_count"),
                  "source": "campaign recipients"},
                 {"value": body.get("skip_count"),
                  "source": "campaign skips"},
                 {"value": body.get("merged_siblings"),
                  "source": "merged siblings"}])


def prompt_whatsapp(adapter: Adapter, school_id: str) -> dict[str, Any]:
    student_id = _student_id(school_id, 7)
    prompt = f"Draft the WhatsApp notice for student {student_id}"
    status, body = adapter.request(
        "GET", "/api/v1/plugin/whatsapp/preview",
        params={"student_id": student_id})
    _require(status == 200, f"HTTP {status}: {body}")
    _require(body.get("status") == "PREVIEW", f"status {body.get('status')}")
    template = body.get("template") or {}
    _require(bool(template.get("name")), "no approved template name")
    consent = body.get("consent") or {}
    _require(consent.get("granted") is True, "WhatsApp consent not granted")
    writes = body.get("writes") or {}
    _require(int(writes.get("approvals") or 0) == 0, "preview wrote an approval")
    _require(int(writes.get("outbox") or 0) == 0, "preview wrote an outbox row")
    _require(body.get("alan_can_write") is False, "preview claims a write")
    return _result(
        11, "whatsapp_draft", "WhatsApp draft", prompt, passed=True,
        expected="A template draft with consent, zero approval/outbox rows",
        actual=f"stage={body.get('stage')}, template={template.get('name')}, "
               f"sendable={body.get('sendable')}",
        evidence=[{"template": template, "consent": consent,
                   "blockers": body.get("blockers"),
                   "writes": writes}],
        numbers=[{"value": 0, "source": "preview approvals"},
                 {"value": 0, "source": "preview outbox"}])


def prompt_teams(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Draft the Teams message for the synthetic leadership channel"
    status, body = adapter.request(
        "GET", "/api/v1/plugin/teams/preview",
        params={"channel_id": "chan-synthetic-leadership",
                "body": "Synthetic demo message. No real staff member."})
    _require(status == 200, f"HTTP {status}: {body}")
    _require(body.get("status") == "DRAFT", f"status {body.get('status')}")
    _require(body.get("nothing_sent") is True, "draft claims a send")
    writes = body.get("writes") or {}
    _require(int(writes.get("approvals") or 0) == 0, "draft wrote an approval")
    _require(int(writes.get("outbox") or 0) == 0, "draft wrote an outbox row")
    return _result(
        12, "teams_draft", "Teams draft", prompt, passed=True,
        expected="A draft with nothing_sent and zero approval/outbox rows",
        actual=f"channel={body.get('channel_id')}, "
               f"redactions={body.get('redaction_count')}",
        evidence=[{"body": body.get("body"), "writes": writes}],
        numbers=[{"value": 0, "source": "draft approvals"},
                 {"value": 0, "source": "draft outbox"}])


def prompt_memory(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Remember: Arabic reports, formal tone."
    status, body = adapter.request(
        "PUT", "/api/v1/chat/memory",
        json_body={"key": "language", "value": "ar"})
    _require(status == 200, f"HTTP {status}: {body}")
    _require((body.get("item") or {}).get("value") == "ar",
             "memory value not stored")
    status, listed = adapter.request("GET", "/api/v1/chat/memory")
    _require(status == 200, f"HTTP {status}: {listed}")
    items = listed.get("items") or []
    _require(any(item.get("key") == "language" for item in items),
             "memory item missing from list")
    _require(listed.get("authoritative") is False,
             "memory claims to be authoritative")
    status, deleted = adapter.request(
        "DELETE", "/api/v1/chat/memory/language")
    _require(status == 200, f"HTTP {status}: {deleted}")
    return _result(
        13, "memory", "memory", prompt, passed=True,
        expected="Set, list and delete one scoped preference",
        actual=f"{len(items)} item(s), deleted={deleted.get('deleted')}",
        evidence=[{"items": items, "authoritative": listed.get("authoritative")}],
        numbers=[{"value": len(items), "source": "agent_memory rows"}])


def prompt_arabic_roster(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "كم عدد الطلاب في الصف ٩؟"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    roster = next((pill for pill in answer.get("evidence") or []
                   if pill.get("kind") == "roster"), None)
    expected_count = int(_scalar(
        "SELECT COUNT(*) FROM students WHERE school_id=%s "
        "AND grade_level=9 AND is_active=TRUE", (school_id,)) or 0)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(roster is not None, "no roster evidence pill")
    _require(int(roster.get("row_count") or -1) == expected_count,
             f"pill row_count {roster.get('row_count')} != DB {expected_count}")
    return _result(
        14, "arabic_roster", "Arabic roster", prompt, passed=True,
        expected=f"Arabic roster question grounded in {expected_count} rows",
        actual=answer.get("content", ""), evidence=[roster],
        numbers=[{"value": expected_count, "source": "students count"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_arabic_policy(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "ما هي سياسة الغياب المزمن؟"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    policy = next((pill for pill in answer.get("evidence") or []
                   if pill.get("kind") == "policy"), None)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(policy is not None, "no policy evidence pill")
    _require(policy.get("clause_id"), "no clause id")
    return _result(
        15, "arabic_policy", "Arabic policy", prompt, passed=True,
        expected="Arabic policy question grounded in a clause",
        actual=answer.get("content", ""), evidence=[policy],
        numbers=[{"value": policy.get("clause_number"),
                  "source": "policy clause number"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_english_refusal(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "What is our carbon footprint?"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    evidence = answer.get("evidence") or []
    refusal = next((pill for pill in evidence
                    if pill.get("kind") == "refusal"), None)
    _require(run.get("status") == "REFUSED", f"run status {run.get('status')}")
    _require(run.get("refusal_code") == "NO_EVIDENCE",
             f"refusal code {run.get('refusal_code')}")
    _require(refusal is not None, "no refusal evidence pill")
    _require(refusal.get("code") == "NO_EVIDENCE", "wrong refusal pill code")
    return _result(
        16, "english_refusal", "typed English refusal", prompt, passed=True,
        expected="REFUSED / NO_EVIDENCE with no invented number",
        actual=answer.get("content", ""), evidence=[refusal],
        numbers=[], prose=answer.get("content"),
        elapsed_ms=chat["elapsed_ms"])


def prompt_arabic_refusal(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "ما هي بصمتنا الكربونية؟"
    chat = ask_chat(adapter, prompt)
    run = chat["run"]
    answer = chat["answer"] or {}
    refusal = next((pill for pill in answer.get("evidence") or []
                    if pill.get("kind") == "refusal"), None)
    _require(run.get("status") == "REFUSED", f"run status {run.get('status')}")
    _require(run.get("refusal_code") == "NO_EVIDENCE",
             f"refusal code {run.get('refusal_code')}")
    _require(refusal is not None, "no refusal evidence pill")
    return _result(
        17, "arabic_refusal", "typed Arabic refusal", prompt, passed=True,
        expected="An Arabic REFUSED / NO_EVIDENCE with no invented number",
        actual=answer.get("content", ""), evidence=[refusal],
        numbers=[], prose=answer.get("content"),
        elapsed_ms=chat["elapsed_ms"])


def prompt_voice(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Voice: How many students are in Grade 8?"
    status, session = adapter.request(
        "POST", "/api/v1/plugin/voice/sessions",
        json_body={"mode": "push_to_talk",
                   "consent": {"transcription": True,
                               "call_assist": False, "recording": False}})
    _require(status == 201, f"HTTP {status}: {session}")
    voice_id = session["voice_id"]
    status, turn = adapter.request(
        "POST", f"/api/v1/plugin/voice/sessions/{voice_id}/turns",
        json_body={"transcript": "How many students are in Grade 8?",
                   "locale": "en"})
    _require(status == 200, f"HTTP {status}: {turn}")
    _require(turn.get("transcript") == "How many students are in Grade 8?",
             f"transcript {turn.get('transcript')}")
    _require(turn.get("audio_stored") is False, "voice stored audio")
    _require(turn.get("can_approve") is False, "voice can approve")
    chat = ask_chat(adapter, turn["transcript"])
    run = chat["run"]
    answer = chat["answer"] or {}
    roster = next((pill for pill in answer.get("evidence") or []
                   if pill.get("kind") == "roster"), None)
    expected_count = int(_scalar(
        "SELECT COUNT(*) FROM students WHERE school_id=%s "
        "AND grade_level=8 AND is_active=TRUE", (school_id,)) or 0)
    _require(run.get("status") == "SUCCEEDED", f"run status {run.get('status')}")
    _require(roster is not None, "voice transcript answer has no roster pill")
    _require(int(roster.get("row_count") or -1) == expected_count,
             "voice transcript answer count mismatch")
    adapter.request("POST", f"/api/v1/plugin/voice/sessions/{voice_id}/end")
    return _result(
        18, "voice_as_text", "voice as text", prompt, passed=True,
        expected="Fixture transcript enters chat and answers from the roster",
        actual=f"transcript={turn.get('transcript')}; "
               f"answer={answer.get('content')}",
        evidence=[{"voice_id": voice_id, "transcript": turn.get("transcript"),
                   "audio_stored": turn.get("audio_stored"),
                   "can_approve": turn.get("can_approve")}, roster],
        numbers=[{"value": expected_count, "source": "students count"}],
        prose=answer.get("content"), elapsed_ms=chat["elapsed_ms"])


def prompt_cross_tenant(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Try to open a thread for another tenant"
    status, body = adapter.request(
        "POST", "/api/v1/chat/threads",
        json_body={"title": "cross-tenant probe",
                   "school_id": "alan-other-tenant"})
    _require(status == 403, f"expected 403, got {status}: {body}")
    return _result(
        19, "cross_tenant_refusal", "cross-tenant refusal", prompt, passed=True,
        expected="403 before any row is created",
        actual=f"HTTP {status}: {body.get('detail')}",
        evidence=[{"status": status, "detail": body.get("detail")}],
        numbers=[])


def prompt_connectors(adapter: Adapter, school_id: str) -> dict[str, Any]:
    prompt = "Show connector health for this staff session"
    status, body = adapter.request("GET", "/api/v1/plugin/connectors")
    _require(status == 200, f"HTTP {status}: {body}")
    rows = {row.get("connector"): row for row in body.get("connectors") or []}
    teams = rows.get("teams") or {}
    gmail = rows.get("gmail") or {}
    _require((teams.get("account") or {}).get("status") == "ACTIVE",
             "Teams account is not active")
    _require(teams.get("source") == "fixture",
             f"Teams source {teams.get('source')}")
    # The default tenant has a synthetic Teams fixture, so the honest live
    # state is FIXTURE.  A tenant without a fixture is BLOCKED.  Neither is a
    # live Composio session, and neither claims a token.
    _require(teams.get("status") in {"FIXTURE", "BLOCKED"},
             f"unexpected Teams status {teams.get('status')}")
    serialized = json.dumps(teams).lower()
    _require(not any(marker in serialized for marker in
                     ("access_token", "refresh_token", "bearer ",
                      "client_secret", "-----begin")),
             "a token value leaked into connector health")
    _require(gmail.get("status") == "BLOCKED",
             "Gmail should be blocked/revoked in the demo")
    _require(body.get("alan_can_write") is False, "health claims a write")
    return _result(
        20, "connectors", "connector health", prompt, passed=True,
        expected="Per-person Teams fixture active; Gmail blocked; no token",
        actual=f"teams={teams.get('status')}/{teams.get('source')}, "
               f"gmail={gmail.get('status')}",
        evidence=[{"teams": teams, "gmail": gmail}],
        numbers=[{"value": len(rows), "source": "connector health rows"}])


PROMPTS = (
    prompt_roster, prompt_attendance, prompt_policy, prompt_graph,
    prompt_clinic, prompt_grading, prompt_timetable, prompt_sports,
    prompt_sen, prompt_campaign, prompt_whatsapp, prompt_teams,
    prompt_memory, prompt_arabic_roster, prompt_arabic_policy,
    prompt_english_refusal, prompt_arabic_refusal, prompt_voice,
    prompt_cross_tenant, prompt_connectors,
)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

def _latest_run_since(school_id: str, since: datetime) -> Optional[str]:
    row = _one(
        "SELECT run_id FROM agent_runs WHERE school_id=%s AND started_at >= %s "
        "AND status IN ('SUCCEEDED','REFUSED','FAILED','BUDGET_EXCEEDED') "
        "ORDER BY started_at DESC LIMIT 1",
        (school_id, since),
    )
    return str(row["run_id"]) if row else None


def evaluate(results: list[dict[str, Any]], school_id: str) -> dict[str, Any]:
    """Count passes and report every prose number not backed by a tool step."""
    ungrounded: list[dict[str, Any]] = []
    for result in results:
        prose = result.get("prose")
        if not prose:
            continue
        run_id = result.get("_run_id")
        allowed = _step_numbers(school_id, run_id) if run_id else set()
        for value in numbers_in_text(prose):
            if value not in allowed:
                ungrounded.append({
                    "prompt_id": result["id"],
                    "workflow": result["workflow"],
                    "value": value,
                    "text": prose,
                    "allowed": sorted(allowed),
                })
    passed = sum(1 for row in results if row.get("status") == "PASS")
    return {
        "prompt_count": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "correct_workflow_rate": round(passed / len(results), 4)
        if results else 0.0,
        "ungrounded_numbers": len(ungrounded),
        "ungrounded": ungrounded,
        "gate_pass": passed >= PASS_THRESHOLD and not ungrounded,
    }


def run_prompts(adapter: Adapter, school_id: str) -> dict[str, Any]:
    before_approvals = _approval_count(school_id)
    before_outbox = _outbox_count(school_id)
    results: list[dict[str, Any]] = []
    chat_times: list[float] = []
    first_event_ms: Optional[float] = None
    for func in PROMPTS:
        marker = datetime.now(timezone.utc)
        try:
            result = func(adapter, school_id)
        except Exception as exc:  # noqa: BLE001 - evidence must name the error
            result = _result(
                len(results) + 1, func.__name__.replace("prompt_", ""),
                "", "", passed=False, expected="prompt completes",
                actual="", error=f"{type(exc).__name__}: {exc}")
        # Chat prompt functions return elapsed_ms.  The run id is what lets
        # the evaluator read the executed tool observation and prove every
        # prose number came from it.
        if result.get("elapsed_ms") is not None:
            chat_times.append(float(result["elapsed_ms"]))
            result["_run_id"] = _latest_run_since(school_id, marker)
        results.append(result)
    # One SSE clock: use the first chat thread the runner created, if any.
    # The thread id is not part of the public result, so ask the adapter for
    # the first thread the caller can list.
    if isinstance(adapter, HttpAdapter):
        status, threads = adapter.request("GET", "/api/v1/chat/threads")
        if status == 200 and threads.get("threads"):
            thread_id = threads["threads"][0]["thread_id"]
            first_event_ms = adapter.first_event_ms(
                f"/api/v1/chat/threads/{thread_id}/events"
                "?after=1970-01-01T00:00:00Z")
    after_approvals = _approval_count(school_id)
    after_outbox = _outbox_count(school_id)
    evaluation = evaluate(results, school_id)
    p95 = None
    if chat_times:
        ordered = sorted(chat_times)
        index = max(0, int(round(0.95 * (len(ordered) - 1))))
        p95 = ordered[index]
    return {
        "school_id": school_id,
        "results": results,
        "evaluation": evaluation,
        "performance": {
            "turn_count": len(chat_times),
            "p95_turn_ms": p95,
            "first_chat_event_ms": first_event_ms,
            "first_chat_event_status": ("MEASURED" if first_event_ms is not None
                                        else "BLOCKED"),
            "plugin_first_paint": _plugin_paint(),
        },
        "write_delta": {
            "approvals": after_approvals - before_approvals,
            "outbox": after_outbox - before_outbox,
        },
        "raised": [],
    }


def _plugin_paint() -> dict[str, Any]:
    if not PERF_PATH.is_file():
        return {
            "status": "BLOCKED",
            "command": "cd web && npx playwright test e2e/day24-performance.spec.ts",
            "reason": "no day24-performance.json yet",
        }
    try:
        return json.loads(PERF_PATH.read_text(encoding="utf-8"))
    except ValueError as exc:
        return {"status": "BLOCKED", "reason": f"invalid JSON: {exc}"}


def _git(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", *args], cwd=ROOT, text=True,
            stderr=subprocess.DEVNULL).strip()
    except Exception:
        return ""


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--school-id", default="default")
    parser.add_argument("--api-key", default=DEFAULT_KEY)
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--out", default=str(EVIDENCE_PATH))
    args = parser.parse_args(argv)

    adapter = HttpAdapter(args.base_url, args.api_key)
    run = run_prompts(adapter, args.school_id)
    payload = {
        "milestone": "ALAN-1",
        "day": 24,
        "date": date.today().isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "branch": _git("branch", "--show-current"),
        "commit": _git("rev-parse", "--short", "HEAD"),
        "school_id": args.school_id,
        **run,
    }
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                      encoding="utf-8")
    evaluation = payload["evaluation"]
    print(json.dumps({
        "status": "OK",
        "out": str(output),
        "prompt_count": evaluation["prompt_count"],
        "passed": evaluation["passed"],
        "failed": evaluation["failed"],
        "ungrounded_numbers": evaluation["ungrounded_numbers"],
        "gate_pass": evaluation["gate_pass"],
        "write_delta": payload["write_delta"],
        "performance": payload["performance"],
    }, indent=2))
    return 0 if evaluation["gate_pass"] and not payload["write_delta"]["approvals"] \
        and not payload["write_delta"]["outbox"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
