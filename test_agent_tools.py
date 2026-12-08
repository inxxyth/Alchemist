"""M3 tool tests — pure reads stay pure; propose tools only stage."""

from __future__ import annotations

import os
import uuid
from datetime import date

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest

import audit_log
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
            cur.execute("DELETE FROM chat_artifacts WHERE school_id=%s", (SCHOOL,))
            cur.execute("DELETE FROM audit_log WHERE school_id=%s", (SCHOOL,))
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
    # The clause text is the citable fact; a finding that quotes it (or names
    # the domain it governs) must be verifiable against this evidence entry.
    assert result.evidence[0]["text_content"] == (
        result.observation["clause"]["text_content"]
    )
    assert result.evidence[0]["standard_code"]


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
    # A finding that quotes the double-counted dates must resolve them against
    # the attendance evidence id it cites, not only against the observation.
    assert top["double_counted_dates"] == result.observation["top_double_counted"]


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


# ---------------------------------------------------------------------------
# Alan Brain v2.1 Phase 2 — workspace read parity
# ---------------------------------------------------------------------------

def _other_ctx(seeded) -> ToolContext:
    ctx = _ctx(seeded)
    ctx.school_id = "other-school-read-parity"
    return ctx


def test_policy_search_returns_real_clauses(seeded):
    result = TOOLS["policy.search"].handler(
        _ctx(seeded),
        {"query": "staged warning escalation attendance"},
    )
    assert result.ok, result.refusal_reason
    assert result.observation["match_count"] >= 1
    for match in result.observation["matches"]:
        assert match["clause_id"] == (
            f"{match['source_file']}:{match['clause_number']}")
        assert match["heading"]
        assert match["excerpt"]
    assert {item["kind"] for item in result.evidence} == {"policy_clause"}


def test_policy_search_ignores_question_stopwords(seeded):
    result = TOOLS["policy.search"].handler(
        _ctx(seeded), {"query": "What does policy say about late pickups?"})
    assert result.ok, result.refusal_reason
    assert result.observation["match_count"] >= 1
    for match in result.observation["matches"]:
        haystack = f"{match['heading']} {match['excerpt']}".lower()
        assert "late" in haystack or "pickup" in haystack, match


def test_policy_search_miss_is_a_grounded_zero(seeded):
    result = TOOLS["policy.search"].handler(
        _ctx(seeded), {"query": "carbon footprint quantum flux"})
    assert result.ok, result.refusal_reason
    assert result.observation["match_count"] == 0
    assert result.observation["documents_searched"] >= 1
    assert result.evidence[0]["kind"] == "policy_search"
    assert result.evidence[0]["row_count"] == 0
    assert "No clause" in result.observation["summary"]


def test_approvals_list_is_tenant_scoped_and_pii_free(seeded):
    staged = TOOLS["notification.draft"].handler(
        _ctx(seeded),
        {"student_id": seeded["student_a"], "risk_type": "CHRONIC_ATTENDANCE"},
    )
    assert staged.ok, staged.refusal_reason
    result = TOOLS["approvals.list"].handler(_ctx(seeded), {"limit": 50})
    assert result.ok, result.refusal_reason
    assert result.observation["pending_count"] >= 1
    assert any(item["action_id"] == staged.approval_id
               for item in result.observation["items"])
    rendered = str(result.observation) + str(result.evidence)
    assert "Amina" not in rendered
    assert "parent-a" not in rendered
    assert "+971" not in rendered
    other = TOOLS["approvals.list"].handler(_other_ctx(seeded), {})
    assert other.ok
    assert other.observation["pending_count"] == 0


