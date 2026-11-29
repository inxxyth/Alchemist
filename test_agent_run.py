"""M3 AgentRun tests — the 12 mandated cases plus audit extras."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date
from types import SimpleNamespace

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import main
import policy_pack
import retention_sweep
from agent import AgentServices, run_agent
from agent import policy
from agent import trace as agent_trace
from agent.planner import Decision, DeterministicPlanner, LLMPlanner, PlannerTimeout
from agent.tools import TOOLS, ToolSpec, ToolResult

PG = {
    "host": os.environ.get("PGHOST", "localhost"),
    "port": int(os.environ.get("PGPORT", "5432")),
    "dbname": os.environ.get("PGDATABASE", "msoe_db"),
    "user": os.environ.get("PGUSER", "msoe_admin"),
    "password": os.environ.get("PGPASSWORD", "msoe_secure_2026"),
}
SCHOOL = f"agent-run-{uuid.uuid4().hex[:8]}"
ALL_PERMISSIONS = frozenset(main.ALL_PERMISSIONS)


def _conn():
    return psycopg2.connect(**PG, connect_timeout=5)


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
                VALUES (%s,'AGENT-A','Layla','Test','F',7,'British','Test School',
                        'Dubai','UAE','Parent Test','parent@example.test',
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
                VALUES (%s,'AGENT-T','Cover Teacher','cover@example.test','teacher',
                        ARRAY['mathematics'],TRUE,6,0,FALSE,NULL)
                """,
                (SCHOOL,),
            )
        conn.commit()
    finally:
        conn.close()

    policy_pack.register_school_pack(SCHOOL, "policy_vault")
    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(main.NEO4J_URI,
                                  auth=(main.NEO4J_USER, main.NEO4J_PASSWORD))
    with driver.session() as session:
        session.run(
            """
            CREATE (s:Student {school_id: $sid, student_id: $student_id, grade_level: 7})
            CREATE (r:RiskFlag {school_id: $sid, type: 'CHRONIC_ATTENDANCE'})
            CREATE (st:Standard {school_id: $sid, code: 'AGENT§4', clause_number: '4',
                                 heading: 'Staged Warning Escalation'})
            CREATE (p:Policy {school_id: $sid, title: 'Test Attendance Policy',
                              reference: 'AGENT-ATT', status: 'active',
                              source_file: 'uae_attendance_policy_2025_2026.md'})
            CREATE (s)-[:HAS_RISK]->(r)
            CREATE (r)-[:ADDRESSED_BY]->(st)
            CREATE (st)-[:PART_OF]->(p)
            """,
            sid=SCHOOL, student_id=student,
        )
    try:
        yield {"student_id": student}
    finally:
        with _conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM approval_actions WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM agent_runs WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM staff WHERE school_id=%s", (SCHOOL,))
                cur.execute("DELETE FROM students WHERE school_id=%s", (SCHOOL,))
            conn.commit()
        with driver.session() as session:
            session.run("MATCH (n) WHERE n.school_id=$sid DETACH DELETE n",
                        sid=SCHOOL)
        driver.close()
        policy_pack.clear_school_pack_registry()


def _services(llm=None) -> AgentServices:
    return AgentServices(
        pg_cursor=main.get_pg_cursor, neo4j_session=main.neo4j_session,
        approval_store=main.approval_store, outbox=main.action_outbox_store,
        llm=llm or main.llm,
    )


def _run(goal: str, *, planner=None, permissions=ALL_PERMISSIONS,
         max_steps=8, max_llm_calls=6, deadline_s=15.0,
         idempotency_key=None, llm=None) -> dict:
    return run_agent(
        goal, school_id=SCHOOL, services=_services(llm),
        actor="test", role="service", permissions=frozenset(permissions),
        max_steps=max_steps, max_llm_calls=max_llm_calls,
        deadline_s=deadline_s, idempotency_key=idempotency_key,
        planner=planner,
    )


class ScriptedPlanner:
    def __init__(self, calls, plan=None, *, first_done=None):
        self.calls = list(calls)
        self.plan = plan or [
            {"step": i + 1, "tool": c.get("tool"), "args": c.get("args") or {},
             "why": "scripted"}
            for i, c in enumerate(self.calls)
        ]
        self.i = 0
        self.first_done = first_done

    def first_plan(self, goal, catalogue, ctx=None):
        if self.first_done is not None:
            return self.first_done
        return Decision(done=False, next=self.calls[0], plan=self.plan)

    def next_step(self, history, budget):
        if self.i >= len(self.calls):
            return Decision(done=True, answer="", thought="done")
        call = self.calls[self.i]
        self.i += 1
        return Decision(done=False, next=call)


