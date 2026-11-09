"""M3 tool tests — pure reads stay pure; propose tools only stage."""

from __future__ import annotations

import os
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest

import main
import policy_pack
import roi_model
import rubric_engine
from agent.schema import AgentServices
from agent.tools import TOOLS, ToolContext

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
SCHOOL = f"agent-tools-{uuid.uuid4().hex[:8]}"


def _conn():
    return psycopg2.connect(**PG, connect_timeout=5)


@pytest.fixture(scope="module")
def seeded():
    conn = _conn()
    student_a = student_b = staff_internal = staff_agency = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name, gender,
                     grade_level, curriculum_track, school_name, emirate,
                     nationality, parent_full_name, parent_email, parent_phone,
                     vaccination_status, enrollment_date, is_active)
                VALUES (%s,'S-A','Amina','Test','F',7,'British','Test School','Dubai',
                        'UAE','Parent A','parent-a@example.test','+971500000001',
                        'up_to_date','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (SCHOOL,),
            )
            student_a = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO students
                    (school_id, source_student_id, first_name, last_name, gender,
                     grade_level, curriculum_track, school_name, emirate,
                     nationality, parent_full_name, parent_email, parent_phone,
                     vaccination_status, enrollment_date, is_active)
                VALUES (%s,'S-B','Bilal','Test','M',7,'British','Test School','Dubai',
                        'UAE','Parent B','parent-b@example.test','+971500000002',
                        'expired','2026-08-25',TRUE)
                RETURNING student_id
                """,
                (SCHOOL,),
            )
            student_b = cur.fetchone()[0]
            for day in ("2026-09-04", "2026-09-11"):
                cur.execute(
                    "INSERT INTO attendance_logs "
                    "(school_id, student_id, attendance_date, status, minutes_present) "
                    "VALUES (%s,%s,%s,'absent',0)",
                    (SCHOOL, student_a, day),
                )
            cur.execute(
                "INSERT INTO attendance_logs "
                "(school_id, student_id, attendance_date, status, minutes_present) "
                "VALUES (%s,%s,'2026-09-07','absent',0)",
                (SCHOOL, student_b),
            )
            cur.execute(
                """
                INSERT INTO fee_ledgers
                    (school_id, student_id, invoice_number, term_label,
                     amount_due, amount_paid, due_date, status, days_overdue)
                VALUES (%s,%s,'INV-A','Term 1',1000,0,'2026-07-01','overdue',75)
                """,
                (SCHOOL, student_b),
            )
            cur.execute(
                """
                INSERT INTO staff
                    (school_id, source_staff_id, full_name, email, role, subjects,
                     is_available, max_periods, assigned, is_agency, day_rate)
                VALUES (%s,'T-1','Internal Teacher','t1@example.test','teacher',
                        ARRAY['mathematics'],TRUE,6,1,FALSE,NULL)
                RETURNING staff_id
                """,
                (SCHOOL,),
            )
            staff_internal = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO staff
                    (school_id, source_staff_id, full_name, email, role, subjects,
                     is_available, max_periods, assigned, is_agency, day_rate)
                VALUES (%s,'T-2','Agency Teacher','t2@example.test','teacher',
                        ARRAY['mathematics'],TRUE,6,0,TRUE,900)
                RETURNING staff_id
                """,
                (SCHOOL,),
            )
            staff_agency = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO sen_profiles
                    (school_id, student_id, sen_category, tier, iep_review_date,
                     accommodations, attendance_exempt, pass_sync_status)
                VALUES (%s,%s,'Specific Learning Difficulty',1,'2026-10-01',
                        '[]'::jsonb,FALSE,'PENDING_PASS_SYNC')
                """,
                (SCHOOL, student_a),
            )
        conn.commit()
    finally:
        conn.close()

    policy_pack.register_school_pack(SCHOOL, "policy_vault")
    try:
        rubric_engine.store_rubric(
            SCHOOL, "R-TEST", "British", "Mathematics", 7,
            {"criteria": [{"criterion_id": "C1", "description": "Accuracy",
                           "max_marks": 10, "keywords": ["algebra"]}],
             "max_marks": 10},
        )
    except Exception:
        pass

    # Minimal graph fixture for the four-hop path.
    driver = main.neo4j_driver
    if driver is None:
        from neo4j import GraphDatabase
        driver = GraphDatabase.driver(main.NEO4J_URI,
                                      auth=(main.NEO4J_USER, main.NEO4J_PASSWORD))
    with driver.session() as session:
        session.run(
            """
            CREATE (s:Student {school_id: $sid, student_id: $student_id, grade_level: 7})
            CREATE (r:RiskFlag {school_id: $sid, type: 'CHRONIC_ATTENDANCE'})
            CREATE (st:Standard {school_id: $sid, code: 'TEST§4', clause_number: '4',
                                 heading: 'Staged Warning Escalation'})
            CREATE (p:Policy {school_id: $sid, title: 'Test Attendance Policy',
                              reference: 'TEST-ATT', status: 'active',
                              source_file: 'uae_attendance_policy_2025_2026.md'})
            CREATE (s)-[:HAS_RISK]->(r)
            CREATE (r)-[:ADDRESSED_BY]->(st)
            CREATE (st)-[:PART_OF]->(p)
            """,
            sid=SCHOOL, student_id=student_a,
        )

    yield {
        "student_a": student_a, "student_b": student_b,
        "staff_internal": staff_internal, "staff_agency": staff_agency,
    }

    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (SCHOOL,))
            cur.execute("DELETE FROM roi_events WHERE school_id=%s", (SCHOOL,))
            cur.execute("DELETE FROM assessment_rubrics WHERE school_id=%s", (SCHOOL,))
            cur.execute("DELETE FROM staff WHERE school_id=%s", (SCHOOL,))
            cur.execute("DELETE FROM students WHERE school_id=%s", (SCHOOL,))
            cur.execute("DELETE FROM agent_runs WHERE school_id=%s", (SCHOOL,))
        conn.commit()
    with driver.session() as session:
        session.run("MATCH (n) WHERE n.school_id=$sid DETACH DELETE n", sid=SCHOOL)
    policy_pack.clear_school_pack_registry()


def _ctx(seeded) -> ToolContext:
    return ToolContext(
        school_id=SCHOOL, actor="test", role="service",
        permissions=frozenset(main.ALL_PERMISSIONS), run_id="test-run",
        deadline_at=0.0,
        services=AgentServices(
            pg_cursor=main.get_pg_cursor, neo4j_session=main.neo4j_session,
            approval_store=main.approval_store, outbox=main.action_outbox_store,
            llm=main.llm,
        ),
    )


def _approval_count() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM approval_actions WHERE school_id=%s",
                        (SCHOOL,))
            return cur.fetchone()[0]


def _outbox_count() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM action_outbox")
            return cur.fetchone()[0]


def _roi_count() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM roi_events WHERE school_id=%s", (SCHOOL,))
            return cur.fetchone()[0]


def test_roster_query_returns_counts_only(seeded):
    result = TOOLS["roster.query"].handler(_ctx(seeded), {"grades": [7]})
    assert result.ok
    assert result.observation["total"] == 2
    assert result.evidence[0]["kind"] == "roster_count"
    rendered = str(result.observation)
    assert "Amina" not in rendered and "parent-a" not in rendered


def test_risk_scan_is_pure_read(seeded):
    before = (_approval_count(), _outbox_count(), _roi_count())
    result = TOOLS["risk.scan"].handler(_ctx(seeded), {})
    assert result.ok
    assert result.observation["scanned"] >= 2
    kinds = {e["kind"] for e in result.evidence}
    assert kinds == {"student_risk", "policy_clause"}
    assert (_approval_count(), _outbox_count(), _roi_count()) == before


def test_policy_lookup_uses_the_seeded_attendance_clause(seeded):
    result = TOOLS["policy.lookup"].handler(
        _ctx(seeded), {"risk_type": "ATTENDANCE_STAGE_ESCALATION"}
    )
    assert result.ok
    assert result.evidence[0]["clause_number"] == "4"
    assert "Staged Warning" in result.observation["clause"]["heading"]


def test_attendance_classify_counts_friday_twice(seeded):
    result = TOOLS["attendance.classify"].handler(_ctx(seeded), {"grade_level": 7})
    assert result.ok
    assert result.observation["top_student_id"] == seeded["student_a"]
    assert result.observation["top_effective_days"] == 4.0
    assert len(result.observation["top_double_counted"]) == 2
    assert result.observation["top_stage"] == "DAY_3_FIRST_WARNING"


def test_attendance_classify_exposes_the_top_absence_date(seeded):
    """M7.0: the portal plan reads a real absence date from the observation."""
    result = TOOLS["attendance.classify"].handler(_ctx(seeded), {"grade_level": 7})
    assert result.ok
    # Student A was absent 2026-09-04 and 2026-09-11: the latest is exposed.
    assert result.observation["top_absence_date"] == "2026-09-11"
    top = next(
        item for item in result.evidence
        if item["student_id"] == seeded["student_a"]
    )
    assert top["last_absence_date"] == "2026-09-11"


def test_graph_evidence_path_is_four_hops(seeded):
    result = TOOLS["graph.evidence_path"].handler(
        _ctx(seeded), {"risk_type": "CHRONIC_ATTENDANCE", "grades": [7]}
    )
    assert result.ok
    path = result.evidence[0]["path"]
    assert path[0].startswith("Student:")
    assert path[1].startswith("RiskFlag:")
    assert path[2].startswith("Standard:")
    assert path[3].startswith("Policy:")
    assert "Amina" not in str(result.evidence)


def test_substitute_rank_does_not_stage(seeded):
    before = _approval_count()
    result = TOOLS["substitute.rank"].handler(
        _ctx(seeded), {"subject_needed": "mathematics", "periods": 1}
    )
    assert result.ok
    assert result.observation["top_cover_class"] == "internal"
    assert result.observation["top_staff_id"] == seeded["staff_internal"]
    assert _approval_count() == before


def test_roi_estimate_does_not_record_an_event(seeded):
    before = _roi_count()
    result = TOOLS["roi.estimate"].handler(
        _ctx(seeded), {"unit": "substitute_cover_coordinated", "quantity": 2}
    )
    assert result.ok
    assert result.observation["minutes"] == 24.0
    assert _roi_count() == before


def test_notification_draft_stages_only(seeded):
    before = (_approval_count(), _outbox_count())
    result = TOOLS["notification.draft"].handler(
        _ctx(seeded), {"student_id": seeded["student_a"],
                       "risk_type": "CHRONIC_ATTENDANCE"}
    )
    assert result.ok
    assert result.approval_id and result.approval_id.startswith("ACT-")
    assert result.outbox_id is None
    assert (_approval_count(), _outbox_count()) == (before[0] + 1, before[1])
    record = main.approval_store.get(result.approval_id)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert record["school_id"] == SCHOOL


def test_portal_sink_stages_only_and_never_saves(seeded, tmp_path, monkeypatch):
    monkeypatch.setenv("MSOE_EVIDENCE_DIR", str(tmp_path))
    before = (_approval_count(), _outbox_count())
    result = TOOLS["portal.sink"].handler(
        _ctx(seeded),
        {"portal_target": "adek_esis", "student_id": seeded["student_a"],
         "fields": {"attendance_date": "2026-09-04", "status": "absent",
                    "minutes_present": 0}},
    )
    assert result.ok
    assert result.outbox_id is None
    assert result.observation["save_clicked"] is False
    assert result.observation["fields_resolved"] >= 1
    assert (_approval_count(), _outbox_count()) == (before[0] + 1, before[1])
    assert not list(tmp_path.glob("*.json"))
    record = main.approval_store.get(result.approval_id)
    assert record["payload"]["attendance_date"] == "2026-09-04"
    assert record["payload"]["portal_target"] == "adek_esis"
    assert record["payload"]["_save_clicked"] is False
    assert "fields" not in record["payload"]


def test_rubric_evaluate_does_not_persist_a_grade(seeded):
    class _NoLLM:
        has_api_key = False

    ctx = _ctx(seeded)
    ctx.services = AgentServices(
        pg_cursor=ctx.services.pg_cursor, neo4j_session=ctx.services.neo4j_session,
        approval_store=ctx.services.approval_store, outbox=ctx.services.outbox,
        llm=_NoLLM(),
    )
    result = TOOLS["rubric.evaluate"].handler(
        ctx, {"rubric_code": "R-TEST",
              "student_response": "I solved the algebra equation accurately."}
    )
    assert result.ok
    assert result.evidence[0]["kind"] == "rubric_evaluation"
    assert result.llm_calls == 0


def test_notification_proposal_records_curfew_and_pii_classes(seeded):
    result = TOOLS["notification.draft"].handler(
        _ctx(seeded),
        {"student_id": seeded["student_b"], "risk_type": "VACCINATION_EXPIRED"},
    )
    assert result.ok, result.refusal_reason
    gate = result.observation["guardrails"]
    assert gate["target"] == "Parent (email)"
    assert set(gate["curfew"]) >= {
        "active", "allowed_now", "held_until", "window", "reason"}
    assert gate["curfew"]["window"] == "20:00-07:00 GST"
    assert gate["pii_scrubbed"] == ["Email"]
    assert gate["dom_readback"] is None
    assert gate["save_clicked"] is None


def test_portal_proposal_records_dom_readback_and_never_saves(seeded):
    result = TOOLS["portal.sink"].handler(
        _ctx(seeded),
        {"portal_target": "adek_esis", "student_id": seeded["student_a"],
         "fields": {"attendance_date": "2026-09-04", "status": "absent",
                    "minutes_present": 0}},
    )
    assert result.ok, result.refusal_reason
    gate = result.observation["guardrails"]
    assert gate["target"] == "ADEK eSIS"
    assert gate["dom_readback"] == (
        f"{result.observation['fields_resolved']}/"
        f"{result.observation['fields_total']} fields")
    assert gate["save_clicked"] is False
    assert result.observation["save_clicked"] is False
    assert result.outbox_id is None


def test_portal_sink_resolves_every_reviewed_fixture_without_saving(seeded):
    """M4.4: `_DOMCollector` parses all four fixtures; save stays disabled."""
    from integrations.dom_sinker.mapper import PORTAL_SELECTOR_MAPS

    values = {
        "student_id": "S-A",
        "source_student_id": "S-A",
        "grade_level": 7,
        "attendance_date": "2026-09-04",
        "status": "absent",
        "minutes_present": 0,
        "sen_category": "SEN",
        "support_tier": "Tier 2",
        "iep_status": "active",
        "accommodations": "extra time",
        "assistant_hours": 2,
        "individual_assistant_hours": 2,
        "tier": "Tier 2",
        "course_code": "MATH",
        "mark": 80,
        "raw_score": 80,
        "max_mark": 100,
        "max_score": 100,
        "notes": "synthetic fixture check",
        "pastoral_note": "synthetic fixture check",
    }
    for target, profile in PORTAL_SELECTOR_MAPS.items():
        fields = {key: values[key] for key in profile}
        result = TOOLS["portal.sink"].handler(
            _ctx(seeded),
            {"portal_target": target, "student_id": seeded["student_a"],
             "fields": fields},
        )
        assert result.ok, (target, result.refusal_reason)
        assert result.observation["fields_resolved"] >= 1, target
        assert result.observation["save_clicked"] is False, target
        assert result.outbox_id is None, target
        assert result.observation["guardrails"]["save_clicked"] is False


def test_notification_gate_reports_an_active_curfew(seeded, monkeypatch):
    """The same real gate labels a held notification 'Held until 07:00'."""
    import agent.tools as agent_tools

    def active_curfew(now_utc=None, **kwargs):
        return {
            "allowed_now": False,
            "curfew_active": True,
            "release_at_gst": "2026-11-10T07:00:00+04:00",
            "reason": "UAE_SCHOOL_CURFEW_2000_0700_GST",
        }

    monkeypatch.setattr(agent_tools.curfew_guard, "evaluate_curfew_window",
                        active_curfew)
    result = TOOLS["notification.draft"].handler(
        _ctx(seeded),
        {"student_id": seeded["student_b"], "risk_type": "VACCINATION_EXPIRED"},
    )
    assert result.ok, result.refusal_reason
    gate = result.observation["guardrails"]
    assert gate["curfew"]["active"] is True
    assert gate["curfew"]["held_until"] == "07:00"
    assert gate["curfew"]["window"] == "20:00-07:00 GST"