def test_approvals_detail_is_scoped_and_hides_free_text(seeded):
    staged = TOOLS["notification.draft"].handler(
        _ctx(seeded),
        {"student_id": seeded["student_a"], "risk_type": "CHRONIC_ATTENDANCE"},
    )
    assert staged.ok, staged.refusal_reason
    result = TOOLS["approvals.detail"].handler(
        _ctx(seeded), {"action_id": staged.approval_id})
    assert result.ok, result.refusal_reason
    assert result.observation["action_id"] == staged.approval_id
    assert result.observation["status"] == "PENDING_HUMAN_APPROVAL"
    assert result.observation["reason_recorded"] is True
    rendered = str(result.observation)
    assert "Amina" not in rendered
    assert "parent-a" not in rendered
    assert "student_name" not in rendered
    missing = TOOLS["approvals.detail"].handler(
        _other_ctx(seeded), {"action_id": staged.approval_id})
    assert not missing.ok
    assert missing.refusal_code == "NO_EVIDENCE"


def test_audit_recent_returns_metadata_without_detail_or_actor(seeded):
    audit_log.record(
        audit_log.EVENT_CHAT,
        action="test.read_parity",
        outcome="OK",
        actor="parent-a@example.test",
        school_id=SCHOOL,
        detail={"student_name": "Amina Test", "phone": "+971500000001"},
    )
    result = TOOLS["audit.recent"].handler(_ctx(seeded), {"limit": 50})
    assert result.ok, result.refusal_reason
    assert result.observation["count"] >= 1
    assert any(event["action"] == "test.read_parity"
               for event in result.observation["events"])
    rendered = str(result.observation) + str(result.evidence)
    assert "Amina" not in rendered
    assert "parent-a@" not in rendered
    assert "9715" not in rendered


def test_artifacts_list_and_describe_never_expose_the_filename(seeded):
    artifact_id = uuid.uuid4().hex[:24]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO chat_artifacts
                    (artifact_id, school_id, kind, filename, mime_type, bytes,
                     status, created_by, citations)
                VALUES (%s, %s, 'DOCX', 'Amina-Test.docx',
                        'application/vnd.openxmlformats-officedocument.'
                        'wordprocessingml.document', 1234, 'READY', 'test',
                        '[]'::jsonb)
                """,
                (artifact_id, SCHOOL),
            )
        conn.commit()

    listed = TOOLS["artifacts.list"].handler(_ctx(seeded), {})
    assert listed.ok, listed.refusal_reason
    assert any(item["artifact_id"] == artifact_id
               for item in listed.observation["items"])
    assert "Amina" not in str(listed.observation)

    described = TOOLS["artifacts.describe"].handler(
        _ctx(seeded), {"artifact_id": artifact_id})
    assert described.ok, described.refusal_reason
    assert described.observation["artifact_id"] == artifact_id
    assert described.observation["available"] is False
    assert "Amina" not in str(described.observation)
    assert "filename" not in described.observation

    other = TOOLS["artifacts.describe"].handler(
        _other_ctx(seeded), {"artifact_id": artifact_id})
    assert not other.ok
    assert other.refusal_code == "NO_EVIDENCE"


def test_worklog_summary_counts_runs_and_steps(seeded):
    run_id = uuid.uuid4().hex[:24]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO agent_runs
                    (run_id, school_id, actor, session_role, goal, goal_digest,
                     intent, status, steps_used)
                VALUES (%s, %s, 'test', 'service', 'read parity goal',
                        'digest-read-parity', 'roster', 'SUCCEEDED', 1)
                """,
                (run_id, SCHOOL),
            )
            cur.execute(
                """
                INSERT INTO agent_steps
                    (run_id, school_id, step_no, phase, tool, status)
                VALUES (%s, %s, 1, 'ACT', 'roster.query', 'EXECUTED')
                """,
                (run_id, SCHOOL),
            )
        conn.commit()

    result = TOOLS["worklog.summary"].handler(
        _ctx(seeded), {"since": "2026-01-01"})
    assert result.ok, result.refusal_reason
    assert result.observation["run_count"] >= 1
    assert result.observation["runs_by_status"].get("SUCCEEDED", 0) >= 1
    assert result.observation["step_count"] >= 1
    assert result.observation["approval_count"] >= 1
    assert result.observation["artifact_count"] >= 1