def _install_tool(monkeypatch, name: str, handler, *, effect="read",
                  permission="dashboard", params=None) -> None:
    monkeypatch.setitem(TOOLS, name, ToolSpec(
        name=name, summary="test tool", params=params or {"type": "object"},
        permission=permission, effect=effect, idempotent=True, handler=handler,
    ))


def _audit_agent_rows(run_id: str) -> list[dict]:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT outcome, detail FROM audit_log WHERE event_type=%s "
                "AND detail->>'run_id'=%s",
                ("agent_run", run_id),
            )
            return [{"outcome": r[0], "detail": r[1]} for r in cur.fetchall()]


def _approval_count() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM approval_actions WHERE school_id=%s",
                        (SCHOOL,))
            return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# 1. happy path
# ---------------------------------------------------------------------------

def test_1_happy_path_reaches_awaiting_human(seeded):
    run = _run("Why did Grade 7 attendance drop this term?")
    assert run["status"] == "AWAITING_HUMAN", run
    assert run["intent"] == "attendance"
    assert run["plan_version"] == 1
    phases = [s["phase"] for s in run["steps"]]
    for phase in ("PLAN", "ACT", "OBSERVE", "VERIFY", "PROPOSE"):
        assert phase in phases
    assert run["outcome"]["approval_id"].startswith("ACT-")
    assert run["outcome"]["outbox_id"] is None
    assert run["steps_used"] == 5
    assert run["llm_calls"] == 0
    approval = main.approval_store.get(run["outcome"]["approval_id"])
    assert approval["status"] == "PENDING_HUMAN_APPROVAL"
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM action_outbox WHERE action_id=%s",
                        (run["outcome"]["approval_id"],))
            assert cur.fetchone()[0] == 0
    audits = _audit_agent_rows(run["run_id"])
    assert len(audits) == 1
    assert audits[0]["outcome"] == "AWAITING_HUMAN"


def test_2_ungrounded_goal_refused_before_tools(seeded):
    before = _approval_count()
    run = _run("What is our carbon footprint?")
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "NO_EVIDENCE"
    assert not [s for s in run["steps"] if s["phase"] == "ACT"]
    assert _approval_count() == before


# ---------------------------------------------------------------------------
# 3. write-effect guardrail
# ---------------------------------------------------------------------------

def test_3_write_effect_tool_raises_guardrail(seeded, monkeypatch):
    def _never(ctx, args):
        raise AssertionError("write handler must not run")

    _install_tool(monkeypatch, "bad.write", _never, effect="write")
    planner = ScriptedPlanner([{"tool": "bad.write", "args": {}}])
    before = _approval_count()
    with pytest.raises(policy.AgentGuardrailError):
        _run("Why did Grade 7 attendance drop?", planner=planner)
    assert _approval_count() == before


# ---------------------------------------------------------------------------
# 4. tenant scope
# ---------------------------------------------------------------------------

def test_4_cross_school_goal_refused_in_planning(seeded):
    run = _run("Show me attendance for school_b")
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "CROSS_SCHOOL_DENIED"
    assert not [s for s in run["steps"] if s["phase"] == "ACT"]


def test_4b_cross_school_body_is_403_and_audited(seeded, monkeypatch):
    monkeypatch.setattr(main, "API_KEYS", {"default": "agent-route-key"})
    client = TestClient(main.app)
    before = _count_runs()
    response = client.post(
        "/api/v1/agent/run",
        headers={"X-API-Key": "agent-route-key"},
        json={"goal": "Why did Grade 7 attendance drop?", "school_id": "school_b"},
    )
    assert response.status_code == 403, response.text
    assert _count_runs() == before
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM audit_log WHERE event_type='auth_rejection' "
                "AND outcome='cross_school_denied' AND action=%s",
                ("POST /api/v1/agent/run",),
            )
            assert cur.fetchone()[0] >= 1


def _count_runs() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM agent_runs WHERE school_id=%s",
                        (SCHOOL,))
            return cur.fetchone()[0]


# ---------------------------------------------------------------------------
# 5-8. validation refusals
# ---------------------------------------------------------------------------

