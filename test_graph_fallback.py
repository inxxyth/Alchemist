"""M4.1 — Python/SQL graph fallback parity with Neo4j.

The fallback is only acceptable if it returns the *same four-hop evidence*
as the live graph. These tests build a real Neo4j graph from the same policy
pack and PostgreSQL rows the fallback reads, then compare key-by-key. A second
group drives the API with Neo4j down and proves `/health` names the active
backend and the agent tool still produces a four-hop path.
"""

from __future__ import annotations

import os
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from neo4j import GraphDatabase

import build_knowledge_graph
import graph_fallback
import main
import policy_pack
from agent.schema import AgentServices
from agent.tools import TOOLS, ToolContext

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
SCHOOL = f"graph-{uuid.uuid4().hex[:8]}"
OTHER_SCHOOL = f"{SCHOOL}-other"
PACK = "policy_vault"


def _conn():
    return psycopg2.connect(**PG, connect_timeout=5)


def _insert_student(cur, school_id: str, source: str, first: str, last: str,
                    grade: int, vaccination: str) -> int:
    cur.execute(
        """
        INSERT INTO students
            (school_id, source_student_id, first_name, last_name, gender,
             grade_level, curriculum_track, school_name, emirate,
             nationality, parent_full_name, parent_email, parent_phone,
             vaccination_status, enrollment_date, is_active)
        VALUES (%s,%s,%s,%s,'F',%s,'British','Fallback School','Dubai',
                'UAE','Parent Fallback','parent@example.test','+971500000099',
                %s,'2026-08-25',TRUE)
        RETURNING student_id
        """,
        (school_id, source, first, last, grade, vaccination),
    )
    return int(cur.fetchone()[0])


@pytest.fixture(scope="module")
def seeded():
    policy_pack.register_school_pack(SCHOOL, PACK)
    policy_pack.register_school_pack(OTHER_SCHOOL, PACK)
    conn = _conn()
    ids: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            # Chronic attendance: zero present days of five.
            ids["chronic"] = _insert_student(
                cur, SCHOOL, "GF-1", "Chronically", "Absent", 7, "up_to_date")
            for day in ("2026-09-01", "2026-09-02", "2026-09-03",
                        "2026-09-04", "2026-09-07"):
                cur.execute(
                    "INSERT INTO attendance_logs "
                    "(school_id, student_id, attendance_date, status, minutes_present) "
                    "VALUES (%s,%s,%s,'absent',0)",
                    (SCHOOL, ids["chronic"], day),
                )
            # Vaccination expired.
            ids["vax"] = _insert_student(
                cur, SCHOOL, "GF-2", "Vaccine", "Lapsed", 8, "expired")
            # Fee overdue.
            ids["fee"] = _insert_student(
                cur, SCHOOL, "GF-3", "Fee", "Arrears", 9, "up_to_date")
            cur.execute(
                """
                INSERT INTO fee_ledgers
                    (school_id, student_id, invoice_number, term_label,
                     amount_due, amount_paid, due_date, status, days_overdue)
                VALUES (%s,%s,'GF-INV','Term 1',1000,0,'2026-07-01','overdue',90)
                """,
                (SCHOOL, ids["fee"]),
            )
            # Other tenant — must never leak into this school's fallback rows.
            ids["other"] = _insert_student(
                cur, OTHER_SCHOOL, "GF-O", "Other", "Tenant", 7, "expired")
        conn.commit()
    finally:
        conn.close()

    driver = GraphDatabase.driver(
        main.NEO4J_URI, auth=(main.NEO4J_USER, main.NEO4J_PASSWORD))
    config = policy_pack.load_pack_config(PACK)
    policies = build_knowledge_graph.load_all_policies(PACK)
    build_knowledge_graph.ingest_departments(driver, config.departments)
    build_knowledge_graph.ingest_policies(
        driver, policies, config, school_id=SCHOOL)
    build_knowledge_graph.ingest_policies(
        driver, policies, config, school_id=OTHER_SCHOOL)
    risks = build_knowledge_graph.fetch_flagged_students(school_id=SCHOOL)
    build_knowledge_graph.ingest_students(driver, risks, school_id=SCHOOL)
    other_risks = build_knowledge_graph.fetch_flagged_students(
        school_id=OTHER_SCHOOL)
    build_knowledge_graph.ingest_students(
        driver, other_risks, school_id=OTHER_SCHOOL)

    try:
        yield {"ids": ids, "driver": driver}
    finally:
        with _conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM approval_actions WHERE school_id IN (%s,%s)",
                    (SCHOOL, OTHER_SCHOOL))
                cur.execute(
                    "DELETE FROM students WHERE school_id IN (%s,%s)",
                    (SCHOOL, OTHER_SCHOOL))
            conn.commit()
        with driver.session() as session:
            session.run(
                "MATCH (n) WHERE n.school_id IN [$a,$b] DETACH DELETE n",
                a=SCHOOL, b=OTHER_SCHOOL)
        driver.close()
        policy_pack.clear_school_pack_registry()


