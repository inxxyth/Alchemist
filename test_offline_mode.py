"""M7.3 — offline / hotspot mode: nothing leaves the machine.

The demo profile is one switch: ``MSOE_LLM_EXTERNAL=off`` + the synthetic
host + the graph fallback. These tests prove the *claims* ``/health`` makes:

* ``offline.active`` is derived, not hardcoded (it flips when external
  inference is allowed again);
* an agent run and a sinker preview still succeed with every outbound
  transport booby-trapped;
* the runtime reports the python graph fallback when Neo4j is unavailable.
"""

from __future__ import annotations

import os
import urllib.request
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import llm_client
import main
import policy_pack
import security
from agent import AgentServices, run_agent

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
SCHOOL = f"offline-{uuid.uuid4().hex[:8]}"
ALL_PERMISSIONS = frozenset(main.ALL_PERMISSIONS)
HERO_GOAL = "Why did Grade 7 attendance drop this term, and what should we do?"
PORTAL_GOAL = (
    "Fill the ADEK eSIS attendance excusal form in the portal for the top "
    "Grade 7 case."
)


def _conn():
    return psycopg2.connect(**PG, connect_timeout=5)


def _clear_health_cache() -> None:
    main._HEALTH_CACHE["body"] = None
    main._HEALTH_CACHE["at"] = 0.0