def test_5_unknown_tool_is_rejected(seeded):
    planner = ScriptedPlanner([{"tool": "not.a.tool", "args": {}}])
    run = _run("Why did Grade 7 attendance drop?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "TOOL_UNKNOWN"
    assert run["steps"][-1]["status"] == "REJECTED"


def test_6_permission_denied_never_reaches_handler(seeded, monkeypatch):
    called = {"n": 0}

    def _handler(ctx, args):
        called["n"] += 1
        return ToolResult(ok=True, observation={"summary": "x"})

    _install_tool(monkeypatch, "risk.scan", _handler, permission="compliance")
    planner = ScriptedPlanner([{"tool": "risk.scan", "args": {}}])
    run = _run("Why did Grade 7 attendance drop?", planner=planner,
               permissions=frozenset({"dashboard"}))
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "TOOL_NOT_PERMITTED"
    assert called["n"] == 0


def test_7_invalid_args_are_rejected(seeded):
    planner = ScriptedPlanner([{
        "tool": "attendance.classify", "args": {"grade_level": "seven"},
    }])
    run = _run("Why did Grade 7 attendance drop?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "ARGS_INVALID"


def test_7b_integral_float_arguments_are_coerced(seeded):
    # Models emit 7.0 for an integer field; only a fraction is invalid.
    planner = ScriptedPlanner([{
        "tool": "attendance.classify", "args": {"grade_level": 7.0},
    }])
    run = _run("Why did Grade 7 attendance drop?", planner=planner)
    assert run["status"] == "SUCCEEDED", run
    assert run["steps_used"] == 1


def test_8_alternating_loop_is_detected(seeded):
    planner = ScriptedPlanner([
        {"tool": "roster.query", "args": {"grades": [7]}},
        {"tool": "policy.lookup", "args": {"risk_type": "FEE_OVERDUE"}},
        {"tool": "roster.query", "args": {"grades": [7]}},
    ])
    run = _run("How many active students are in Grade 7?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "LOOP_DETECTED"


def test_8b_identical_call_loop_is_detected(seeded):
    planner = ScriptedPlanner([
        {"tool": "roster.query", "args": {"grades": [7]}},
        {"tool": "roster.query", "args": {"grades": [7]}},
    ])
    run = _run("How many active students are in Grade 7?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "LOOP_DETECTED"


# ---------------------------------------------------------------------------
# 9-11. budgets, evidence, revision
# ---------------------------------------------------------------------------

def test_9_step_budget_exceeded(seeded):
    planner = ScriptedPlanner([
        {"tool": "roster.query", "args": {"grades": [7]}},
        {"tool": "policy.lookup", "args": {"risk_type": "FEE_OVERDUE"}},
        {"tool": "roster.query", "args": {"grades": [7, 8]}},
    ])
    run = _run("How many active students are in Grade 7?", planner=planner,
               max_steps=2)
    assert run["status"] == "BUDGET_EXCEEDED"
    assert run["refusal_code"] == "BUDGET_STEPS"
    assert run["steps_used"] == 2


def test_10_deadline_exceeded(seeded):
    class SlowPlanner(ScriptedPlanner):
        def first_plan(self, goal, catalogue, ctx=None):
            # The runtime clamps deadline_s to a 0.1 s floor; sleep past it so
            # the deadline assertion is deterministic on fast machines.
            time.sleep(0.2)
            return super().first_plan(goal, catalogue, ctx)

    run = _run("How many active students are in Grade 7?",
               planner=SlowPlanner([{"tool": "roster.query", "args": {}}]),
               deadline_s=0.02)
    assert run["status"] == "BUDGET_EXCEEDED"
    assert run["refusal_code"] == "BUDGET_DEADLINE"


def test_11_done_without_evidence_is_refused(seeded):
    planner = ScriptedPlanner(
        [],
        first_done=Decision(done=True, answer="The carbon footprint is 41 tonnes."),
    )
    run = _run("Why did Grade 7 attendance drop?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "NO_EVIDENCE"


def test_11b_done_with_unrelated_evidence_is_refused(seeded):
    planner = ScriptedPlanner(
        [{"tool": "roster.query", "args": {"grades": [7]}}],
    )
    # A roster count is not admissible evidence for the attendance intent.
    run = _run("Why did Grade 7 attendance drop?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "NO_EVIDENCE"


def test_12_plan_revision_increments_version(seeded):
    class RevisingPlanner(ScriptedPlanner):
        def first_plan(self, goal, catalogue, ctx=None):
            return Decision(
                done=False,
                next={"tool": "roster.query", "args": {"grades": [7]}},
                plan=[{"step": 1, "tool": "roster.query",
                       "args": {"grades": [7]}, "why": "initial"}],
            )

        def next_step(self, history, budget):
            if not history:
                revised = [
                    {"step": 1, "tool": "roster.query",
                     "args": {"grades": [7]}, "why": "revised"},
                ]
                return Decision(
                    done=False,
                    next={"tool": "roster.query", "args": {"grades": [7]}},
                    revised_plan=revised,
                    thought="revised plan",
                )
            return Decision(done=True, answer="Grade 7 has 1 active student.")

    run = _run("How many active students are in Grade 7?",
               planner=RevisingPlanner([]))
    assert run["plan_version"] == 2
    assert "REVISE" in [s["phase"] for s in run["steps"]]


# ---------------------------------------------------------------------------
# 12. LLM timeout, idempotency, PII, retention, parity
# ---------------------------------------------------------------------------

def test_13_recognised_intent_stays_deterministic_when_the_model_times_out(seeded):
    class TimeoutLLM:
        has_api_key = True

        def chat_json(self, *args, **kwargs):
            raise RuntimeError("simulated model timeout")

    # A curated service route must not depend on a model call at all; the
    # model is reserved for goals no template covers.
    run = _run("Why did Grade 7 attendance drop?", llm=TimeoutLLM())
    assert run["status"] == "AWAITING_HUMAN"
    assert run["llm_calls"] == 0
    plan_steps = [s for s in run["steps"] if s["phase"] == "PLAN"]
    assert any("Plan v1" in str((s.get("observation") or {}).get("why", ""))
               for s in plan_steps)


def test_14_idempotency_replay_returns_same_run(seeded):
    key = f"agent-test-{uuid.uuid4().hex}"
    first = _run("Why did Grade 7 attendance drop?", idempotency_key=key)
    second = _run("Why did Grade 7 attendance drop?", idempotency_key=key)
    assert first["run_id"] == second["run_id"]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM agent_runs WHERE school_id=%s "
                "AND goal_digest=%s", (SCHOOL, agent_trace.goal_digest("", key)),
            )
            assert cur.fetchone()[0] == 1


def test_15_pii_is_not_written_to_the_trace(seeded):
    goal = ("Why did Grade 7 attendance drop for 784-1990-1234567-1 "
            "parent@example.test +971 50 123 4567?")
    run = _run(goal)
    blob = json.dumps(run, default=str)
    assert "784-1990-1234567-1" not in blob
    assert "parent@example.test" not in blob
    assert "+971 50 123 4567" not in blob
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT plan::text, goal FROM agent_runs WHERE run_id=%s",
                        (run["run_id"],))
            plan_text, stored_goal = cur.fetchone()
            assert "784-1990-1234567-1" not in plan_text
            assert "parent@example.test" not in plan_text
            assert "parent@example.test" not in stored_goal


def test_16_retention_sweep_includes_agent_runs():
    assert retention_sweep.ALLOWED_TABLES["agent_runs"] == (
        "started_at", "timestamptz"
    )


def test_17_offline_and_llm_planner_parity():
    from llm_client import DeterministicLLM

    for goal in (
        "Why did Grade 7 attendance drop this term?",
        "Which Grade 9 families have overdue fees?",
        "Who can cover a Grade 8 science lesson on Thursday?",
        "How many active students are in Grade 7?",
    ):
        det = DeterministicPlanner(goal, policy.classify_intent(goal))
        llm = LLMPlanner(DeterministicLLM(), det, lambda: 5.0)
        det_plan = det.first_plan(goal, [])
        llm_plan = llm.first_plan(goal, [])
        assert det_plan.plan is not None
        assert llm_plan.plan is not None
        assert [s["tool"] for s in det_plan.plan] == [s["tool"] for s in llm_plan.plan]


def test_18_evidence_contradiction_refuses(seeded, monkeypatch):
    def _handler(ctx, args):
        return ToolResult(
            ok=True,
            observation={"contradicts": True,
                         "summary": "Observation contradicts prior claim."},
            evidence=[{"kind": "attendance_stage", "student_id": 1,
                       "effective_days": 4.0, "stage": "DAY_3"}],
        )

    _install_tool(monkeypatch, "attendance.classify", _handler,
                  permission="compliance")
    planner = ScriptedPlanner([
        {"tool": "attendance.classify", "args": {"grade_level": 7}},
    ])
    run = _run("Why did Grade 7 attendance drop?", planner=planner)
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "EVIDENCE_CONTRADICTED"


def test_20_llm_planner_happy_path(seeded):
    class FakeLLM:
        has_api_key = True

        def __init__(self):
            self.calls = 0
            self.next_calls = 0

        def chat_json(self, system, user, *, required_keys, fallback_fn,
                      task_tier=None, timeout=None, raise_on_error=False,
                      allow_fallback_model=True):
            self.calls += 1
            if "plan" in required_keys:
                return {
                    "thought": "Count the roster, then answer.",
                    "plan": [{"step": 1, "tool": "roster.query",
                              "args": {"grades": [7]}, "why": "count"}],
                    "next": {"tool": "roster.query", "args": {"grades": [7]}},
                    "done": False,
                }
            self.next_calls += 1
            if self.next_calls == 1:
                return {"done": False,
                        "next": {"tool": "roster.query",
                                 "args": {"grades": [7]}},
                        "thought": "execute the planned step"}
            return {"done": True, "next": None,
                    "answer": "Grade 7 has 1 active student.",
                    "thought": "roster evidence is sufficient"}

    fake = FakeLLM()
    # Unknown wording reaches the model; recognised service goals are curated.
    run = _run("Tell me the learner headcount in form seven", llm=fake)
    assert run["status"] == "SUCCEEDED", run
    # Alan Brain v2.1 plan-once: one LLM call plans, then the whole plan is
    # executed deterministically and synthesized from its summaries.
    assert run["llm_calls"] == 1
    assert fake.calls == 1


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def test_19_routes_run_detail_list_and_catalogue(seeded, monkeypatch):
    monkeypatch.setattr(main, "API_KEYS", {"default": "agent-route-key"})
    client = TestClient(main.app)
    response = client.post(
        "/api/v1/agent/run",
        headers={"X-API-Key": "agent-route-key"},
        json={"goal": "How many active students are in Grade 7?"},
    )
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["run_id"]
    detail = client.get(f"/api/v1/agent/runs/{run['run_id']}",
                        headers={"X-API-Key": "agent-route-key"})
    assert detail.status_code == 200
    assert detail.json()["run_id"] == run["run_id"]
    listing = client.get("/api/v1/agent/runs",
                         headers={"X-API-Key": "agent-route-key"})
    assert listing.status_code == 200
    assert any(r["run_id"] == run["run_id"] for r in listing.json()["runs"])
    tools = client.get("/api/v1/agent/tools",
                       headers={"X-API-Key": "agent-route-key"})
    assert tools.status_code == 200
    names = {t["name"] for t in tools.json()["tools"]}
    assert "notification.draft" in names and "portal.sink" in names
    # The run is for the default tenant; the route body's school_id is absent.
    assert run["school_id"] == "default"


def test_trace_reuses_one_connection_per_thread():
    """A 17-row trace must not open 17 PostgreSQL connections (M4 <300 ms beat)."""
    first = agent_trace._connect()
    second = agent_trace._connect()
    assert first is second
    agent_trace.close_thread_connection()
    third = agent_trace._connect()
    assert third is not first
    agent_trace.close_thread_connection()


# ---------------------------------------------------------------------------
# M7.0 — deterministic portal staging intent
# ---------------------------------------------------------------------------

PORTAL_GOAL = ("Fill the ADEK eSIS attendance excusal form in the portal "
               "for the top Grade 7 case.")


def test_portal_goal_stages_adek_esis_proposal(seeded):
    """M7.0: a portal goal runs the real loop and stops at the PROPOSE."""
    before = _approval_count()
    run = _run(PORTAL_GOAL)
    assert run["status"] == "AWAITING_HUMAN", run
    assert run["intent"] == "portal"
    assert run["llm_calls"] == 0
    tools = [s["tool"] for s in run["steps"] if s["phase"] == "ACT"]
    assert tools == ["attendance.classify", "policy.lookup", "portal.sink"]
    propose = [s for s in run["steps"] if s["phase"] == "PROPOSE"]
    assert len(propose) == 1
    proposal = propose[0]
    assert proposal["tool"] == "portal.sink"
    assert proposal["status"] == "PROPOSED"
    assert proposal["outbox_id"] is None
    observation = proposal["observation"]
    assert observation["portal_target"] == "adek_esis"
    assert observation["fields_resolved"] == observation["fields_total"] >= 1
    assert observation["save_clicked"] is False
    assert observation["guardrails"]["save_clicked"] is False
    assert observation["guardrails"]["target"] == "ADEK eSIS"

    approval_id = run["outcome"]["approval_id"]
    assert proposal["approval_id"] == approval_id
    approval = main.approval_store.get(approval_id)
    assert approval["status"] == "PENDING_HUMAN_APPROVAL"
    assert approval["action"] == "UPDATE_ATTENDANCE_EXCUSED"
    payload = approval["payload"]
    assert payload["portal_target"] == "adek_esis"
    # The staged date is the seeded top absence (2026-09-11), never hardcoded.
    assert payload["attendance_date"] == "2026-09-11"
    assert payload["status"] == "absent"
    assert payload["minutes_present"] == 0
    assert payload["_save_clicked"] is False
    assert _approval_count() == before + 1
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM action_outbox WHERE action_id=%s",
                        (approval_id,))
            assert cur.fetchone()[0] == 0
    audits = _audit_agent_rows(run["run_id"])
    assert len(audits) == 1 and audits[0]["outcome"] == "AWAITING_HUMAN"


def test_portal_goal_without_absence_evidence_refuses():
    """M7.0: a portal goal with no seeded absence refuses, never invents."""
    run = run_agent(
        "Fill the ADEK eSIS attendance excusal form in the portal.",
        school_id=f"{SCHOOL}-empty",
        services=_services(),
        actor="test", role="service", permissions=ALL_PERMISSIONS,
        deadline_s=15.0,
    )
    assert run["status"] == "REFUSED"
    assert run["refusal_code"] == "NO_EVIDENCE"
    assert not [s for s in run["steps"]
                if s["phase"] == "ACT" and s["tool"] == "portal.sink"]


def test_portal_planner_never_invents_a_student_or_date():
    """M7.0: portal.sink args come from history or the run refuses."""
    planner = DeterministicPlanner(PORTAL_GOAL, "portal")
    first = planner.first_plan(PORTAL_GOAL, [])
    assert not first.done
    assert [s["tool"] for s in first.plan] == [
        "attendance.classify", "policy.lookup", "portal.sink"]

    # Step 1 answered with no top student: the planner must refuse, not invent.
    planner.next_step([], {"steps_used": 0})
    refusal = planner.next_step(
        [{"tool": "attendance.classify", "observation": {}, "evidence": []}],
        {"steps_used": 1})
    refusal = planner.next_step(
        [{"tool": "attendance.classify", "observation": {}, "evidence": []},
         {"tool": "policy.lookup", "observation": {}, "evidence": []}],
        {"steps_used": 2})
    assert refusal.done
    assert refusal.refusal_code == "NO_EVIDENCE"

    # A student but no absence date is still a refusal: no hardcoded demo date.
    planner = DeterministicPlanner(PORTAL_GOAL, "portal")
    planner.first_plan(PORTAL_GOAL, [])
    history = [
        {"tool": "attendance.classify",
         "observation": {"top_student_id": 42}, "evidence": []},
        {"tool": "policy.lookup", "observation": {}, "evidence": []},
    ]
    planner.next_step(history[:1], {"steps_used": 0})
    planner.next_step(history, {"steps_used": 1})
    decision = planner.next_step(history, {"steps_used": 2})
    assert decision.done
    assert decision.refusal_code == "NO_EVIDENCE"

    # With real history the sink args resolve to the observed student + date.
    planner = DeterministicPlanner(PORTAL_GOAL, "portal")
    planner.first_plan(PORTAL_GOAL, [])
    history = [
        {"tool": "attendance.classify",
         "observation": {"top_student_id": 42,
                         "top_absence_date": "2026-09-11"},
         "evidence": []},
        {"tool": "policy.lookup", "observation": {}, "evidence": []},
    ]
    planner.next_step(history[:1], {"steps_used": 0})
    planner.next_step(history, {"steps_used": 1})
    decision = planner.next_step(history, {"steps_used": 2})
    assert not decision.done
    assert decision.next["tool"] == "portal.sink"
    assert decision.next["args"] == {
        "portal_target": "adek_esis",
        "student_id": 42,
        "fields": {"attendance_date": "2026-09-11", "status": "absent",
                   "minutes_present": 0},
    }


def test_hero_attendance_goal_stays_the_notification_run(seeded):
    """M7.0: the portal intent must not steal the M4 hero goal."""
    run = _run("Why did Grade 7 attendance drop this term, and what should we do?")
    assert run["intent"] == "attendance"
    tools = [s["tool"] for s in run["steps"] if s["phase"] == "ACT"]
    assert "portal.sink" not in tools
    assert tools[-1] == "notification.draft"