@pytest.fixture(autouse=True)
def _reset_backend(monkeypatch):
    monkeypatch.delenv("MSOE_GRAPH_BACKEND", raising=False)
    main.reset_graph_backend()
    yield
    main.reset_graph_backend()


def _policy_rows(school_id: str = SCHOOL) -> list[dict]:
    return main.pg_risk_students(school_id=school_id, limit=500)


def _drop_node_ids(rows: list[dict]) -> list[dict]:
    stripped = []
    for row in rows:
        clean = {k: v for k, v in row.items() if not k.endswith("node_id")}
        stripped.append(clean)
    return stripped


def test_policy_for_risk_matches_neo4j(seeded):
    live = main.neo4j_policy_for_risk("CHRONIC_ATTENDANCE", school_id=SCHOOL)
    fallback = graph_fallback.policy_for_risk(
        "CHRONIC_ATTENDANCE", SCHOOL, _policy_rows())
    assert live, "Neo4j fixture must contain the four-hop policy rows"
    assert fallback, "fallback must resolve the same clause"
    assert fallback == live


def test_policy_for_risk_is_honest_when_no_student_has_the_risk(seeded):
    live = main.neo4j_policy_for_risk("SEN_IEP_OVERDUE", school_id=SCHOOL)
    fallback = graph_fallback.policy_for_risk(
        "SEN_IEP_OVERDUE", SCHOOL, _policy_rows())
    assert live == []
    assert fallback == [], "a clause without a RiskFlag is fabricated evidence"


def test_query_paths_for_exec_matches_neo4j(seeded):
    live = main.neo4j_query_paths_for_exec(
        [], "CHRONIC_ATTENDANCE", school_id=SCHOOL)
    fallback = graph_fallback.query_paths_for_exec(
        _policy_rows(), [], "CHRONIC_ATTENDANCE", SCHOOL)
    assert len(live) == len(fallback) == 1
    assert _drop_node_ids(fallback) == _drop_node_ids(live)
    for key in ("standard_node_id", "policy_node_id"):
        assert fallback[0][key].startswith("sql:")
        assert live[0][key]
    assert fallback[0]["verified_path"][0].startswith("Student:")
    assert fallback[0]["verified_path"][-1].startswith("Policy:")


def test_query_paths_grade_filter_and_tenant_isolation(seeded):
    in_grade = graph_fallback.query_paths_for_exec(
        _policy_rows(), [7], "CHRONIC_ATTENDANCE", SCHOOL)
    assert [row["student_id"] for row in in_grade] == [seeded["ids"]["chronic"]]
    assert graph_fallback.query_paths_for_exec(
        _policy_rows(), [8], "CHRONIC_ATTENDANCE", SCHOOL) == []
    all_rows = graph_fallback.query_paths_for_exec(
        _policy_rows(), [], "VACCINATION_EXPIRED", SCHOOL)
    assert [row["student_id"] for row in all_rows] == [seeded["ids"]["vax"]]
    assert seeded["ids"]["other"] not in {row["student_id"] for row in all_rows}