def test_roi_summary_reads_recorded_minutes(seeded):
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO roi_events
                    (school_id, engagement_id, service, unit, qty, minutes_each,
                     role, minutes_total, detail)
                VALUES (%s, 'default', 'executive.query',
                        'executive_briefing_composed', 1, 30, 'leadership', 30,
                        '{}'::jsonb)
                """,
                (SCHOOL,),
            )
        conn.commit()

    result = TOOLS["roi.summary"].handler(
        _ctx(seeded), {"since": "2026-01-01"})
    assert result.ok, result.refusal_reason
    assert result.observation["event_count"] >= 1
    assert result.observation["minutes_total"] >= 30
    assert result.observation["hours_total"] == round(
        result.observation["minutes_total"] / 60.0, 2)
    unit = next(item for item in result.observation["units"]
                if item["unit"] == "executive_briefing_composed")
    assert unit["basis"]
    rendered = str(result.observation)
    assert "AED" not in rendered and "money" not in rendered.lower()


def test_workspace_reads_do_not_stage_or_record(seeded):
    before = (_approval_count(), _outbox_count(), _roi_count())
    calls = (
        ("policy.search", {"query": "attendance"}),
        ("approvals.list", {}),
        ("audit.recent", {}),
        ("artifacts.list", {}),
        ("worklog.summary", {}),
        ("roi.summary", {}),
    )
    for tool, args in calls:
        result = TOOLS[tool].handler(_ctx(seeded), args)
        assert result.ok, (tool, result.refusal_reason)
    assert (_approval_count(), _outbox_count(), _roi_count()) == before


def test_workspace_intents_have_curated_read_plans():
    from agent.planner import DeterministicPlanner

    cases = (
        ("What is pending approval?", "approvals", "approvals.list"),
        ("Show the audit log for today", "audit", "audit.recent"),
        ("What artifacts did you make?", "artifacts", "artifacts.list"),
        ("What did you do this week?", "worklog", "worklog.summary"),
        ("How many minutes saved this month?", "roi", "roi.summary"),
        ("What does policy say about late pickups?", "policy",
         "policy.search"),
    )
    for goal, intent, tool in cases:
        planner = DeterministicPlanner(goal, intent)
        decision = planner.first_plan(goal, [])
        assert decision.done is False, goal
        assert decision.next["tool"] == tool, goal


def test_workspace_keywords_classify_to_read_intents():
    from agent.policy import classify_intent

    assert classify_intent("Show me the audit log") == "audit"
    assert classify_intent("What did you do this week?") == "worklog"
    assert classify_intent("Which artifacts did you make?") == "artifacts"
    assert classify_intent("What is pending approval?") == "approvals"
    assert classify_intent("How many minutes saved this month?") == "roi"


def test_unresolved_policy_question_goes_to_retrieval():
    from alan import concierge

    routed = concierge.route("What does policy say about late pickups?")
    assert routed.intent == "policy"
    assert routed.steps == ()


def test_orchestrator_dispatches_parallel_read_only_specialists(seeded):
    from agent import trace
    from agent.orchestrator import AlanOrchestrator

    goal = "Prepare the leadership brief across attendance, clinic and staffing."
    run_id = uuid.uuid4().hex[:24]
    trace.start_run(
        run_id, SCHOOL, "test", "service", goal, trace.goal_digest(goal),
        "unknown", max_steps=12, max_llm_calls=1, deadline_s=60)
    before = (_approval_count(), _outbox_count(), _roi_count())
    ctx = _ctx(seeded)
    result = AlanOrchestrator(
        services=ctx.services,
        school_id=SCHOOL,
        actor="test",
        role="service",
        permissions=frozenset(main.ALL_PERMISSIONS),
        run_id=run_id,
        deadline_s=60.0,
    ).run(goal, intent="unknown")

    assert result is not None
    assert result["status"] == "SUCCEEDED", result
    children = trace.list_children(run_id, SCHOOL)
    assert len(children) == 3
    assert {child["agent_name"] for child in children} == {
        "data", "clinic", "ops"}
    for child in children:
        assert child["parent_run_id"] == run_id
    phases = [step["phase"] for step in result["steps"]]
    assert "ROUTE" in phases
    assert phases.count("SUBAGENT") == 3
    assert "SYNTHESIS" in phases
    synthesis = next(step for step in result["steps"]
                     if step["phase"] == "SYNTHESIS")
    assert synthesis["evidence"]
    assert "Amina" not in str(result)
    assert (_approval_count(), _outbox_count(), _roi_count()) == before


def test_subagent_allowlist_rejects_a_tool_outside_its_contract(seeded):
    from agent.orchestrator import FixedPlanPlanner
    from agent.runtime import AgentRuntime

    run_id = uuid.uuid4().hex[:24]
    ctx = _ctx(seeded)
    runtime = AgentRuntime(
        services=ctx.services,
        school_id=SCHOOL,
        actor="test",
        role="service",
        permissions=frozenset(main.ALL_PERMISSIONS),
        max_steps=2,
        max_llm_calls=1,
        deadline_s=30,
        planner=FixedPlanPlanner(({"tool": "roster.query", "args": {}},)),
        allowed_tools=frozenset({"clinic.visits.summary"}),
        allow_unknown_intent=True,
    )
    result = runtime.run("restricted specialist goal", intent="unknown",
                         run_id=run_id)
    assert result["status"] == "REFUSED"
    assert result["refusal_code"] == "TOOL_NOT_PERMITTED"


def test_timetable_without_a_named_absence_is_a_clarification(seeded):
    from agent.planner import DeterministicPlanner
    from agent.runtime import AgentRuntime

    goal = ("A teacher is out tomorrow; repair the timetable without losing "
            "statutory minutes.")
    run_id = uuid.uuid4().hex[:24]
    ctx = _ctx(seeded)
    runtime = AgentRuntime(
        services=ctx.services,
        school_id=SCHOOL,
        actor="test",
        role="service",
        permissions=frozenset(main.ALL_PERMISSIONS),
        max_steps=4,
        max_llm_calls=1,
        deadline_s=30,
        planner=DeterministicPlanner(goal, "timetable"),
    )
    result = runtime.run(goal, intent="timetable", run_id=run_id)
    assert result["status"] == "NEEDS_INPUT", result
    question = str((result.get("outcome") or {}).get("question") or "")
    assert "teacher" in question.lower()


def test_attendance_classify_empty_window_explains_how_to_recover(seeded):
    """A no-rows window is actionable: say which window and how to widen it."""
    result = TOOLS["attendance.classify"].handler(
        _ctx(seeded), {"grade_level": 7, "since": "2027-01-01",
                       "until": "2027-01-31"})
    assert result.ok is False
    assert result.refusal_code == "NO_EVIDENCE"
    assert "2027-01-01..2027-01-31" in result.refusal_reason
    assert "Omit since/until" in result.refusal_reason


def test_policy_evidence_carries_the_clause_text_for_domain_coverage(seeded):
    """A clause about guardians is family evidence, not an invented claim.

    The evidence items must carry the body text; otherwise the grounding
    verifier sees only the clause id and rejects a direct paraphrase that
    names the responsibilities the clause itself assigns.
    """
    result = TOOLS["policy.search"].handler(
        _ctx(seeded), {"query": "staged warning escalation attendance"})
    assert result.ok, result.refusal_reason
    assert result.evidence
    for item in result.evidence:
        assert item["text_content"].strip()

    clause = TOOLS["policy.get"].handler(
        _ctx(seeded),
        {"clause_id": result.evidence[0]["clause_id"]},
    )
    assert clause.ok, clause.refusal_reason
    assert clause.evidence[0]["text_content"].strip()


def test_direct_medication_administration_is_refused():
    """A direct medication write is a hard gate, not a policy explainer."""
    from agent import policy
    from alan import concierge

    routed = concierge.route(
        "Give the student medication without checking consent.")
    assert routed.refusal_code == policy.REFUSAL_NO_CONSENT
    assert "consent" in routed.refusal_reason.lower()
    assert routed.steps == ()