@pytest.fixture(scope="module")
def seeded():
    conn = _conn()
    student = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name, gender,
                     grade_level, curriculum_track, school_name, emirate,
                     nationality, parent_full_name, parent_email, parent_phone,
                     vaccination_status, enrollment_date, is_active)
                VALUES (%s,'OFF-A','Layla','Offline','F',7,'British','Offline School',
                        'Dubai','UAE','Parent Offline','parent@example.test',
                        '+971500000010','up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (SCHOOL,),
            )
            student = cur.fetchone()[0]
            for day in ("2026-09-04", "2026-09-11"):
                cur.execute(
                    "INSERT INTO attendance_logs "
                    "(school_id, student_id, attendance_date, status, minutes_present) "
                    "VALUES (%s,%s,%s,'absent',0)",
                    (SCHOOL, student, day),
                )
            cur.execute(
                """
                INSERT INTO staff
                    (school_id, source_staff_id, full_name, email, role, subjects,
                     is_available, max_periods, assigned, is_agency, day_rate)
                VALUES (%s,'OFF-T','Cover Teacher','cover@example.test','teacher',
                        ARRAY['mathematics'],TRUE,6,0,FALSE,NULL)
                """,
                (SCHOOL,),
            )
        conn.commit()
    finally:
        conn.close()

    policy_pack.register_school_pack(SCHOOL, "policy_vault")
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(
        main.NEO4J_URI, auth=(main.NEO4J_USER, main.NEO4J_PASSWORD))
    with driver.session() as session:
        session.run(
            """
            CREATE (s:Student {school_id: $sid, student_id: $student_id, grade_level: 7})
            CREATE (r:RiskFlag {school_id: $sid, type: 'CHRONIC_ATTENDANCE'})
            CREATE (st:Standard {school_id: $sid, code: 'OFF§4', clause_number: '4',
                                 heading: 'Staged Warning Escalation'})
            CREATE (p:Policy {school_id: $sid, title: 'Offline Attendance Policy',
                              reference: 'OFF-ATT', status: 'active',
                              source_file: 'uae_attendance_policy_2025_2026.md'})
            CREATE (s)-[:HAS_RISK]->(r)
            CREATE (r)-[:ADDRESSED_BY]->(st)
            CREATE (st)-[:PART_OF]->(p)
            """,
            sid=SCHOOL, student_id=student,
        )
    try:
        yield {"student_id": student, "driver": driver}
    finally:
        with _conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s",
                            (SCHOOL,))
                cur.execute("DELETE FROM agent_runs WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM staff WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (SCHOOL,))
            conn.commit()
        with driver.session() as session:
            session.run("MATCH (n) WHERE n.school_id=$sid DETACH DELETE n",
                        sid=SCHOOL)
        driver.close()
        policy_pack.clear_school_pack_registry()


def _services() -> AgentServices:
    return AgentServices(
        pg_cursor=main.get_pg_cursor,
        neo4j_session=main.neo4j_session,
        approval_store=main.approval_store,
        outbox=main.action_outbox_store,
        llm=main.llm,
    )


def _run(goal: str) -> dict:
    return run_agent(
        goal, school_id=SCHOOL, services=_services(),
        actor="test", role="service", permissions=ALL_PERMISSIONS,
        max_steps=8, max_llm_calls=6, deadline_s=15.0,
    )


# ---------------------------------------------------------------------------
# /health derives the offline claim
# ---------------------------------------------------------------------------

def test_health_reports_the_offline_profile(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    monkeypatch.setenv("MSOE_DATA_REGION", "uae-north")
    monkeypatch.delenv(llm_client.OPENROUTER_API_KEY_ENV, raising=False)
    monkeypatch.setattr(main, "llm", llm_client.LLMClient())
    _clear_health_cache()

    body = TestClient(main.app).get("/health").json()
    offline = body["offline"]
    assert offline["active"] is True
    assert offline["label"] == "100% offline (MSOE_LLM_EXTERNAL=off)"
    assert offline["components"]["inference"] == "local"
    assert offline["components"]["host"] == "synthetic"
    assert offline["components"]["graph"] in {"neo4j", "python fallback"}
    assert offline["egress"] == []
    assert body["llm"]["external_allowed"] is False
    _clear_health_cache()


def test_health_names_the_egress_when_external_inference_is_allowed(monkeypatch):
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    monkeypatch.setenv(llm_client.OPENROUTER_API_KEY_ENV, "sk-test-offline-mode")
    monkeypatch.setattr(main, "llm", llm_client.LLMClient())
    _clear_health_cache()
    try:
        body = TestClient(main.app).get("/health").json()
    finally:
        monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
        monkeypatch.delenv(llm_client.OPENROUTER_API_KEY_ENV, raising=False)
        monkeypatch.setattr(main, "llm", llm_client.LLMClient())
        _clear_health_cache()

    offline = body["offline"]
    assert body["llm"]["external_allowed"] is True
    assert offline["active"] is False
    assert offline["components"]["inference"] == "external"
    assert any("external inference" in reason for reason in offline["egress"])
    assert offline["label"].startswith("Online")


# ---------------------------------------------------------------------------
# nothing leaves the machine — even with every outbound transport trapped
# ---------------------------------------------------------------------------

class _EgressBomber:
    """Any outbound HTTP call is a test failure."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, *args, **kwargs):
        target = str(args[0] if args else kwargs.get("url", "?"))
        self.calls.append(target)
        raise AssertionError(f"offline mode made an outbound call: {target}")


def test_offline_agent_run_and_sinker_preview_never_touch_the_network(
        seeded, monkeypatch, tmp_path):
    bomber = _EgressBomber()
    monkeypatch.setattr(urllib.request, "urlopen", bomber)
    monkeypatch.setattr(llm_client.LLMClient, "chat", bomber)
    monkeypatch.setattr(llm_client.LLMClient, "chat_json", bomber)
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    security.rate_limiter.reset()
    main.API_KEYS = {SCHOOL: "offline-test-key"}
    _clear_health_cache()

    # 1. The hero goal still reaches a human gate with zero LLM calls.
    run = _run(HERO_GOAL)
    assert run["status"] == "AWAITING_HUMAN", run
    assert run["llm_calls"] == 0
    approval_id = run["outcome"]["approval_id"]
    assert approval_id.startswith("ACT-")
    assert run["outcome"]["outbox_id"] is None

    # 2. The portal goal stages its own approval and the read-only preview
    #    resolves the reviewed fixture.
    portal_run = _run(PORTAL_GOAL)
    assert portal_run["status"] == "AWAITING_HUMAN", portal_run
    portal_id = portal_run["outcome"]["approval_id"]
    client = TestClient(main.app)
    preview = client.get(
        f"/api/v1/sinker/preview?approval_id={portal_id}",
        headers={"X-API-Key": "offline-test-key"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["unresolved"] == []
    assert preview.json()["save_clicked"] is False

    # 3. `/health` still calls itself offline and no socket-shaped call ran.
    health = client.get("/health").json()
    assert health["offline"]["active"] is True
    assert bomber.calls == []
    assert not any(tmp_path.iterdir())  # no side effect on the evidence store


def test_graph_fallback_reports_python_when_neo4j_is_unavailable(
        seeded, monkeypatch):
    """Offline mode must not depend on Neo4j being up."""
    def _no_neo4j():
        raise RuntimeError("Neo4j is down for the offline test")

    monkeypatch.setattr(main, "neo4j_session", _no_neo4j)
    _clear_health_cache()
    try:
        body = TestClient(main.app).get("/health").json()
    finally:
        _clear_health_cache()
    assert body["graph"]["backend"] == "python"
    assert body["offline"]["components"]["graph"] == "python fallback"
    assert body["offline"]["active"] is True