def test_student_risk_paths_matches_neo4j(seeded):
    live = main.neo4j_student_risk_paths(school_id=SCHOOL)
    fallback = graph_fallback.student_risk_paths(_policy_rows(), SCHOOL)
    assert live and len(live) == len(fallback)
    assert _drop_node_ids(fallback) == _drop_node_ids(live)
    for row in fallback:
        assert row["path_labels"][0].startswith("Student:")
        assert row["path_labels"][1].startswith("RiskFlag:")
        assert row["path_labels"][2].startswith("Standard:")
        assert row["path_labels"][3].startswith("Policy:")
        assert row["risk_node_id"].startswith("sql:")


def test_health_and_api_use_fallback_when_neo4j_is_down(seeded, monkeypatch):
    def unavailable():
        raise RuntimeError("neo4j is down for this test")

    monkeypatch.setattr(main, "neo4j_session", unavailable)
    main.reset_graph_backend()
    rows = main.neo4j_query_paths_for_exec(
        [], "CHRONIC_ATTENDANCE", school_id=SCHOOL)
    assert [row["student_id"] for row in rows] == [seeded["ids"]["chronic"]]
    status = main.graph_backend_status()
    assert status["backend"] == "python"
    assert status["neo4j"] == "unavailable"

    # Call the handler directly: a TestClient lifespan would close the shared
    # Neo4j driver for the rest of the pytest process.
    main._HEALTH_CACHE["body"] = None
    body = main.health()
    main._HEALTH_CACHE["body"] = None
    assert body["graph"]["backend"] == "python"
    assert body["graph"]["neo4j"] == "unavailable"
    assert body["status"] == "healthy"


def test_forced_python_backend_never_touches_neo4j(seeded, monkeypatch):
    def explode():
        raise AssertionError("forced python backend called Neo4j")

    monkeypatch.setenv("MSOE_GRAPH_BACKEND", "python")
    monkeypatch.setattr(main, "neo4j_session", explode)
    main.reset_graph_backend()
    rows = main.neo4j_query_paths_for_exec(
        [], "CHRONIC_ATTENDANCE", school_id=SCHOOL)
    assert rows and rows[0]["student_id"] == seeded["ids"]["chronic"]
    assert main.graph_backend_status()["backend"] == "python"


def test_forced_neo4j_backend_fails_loudly(seeded, monkeypatch):
    def unavailable():
        raise RuntimeError("neo4j requested but down")

    monkeypatch.setenv("MSOE_GRAPH_BACKEND", "neo4j")
    monkeypatch.setattr(main, "neo4j_session", unavailable)
    main.reset_graph_backend()
    with pytest.raises(Exception):
        main.neo4j_query_paths_for_exec(
            [], "CHRONIC_ATTENDANCE", school_id=SCHOOL)


def test_agent_graph_tool_uses_fallback_when_neo4j_is_down(seeded, monkeypatch):
    def unavailable():
        raise RuntimeError("neo4j is down for this test")

    monkeypatch.setattr(main, "neo4j_session", unavailable)
    main.reset_graph_backend()
    ctx = ToolContext(
        school_id=SCHOOL, actor="test", role="service",
        permissions=frozenset(main.ALL_PERMISSIONS), run_id="fallback-test",
        deadline_at=0.0,
        services=AgentServices(
            pg_cursor=main.get_pg_cursor, neo4j_session=main.neo4j_session,
            approval_store=main.approval_store, outbox=main.action_outbox_store,
            llm=main.llm, graph=main.GRAPH_BACKEND,
        ),
    )
    result = TOOLS["graph.evidence_path"].handler(
        ctx, {"risk_type": "CHRONIC_ATTENDANCE", "grades": [7]})
    assert result.ok, result.refusal_reason
    student_evidence = [e for e in result.evidence if e["kind"] == "student_risk"]
    assert student_evidence
    assert student_evidence[0]["path"][0] == f"Student:{seeded['ids']['chronic']}"
    assert student_evidence[0]["standard_node_id"].startswith("sql:")
    assert student_evidence[0]["verified_path"].endswith(
        f"Policy:{student_evidence[0]['policy_title']}")
