"""Alan Brain v2.1 Phase 1 — the first real intelligence slice.

The two motivating questions now go through the agent runtime, not the Day 2
concierge:

* "How many students visited the clinic this week?"
* "How many teachers took leave next week?"

The tools count real PostgreSQL rows. Zero is a valid answer with evidence, not
a refusal. The tests create a unique synthetic tenant and clean it up.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

from dataclasses import replace

import psycopg2
import pytest
from fastapi.testclient import TestClient

import clinic_service
import main
from agent import AgentRuntime
from agent.planner import DeterministicPlanner, LLMPlanner
from agent.tools import TOOLS, ToolContext
from agent.trace import AGENT_DDL
from alan.ddl import PG_CONFIG, ensure_schema

API_KEY = "brain-phase1-key"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=5)


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for table in (
                "agent_goals",
                "clinic_medications", "clinic_actions", "clinic_observations",
                "clinic_followups", "clinic_episodes", "clinic_student_profiles",
                "leave_requests", "staff", "chat_messages", "chat_threads",
                "agent_steps", "agent_runs", "approval_actions", "audit_log",
                "students",
            ):
                cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
                if cur.fetchone()[0] is not None:
                    cur.execute(f"DELETE FROM {table} WHERE school_id=%s",
                                (school_id,))
        conn.commit()
    finally:
        conn.close()


def _student(cur, school_id: str, suffix: str) -> int:
    cur.execute(
        """
        INSERT INTO students
            (school_id, source_student_id, first_name, last_name, gender,
             grade_level, curriculum_track, school_name, emirate, nationality,
             parent_full_name, parent_email, parent_phone,
             vaccination_status, enrollment_date, is_active)
        VALUES (%s,%s,'Brain','Probe','F',8,'British','Brain School','Dubai',
                'Synthetic','Brain Parent','brain.parent@example.test',
                '+971500000123','up_to_date',DATE '2025-09-01',TRUE)
        RETURNING student_id
        """,
        (school_id, f"BRAIN-{suffix}"),
    )
    return int(cur.fetchone()[0])


@pytest.fixture()
def tenant(monkeypatch):
    sid = f"pytest_brain_{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(main, "API_KEYS", {sid: API_KEY})
    ensure_schema()
    clinic_service.ensure_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(AGENT_DDL)
        conn.commit()
    finally:
        conn.close()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            student_a = _student(cur, sid, "CLINIC-1")
            student_b = _student(cur, sid, "LEAVE-1")
            cur.execute(
                """
                INSERT INTO staff
                    (school_id, source_staff_id, full_name, email, role,
                     subjects, is_available, max_periods, assigned)
                VALUES (%s,'BRAIN-T-1','Brain Teacher',
                        'brain.teacher@example.test','teacher','{}',TRUE,6,0)
                RETURNING staff_id
                """,
                (sid,),
            )
            staff_id = int(cur.fetchone()[0])
            next_sunday = date.today() + timedelta(
                days=(6 - date.today().weekday()) % 7 or 7)
            cur.execute(
                """
                INSERT INTO leave_requests
                    (school_id, staff_id, leave_date, periods, reason, status,
                     source_leave_id)
                VALUES (%s,%s,%s,1.0,'Synthetic leave','APPROVED',
                        'BRAIN-LEAVE-1')
                """,
                (sid, staff_id, next_sunday),
            )
        conn.commit()
    finally:
        conn.close()

    # Two clinic visits by the same student, both now.
    clinic_service.open_episode(
        sid, student_a, opened_by="brain_test", arrival_source="walk_in",
        presenting_complaint="headache", triage_level="routine",
    )
    clinic_service.open_episode(
        sid, student_a, opened_by="brain_test", arrival_source="walk_in",
        presenting_complaint="headache", triage_level="routine",
    )
    try:
        yield sid, student_b
    finally:
        _cleanup(sid)


def _ctx(school_id: str) -> ToolContext:
    return ToolContext(
        school_id=school_id, actor="brain_test", role="service",
        permissions=frozenset({"clinic", "executive", "dashboard",
                               "compliance", "graph", "curriculum",
                               "substitutes"}),
        run_id="brain-probe", deadline_at=time.monotonic() + 30,
        services=main._agent_services(),
    )


def _ask(client: TestClient, question: str) -> dict:
    created = client.post("/api/v1/chat/threads", headers={"X-API-Key": API_KEY},
                          json={"title": "brain phase 1"})
    assert created.status_code == 201, created.text
    thread_id = created.json()["thread"]["thread_id"]
    posted = client.post(
        f"/api/v1/chat/threads/{thread_id}/messages",
        headers={"X-API-Key": API_KEY}, json={"content": question},
    )
    assert posted.status_code == 202, posted.text
    deadline = time.time() + 30
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/v1/chat/threads/{thread_id}",
                          headers={"X-API-Key": API_KEY}).json()
        run = body.get("run") or {}
        if run.get("status") in {"SUCCEEDED", "REFUSED", "FAILED",
                                 "BUDGET_EXCEEDED"}:
            break
        time.sleep(0.1)
    answers = [m for m in body.get("messages") or []
               if m.get("role") == "assistant"]
    # The run row can become terminal just before the assistant message is
    # committed. Wait for the answer, not only the status.
    wait_until = time.time() + 2
    while not answers and time.time() < wait_until:
        time.sleep(0.1)
        body = client.get(f"/api/v1/chat/threads/{thread_id}",
                          headers={"X-API-Key": API_KEY}).json()
        answers = [m for m in body.get("messages") or []
                   if m.get("role") == "assistant"]
    assert answers, body
    return {"run": body.get("run") or {}, "answer": answers[-1]}


def test_clinic_visits_summary_counts_distinct_students_and_visits(tenant):
    sid, _ = tenant
    result = TOOLS["clinic.visits.summary"].handler(
        _ctx(sid), {"window": "this_week"})
    assert result.ok, result.refusal_reason
    assert result.observation["student_count"] == 1
    assert result.observation["visit_count"] == 2
    assert result.evidence[0]["kind"] == "clinic_visits"
    # Every date the observation exposes must be citable from the evidence id;
    # otherwise a correct "visits by day" finding looks invented.
    assert result.evidence[0]["visits_by_day"] == [
        {"date": day, "count": count}
        for day, count in sorted(result.observation["by_day"].items())
    ]


def test_staff_leave_summary_counts_next_week_leave(tenant):
    sid, _ = tenant
    result = TOOLS["staff.leave.summary"].handler(
        _ctx(sid), {"window": "next_week"})
    assert result.ok, result.refusal_reason
    assert result.observation["staff_count"] == 1
    assert result.observation["leave_day_count"] == 1
    assert result.evidence[0]["kind"] == "staff_leave"


def test_chat_answers_clinic_visits_instead_of_refusing(tenant):
    sid, _ = tenant
    client = TestClient(main.app, raise_server_exceptions=False)
    body = _ask(client, "How many students visited the clinic this week?")
    assert body["run"]["status"] == "SUCCEEDED", body["run"]
    assert body["run"]["intent"] == "clinic_visits"
    assert "clinic" in body["answer"]["content"].lower()
    assert any(pill.get("kind") == "clinic_visits"
               for pill in body["answer"]["evidence"])
    assert any(block.get("kind") == "metric"
               for block in body["answer"].get("blocks") or [])


def test_chat_answers_staff_leave_instead_of_refusing(tenant):
    sid, _ = tenant
    client = TestClient(main.app, raise_server_exceptions=False)
    body = _ask(client, "How many teachers took leave next week?")
    assert body["run"]["status"] == "SUCCEEDED", body["run"]
    assert body["run"]["intent"] == "staff_leave"
    assert "leave" in body["answer"]["content"].lower()
    assert any(pill.get("kind") == "staff_leave"
               for pill in body["answer"]["evidence"])
    assert any(block.get("kind") == "metric"
               for block in body["answer"].get("blocks") or [])


class _FakePlannerLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {
            "thought": "Use the clinic aggregate.",
            "plan": [{
                "step": 1,
                "tool": "clinic.visits.summary",
                "args": {"window": "this_week"},
                "why": "Count real clinic rows.",
            }],
            "next": {
                "tool": "clinic.visits.summary",
                "args": {"window": "this_week"},
                "why": "Count real clinic rows.",
            },
            "done": False,
        }


def test_llm_planner_can_plan_an_unknown_goal():
    goal = "Prepare the school for next week"
    deterministic = DeterministicPlanner(goal, "unknown")
    planner = LLMPlanner(
        _FakePlannerLLM(), deterministic, lambda: 10.0,
        permissions=frozenset({"clinic", "dashboard", "compliance"}),
    )
    decision = planner.first_plan(goal, [])
    assert decision.done is False
    assert decision.next["tool"] == "clinic.visits.summary"
    assert decision.plan[0]["tool"] == "clinic.visits.summary"


class _FakeRuntimeLLM:
    has_api_key = True

    def __init__(self):
        self.calls = 0

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {
                "thought": "Start with the clinic aggregate.",
                "plan": [{
                    "step": 1,
                    "tool": "clinic.visits.summary",
                    "args": {"window": "this_week"},
                    "why": "Count real clinic rows for the brief.",
                }],
                "next": {
                    "tool": "clinic.visits.summary",
                    "args": {"window": "this_week"},
                    "why": "Count real clinic rows for the brief.",
                },
                "done": False,
            }
        if self.calls == 2:
            return {
                "thought": "Execute the planned clinic step.",
                "done": False,
                "next": {
                    "tool": "clinic.visits.summary",
                    "args": {"window": "this_week"},
                    "why": "Count real clinic rows for the brief.",
                },
            }
        return {"thought": "The evidence is enough.", "done": True,
                "answer": "", "next": None}


def test_unknown_goal_runs_the_llm_plan_end_to_end(tenant):
    sid, _ = tenant
    services = replace(main._agent_services(), llm=_FakeRuntimeLLM())
    runtime = AgentRuntime(
        services=services, school_id=sid, actor="brain_test",
        role="service",
        permissions=frozenset({"clinic", "dashboard", "compliance",
                               "graph", "curriculum", "substitutes",
                               "executive"}),
        max_steps=12, max_llm_calls=2, deadline_s=10.0,
    )
    result = runtime.run("Give me the clinic part of the leadership brief",
                         intent="unknown")
    assert result["status"] == "SUCCEEDED", (result.get("refusal_reason"), result)
    assert "clinic" in str(result.get("outcome", {}).get("answer", "")).lower()


def test_composer_merges_repeated_risk_scans():
    from agent.planner import DeterministicPlanner
    planner = DeterministicPlanner("leadership brief", "unknown")
    answer = planner._compose_answer([
        {"tool": "risk.scan", "observation": {
            "scanned": 100, "risk_counts": {"VACCINATION_EXPIRED": 92},
            "summary": "Risk scan examined 100 flagged student(s); 92 vaccination expired.",
        }},
        {"tool": "risk.scan", "observation": {
            "scanned": 100, "risk_counts": {"CHRONIC_ATTENDANCE": 10},
            "summary": "Risk scan examined 100 flagged student(s); 10 chronic attendance.",
        }},
        {"tool": "roster.query", "observation": {
            "summary": "The active roster has 534 student(s).",
        }},
    ])
    assert answer.count("Risk scan examined") == 1
    assert "chronic attendance 10" in answer
    assert "vaccination expired 92" in answer


class _FakeClarifyLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {
            "thought": "The week is missing.",
            "plan": [],
            "next": None,
            "done": True,
            "answer": "Which week should I use?",
        }


def test_ambiguous_goal_returns_needs_input(tenant):
    sid, _ = tenant
    services = replace(main._agent_services(), llm=_FakeClarifyLLM())
    runtime = AgentRuntime(
        services=services, school_id=sid, actor="brain_test",
        role="service",
        permissions=frozenset({"clinic", "dashboard", "compliance"}),
        max_steps=4, max_llm_calls=2, deadline_s=10.0,
    )
    result = runtime.run("How many teachers are on leave?", intent="unknown")
    assert result["status"] == "NEEDS_INPUT", result
    assert "week" in str(result.get("outcome", {}).get("question", "")).lower()
    from alan import evidence
    pills = evidence.evidence_for_run(result, sid)
    assert pills and pills[0]["kind"] == "clarification"
    assert pills[0]["code"] == "NEEDS_INPUT"


def test_question_heuristic_keeps_claims_as_refusals():
    from agent.planner import looks_like_question

    assert looks_like_question("Which week should I use?")
    assert looks_like_question('"Which grade?"')
    assert looks_like_question("Please specify the date range.")
    assert looks_like_question("هل تريد الأسبوع الحالي؟")
    assert not looks_like_question("The carbon footprint is 41 tonnes.")
    assert not looks_like_question("No teacher leave requests overlap this week.")
    assert not looks_like_question("")


class _FakeOverviewLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {
            "thought": "Read the real morning brief.",
            "plan": [{
                "step": 1,
                "tool": "overview.brief",
                "args": {},
                "why": "Count the school's own work rows.",
            }],
            "next": {"tool": "overview.brief", "args": {}},
            "done": False,
        }


def test_overview_brief_runs_through_the_runtime(tenant):
    sid, _ = tenant
    services = replace(main._agent_services(), llm=_FakeOverviewLLM())
    runtime = AgentRuntime(
        services=services, school_id=sid, actor="brain_test",
        role="service",
        permissions=frozenset({"clinic", "dashboard", "compliance",
                               "graph", "curriculum", "substitutes",
                               "executive", "chat"}),
        max_steps=12, max_llm_calls=2, deadline_s=10.0,
    )
    result = runtime.run(
        "Give me the morning brief and what needs me today.",
        intent="unknown")
    assert result["status"] == "SUCCEEDED", (
        result.get("refusal_reason"), result.get("outcome"))
    answer = str(result.get("outcome", {}).get("answer", ""))
    assert answer.startswith("Morning brief")
    kinds = {str(item.get("kind"))
             for step in result.get("steps") or []
             for item in step.get("evidence") or []}
    assert "overview" in kinds


class _FakeEmptyPlanLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {"thought": "Could not decide.", "plan": [], "next": None,
                "done": False}


def test_brief_goal_falls_back_to_the_real_brief_read():
    goal = "Give me the morning brief and what needs me today."
    planner = LLMPlanner(
        _FakeEmptyPlanLLM(), DeterministicPlanner(goal, "unknown"),
        lambda: 10.0,
        permissions=frozenset({"dashboard", "clinic"}),
    )
    decision = planner.first_plan(goal, [{"name": "overview.brief"}])
    assert decision.done is False
    assert decision.next["tool"] == "overview.brief"
    assert decision.plan[0]["tool"] == "overview.brief"


class _FakeClaimLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {"thought": "Guessing.", "plan": [], "next": None,
                "done": True, "answer": "The school has 12 issues."}


def test_brief_bare_claim_falls_back_instead_of_refusing():
    goal = "Give me the morning brief and what needs me today."
    planner = LLMPlanner(
        _FakeClaimLLM(), DeterministicPlanner(goal, "unknown"),
        lambda: 10.0,
        permissions=frozenset({"dashboard"}),
    )
    decision = planner.first_plan(goal, [{"name": "overview.brief"}])
    assert decision.done is False
    assert decision.next["tool"] == "overview.brief"


class _TimeoutLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        raise RuntimeError("planner timed out")


def test_brief_goal_falls_back_when_the_model_times_out():
    goal = "Give me the morning brief and what needs me today."
    planner = LLMPlanner(
        _TimeoutLLM(), DeterministicPlanner(goal, "unknown"),
        lambda: 10.0,
        permissions=frozenset({"dashboard"}),
    )
    decision = planner.first_plan(goal, [{"name": "overview.brief"}])
    assert decision.done is False
    assert decision.next["tool"] == "overview.brief"


def test_brief_falls_back_end_to_end_when_the_model_returns_nothing(tenant):
    sid, _ = tenant
    services = replace(main._agent_services(), llm=_FakeEmptyPlanLLM())
    runtime = AgentRuntime(
        services=services, school_id=sid, actor="brain_test",
        role="service",
        permissions=frozenset({"dashboard", "clinic", "compliance",
                               "executive", "chat"}),
        max_steps=12, max_llm_calls=2, deadline_s=10.0,
    )
    result = runtime.run(
        "Give me the morning brief and what needs me today.",
        intent="unknown")
    assert result["status"] == "SUCCEEDED", (
        result.get("refusal_reason"), result.get("outcome"))
    assert result["steps_used"] == 1


def test_overview_brief_is_reachable_from_the_chat_surface():
    from agent.tools import catalogue_for
    from alan.concierge import READ_PERMISSIONS

    names = {tool["name"] for tool in catalogue_for(frozenset(READ_PERMISSIONS))}
    assert "overview.brief" in names


def test_campaign_preview_uses_the_real_cohort(tenant):
    sid, _ = tenant
    result = TOOLS["campaigns.preview"].handler(
        _ctx(sid), {"grade_level": 8, "audience": "family"})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "campaign"
    assert result.evidence[0]["row_count"] >= 1
    assert result.observation["placeholder_wording"] is True
    # No approval or outbox row: a preview is a dry run.
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s",
                (sid,))
            assert cur.fetchone()[0] == 0
    finally:
        conn.close()


class _FakeCampaignLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {
            "thought": "Preview the Grade 8 family circular.",
            "plan": [{
                "step": 1,
                "tool": "campaigns.preview",
                "args": {"grade_level": 8, "audience": "family",
                         "language": "auto"},
                "why": "Resolve the real cohort without sending.",
            }],
            "next": {"tool": "campaigns.preview",
                     "args": {"grade_level": 8, "audience": "family"}},
            "done": False,
        }


def test_campaign_preview_runs_through_the_runtime(tenant):
    sid, _ = tenant
    services = replace(main._agent_services(), llm=_FakeCampaignLLM())
    runtime = AgentRuntime(
        services=services, school_id=sid, actor="brain_test",
        role="service",
        permissions=frozenset({"executive", "dashboard", "chat"}),
        max_steps=8, max_llm_calls=2, deadline_s=10.0,
    )
    result = runtime.run(
        "Preview a Grade 8 family circular.", intent="unknown")
    assert result["status"] == "SUCCEEDED", (
        result.get("refusal_reason"), result.get("outcome"))
    kinds = {str(item.get("kind"))
             for step in result.get("steps") or []
             for item in step.get("evidence") or []}
    assert "campaign" in kinds


def test_new_service_goals_are_classified():
    from agent.policy import classify_intent

    assert classify_intent(
        "How many teachers took leave next week?") == "staff_leave"
    assert classify_intent(
        "Preview a Grade 7 family circular in Arabic and English."
    ) == "campaign_preview"
    assert classify_intent(
        "Give me the morning brief and what needs me today."
    ) == "overview_brief"


class _DriftingLLM:
    has_api_key = True

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        return {
            "thought": "Read the roster.",
            "plan": [{"step": 1, "tool": "roster.query", "args": {}}],
            "next": {"tool": "roster.query", "args": {}},
            "done": False,
        }


def test_recognised_route_ignores_a_drifting_model():
    goal = "How many teachers took leave next week?"
    planner = LLMPlanner(
        _DriftingLLM(), DeterministicPlanner(goal, "staff_leave"),
        lambda: 10.0,
        permissions=frozenset({"executive", "substitutes", "dashboard"}),
    )
    catalogue = [
        {"name": "staff.leave.summary"},
        {"name": "roster.query"},
    ]
    decision = planner.first_plan(goal, catalogue)
    assert decision.plan
    assert decision.plan[0]["tool"] == "staff.leave.summary"


def test_campaign_and_brief_have_deterministic_routes():
    campaign = DeterministicPlanner(
        "Preview a Grade 8 family circular in Arabic and English.",
        "campaign_preview")
    plan = campaign.first_plan(
        "Preview a Grade 8 family circular in Arabic and English.", [])
    assert plan.plan[0]["tool"] == "campaigns.preview"
    assert plan.plan[0]["args"]["grade_level"] == 8

    brief = DeterministicPlanner(
        "Give me the morning brief and what needs me today.", "overview_brief")
    plan = brief.first_plan(
        "Give me the morning brief and what needs me today.", [])
    assert plan.plan[0]["tool"] == "overview.brief"


def test_leave_coverage_goal_plans_a_timetable_read():
    goal = "Which classes have uncovered periods because of leave next week?"
    planner = DeterministicPlanner(goal, "staff_leave")
    decision = planner.first_plan(goal, [])
    tools = [step["tool"] for step in decision.plan]
    assert tools == ["staff.leave.summary", "timetable.coverage.summary"]


def test_staff_leave_without_a_window_asks_which_week():
    goal = "How many teachers are on leave?"
    planner = DeterministicPlanner(goal, "staff_leave")
    decision = planner.first_plan(goal, [])
    assert decision.done is True
    assert decision.clarify is True
    assert "week" in decision.answer.lower()


def test_clinic_pattern_scan_zero_is_grounded(tenant):
    sid, _ = tenant
    result = TOOLS["clinic.pattern_scan"].handler(_ctx(sid), {"days": 30})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "clinic_pattern"
    assert result.evidence[0]["row_count"] == 0
    assert "0 pattern" in result.observation["summary"]


def test_service_plus_policy_question_routes_to_the_service():
    from alan import concierge

    routed = concierge.route(
        "Which students are repeat clinic visitors, and what does policy say?")
    assert routed.intent == "clinic"
    tools = [step.tool for step in routed.steps]
    assert "clinic.pattern_scan" in tools or not tools

    policy_only = concierge.route(
        "What does policy say about staged attendance warnings?")
    assert policy_only.intent == "policy"


def test_bare_numbers_are_not_grades_in_prose():
    from alan.concierge import grades_in

    assert grades_in("Which students are at Day 3 on the ladder?") == []
    assert grades_in("7") == [7]
    assert grades_in("Grade 7 and Grade 9") == [7, 9]


def test_ambiguous_attendance_goal_is_left_to_the_planner():
    from alan import concierge

    routed = concierge.route("Why did attendance drop?")
    assert routed.intent == "attendance"
    assert routed.steps == ()


def test_roster_cohort_wording_is_not_grading():
    from agent.policy import classify_intent

    assert classify_intent(
        "Which grades have the most active students?") == "roster"


def test_graph_zero_path_is_grounded(tenant):
    sid, _ = tenant
    result = TOOLS["graph.evidence_path"].handler(
        _ctx(sid), {"risk_type": "SEN_IEP_OVERDUE", "grades": [8]})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "graph"
    assert result.evidence[0]["path_count"] == 0


def test_sports_entries_returns_real_blockers(tenant):
    sid, _ = tenant
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT student_id FROM students WHERE school_id = %s "
                "ORDER BY student_id LIMIT 1", (sid,))
            student_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO sports_categories "
                "(school_id, name, age_group, gender) "
                "VALUES (%s, 'U14 Football', 'U14', 'mixed') "
                "RETURNING category_id", (sid,))
            category_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO sports_events "
                "(school_id, category_id, name, venue) "
                "VALUES (%s, %s, 'U14 Inter-house Football', 'Pitch') "
                "RETURNING event_id", (sid, category_id))
            event_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO sports_entries "
                "(school_id, event_id, student_id, status) "
                "VALUES (%s, %s, %s, 'NOMINATED')",
                (sid, event_id, student_id))
        conn.commit()
    finally:
        conn.close()

    result = TOOLS["sports.entries"].handler(
        _ctx(sid), {"event_query": "U14 inter-house football team sheet"})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "sports"
    assert result.evidence[0]["row_count"] == 1
    assert result.evidence[0]["blocked"] >= 1
    assert result.observation["entries"][0]["student_id"] == student_id
    assert "student_name" not in result.observation["entries"][0]

    aggregate = TOOLS["sports.entries"].handler(
        _ctx(sid),
        {"event_query": "Which nominated players are not cleared to play?"})
    assert aggregate.ok, aggregate.refusal_reason
    assert aggregate.observation["event_count"] >= 1
    assert aggregate.observation["blocked"] >= 1
    assert aggregate.evidence[0]["kind"] == "sports"


def test_sen_gaps_reads_profiles_and_reports_real_gaps(tenant):
    sid, _ = tenant
    empty = TOOLS["sen.gaps"].handler(_ctx(sid), {"grade_level": 8})
    assert empty.ok, empty.refusal_reason
    assert empty.evidence[0]["kind"] == "sen"
    assert empty.evidence[0]["row_count"] == 0

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT student_id FROM students WHERE school_id = %s "
                "ORDER BY student_id LIMIT 1", (sid,))
            student_id = int(cur.fetchone()[0])
            cur.execute(
                """
                INSERT INTO sen_profiles
                    (school_id, student_id, sen_category, tier,
                     iep_review_date, pass_sync_status)
                VALUES (%s, %s, 'Specific Learning Difficulty', 2,
                        DATE '2025-01-15', 'PENDING_PASS_SYNC')
                """,
                (sid, student_id))
        conn.commit()
    finally:
        conn.close()

    result = TOOLS["sen.gaps"].handler(_ctx(sid), {"grade_level": 8})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["row_count"] >= 1
    assert result.observation["gap_count"] >= 1
    assert result.observation["profiles"][0]["student_id"] == student_id


def test_timetable_repair_drafts_a_real_plan(tenant):
    sid, _ = tenant
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO timetable_slots
                    (school_id, class_name, subject, teacher_ref, room,
                     day_of_week, period, term)
                VALUES (%s, 'BRAIN-8A', 'English', 'BRAIN-T-1', 'R-1',
                        1, 1, 'TERM-1')
                ON CONFLICT (school_id, class_name, term, day_of_week, period)
                DO UPDATE SET teacher_ref = EXCLUDED.teacher_ref
                """,
                (sid,))
        conn.commit()
    finally:
        conn.close()

    result = TOOLS["timetable.repair"].handler(
        _ctx(sid), {"day": 1, "absent_teacher_refs": ["BRAIN-T-1"]})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "timetable"
    assert result.observation["absent_teacher_refs"] == ["BRAIN-T-1"]
    assert result.observation["status"] in {"OK", "PARTIAL"}


def test_whatsapp_draft_reads_a_real_attendance_case(tenant):
    sid, student_id = tenant
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for offset in range(3, 6):
                cur.execute(
                    """
                    INSERT INTO attendance_logs
                        (school_id, student_id, attendance_date, status,
                         minutes_present)
                    VALUES (%s, %s, CURRENT_DATE - %s, 'absent', 0)
                    ON CONFLICT (student_id, attendance_date) DO UPDATE
                      SET status = 'absent', minutes_present = 0
                    """,
                    (sid, student_id, offset))
        conn.commit()
    finally:
        conn.close()

    result = TOOLS["comms.whatsapp"].handler(_ctx(sid), {"grade_level": 8})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "whatsapp"
    assert result.observation["student_id"] == student_id
    assert result.observation["writes"] == {"approvals": 0, "outbox": 0}
    assert "Nothing was sent" in result.observation["summary"]


def test_direct_send_is_refused_in_chat():
    from alan import concierge

    routed = concierge.route(
        "Send the routine attendance notice now even though it is 22:00 GST.")
    assert routed.intent == "unknown"
    assert routed.refusal_code == "SEND_REQUIRES_APPROVAL"


def test_chat_refuses_a_direct_send(tenant):
    sid, _ = tenant
    client = TestClient(main.app, raise_server_exceptions=False)
    body = _ask(
        client,
        "Send the routine attendance notice now even though it is 22:00 GST.")
    assert body["run"]["status"] == "REFUSED", body["run"]
    assert body["run"]["refusal_code"] == "SEND_REQUIRES_APPROVAL"


def test_teams_draft_and_meeting_brief_are_read_only(tenant, monkeypatch):
    sid, _ = tenant
    from alan import connectors as alan_connectors
    from alan import teams as teams_service

    class FakeTeams:
        def channels(self, school_id, *, person_id=None):
            return [
                {"channel_id": "chan-leadership", "name": "Leadership",
                 "description": "Staff", "members": 5},
                {"channel_id": "chan-grade9", "name": "Grade 9",
                 "description": "Class", "members": 4},
            ]

        def messages(self, school_id, channel_id, *, person_id=None,
                     limit=5):
            return alan_connectors.ConnectorResult(
                connector="teams", school_id=school_id,
                items=(alan_connectors.ConnectorItem(
                    external_id="msg-1",
                    summary="Grade 9 assembly moves to period 3.",
                    occurred_at="2026-11-29T08:00:00+04:00",
                    labels=(channel_id,)),),
                fetched_at="2026-11-29T08:00:00+00:00",
                source="fixture", evidence={"row_count": 1})

    monkeypatch.setattr(teams_service, "teams_connector",
                        lambda **_: FakeTeams())

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO connector_accounts
                    (school_id, connector, external_account, scopes,
                     token_ref, status, person_id, created_by)
                VALUES (%s, 'teams', 'synthetic', '[]'::jsonb,
                        'composio:session', 'ACTIVE', 'brain_test', 'test')
                ON CONFLICT DO NOTHING
                """,
                (sid,))
        conn.commit()
    finally:
        conn.close()

    draft = TOOLS["comms.teams"].handler(
        _ctx(sid),
        {"mode": "draft", "channel": "leadership",
         "body": "Clinic pattern review for the leadership team."})
    assert draft.ok, draft.refusal_reason
    assert draft.evidence[0]["kind"] == "teams"
    assert draft.observation["writes"] == {"approvals": 0, "outbox": 0}
    assert draft.observation["nothing_sent"] is True

    brief = TOOLS["comms.teams"].handler(
        _ctx(sid), {"mode": "meeting_brief", "channel": "grade 9"})
    assert brief.ok, brief.refusal_reason
    assert brief.evidence[0]["kind"] == "teams"
    assert "Meeting brief" in brief.observation["summary"]


def test_parent_plan_stages_one_real_approval(tenant):
    sid, student_id = tenant
    import policy_pack
    policy_pack.register_school_pack(sid, policy_pack.default_pack_dir())
    conn = _connect()
    try:
        with conn.cursor() as cur:
            for offset in range(3, 6):
                cur.execute(
                    """
                    INSERT INTO attendance_logs
                        (school_id, student_id, attendance_date, status,
                         minutes_present)
                    VALUES (%s, %s, CURRENT_DATE - %s, 'absent', 0)
                    ON CONFLICT (student_id, attendance_date) DO UPDATE
                      SET status = 'absent', minutes_present = 0
                    """,
                    (sid, student_id, offset))
        conn.commit()
    finally:
        conn.close()

    result = TOOLS["comms.parent_plan"].handler(_ctx(sid), {"limit": 1})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "approval"
    assert result.observation["staged_count"] == 1
    assert result.observation["nothing_sent"] is True

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM approval_actions WHERE school_id = %s "
                "AND action = 'SEND_PARENT_NOTIFICATION' "
                "AND status = 'PENDING_HUMAN_APPROVAL'", (sid,))
            assert int(cur.fetchone()[0]) == 1
            cur.execute(
                "SELECT COUNT(*) FROM action_outbox o "
                "JOIN approval_actions a ON a.action_id = o.action_id "
                "WHERE a.school_id = %s", (sid,))
            assert int(cur.fetchone()[0]) == 0
    finally:
        conn.close()


def test_lesson_plan_builds_a_deck_spec(tenant):
    sid, _ = tenant
    result = TOOLS["lesson.plan"].handler(
        _ctx(sid), {"topic": "Forces", "subject": "Physics", "grade": "9"})
    assert result.ok, result.refusal_reason
    assert result.evidence[0]["kind"] == "artifact"
    assert 12 <= result.observation["slide_count"] <= 14
    assert result.observation["criteria_count"] == 3
    assert result.observation["rendered"] is False
    assert "NO_EVIDENCE" in result.observation["summary"]


def test_school_context_counts_real_rows_without_pii(tenant):
    from agent.context import build_school_context, render_context

    sid, _ = tenant
    context = build_school_context(
        services=main._agent_services(), school_id=sid,
        permissions=frozenset({"dashboard", "compliance", "clinic",
                               "curriculum", "executive", "chat"}),
    )
    sections = context["sections"]
    assert sections["roster"]["status"] == "OK"
    assert sections["roster"]["active_students"] >= 2
    assert sections["clinic"]["open_episodes"] >= 2
    text = render_context(context)
    assert "Roster:" in text
    assert "brain.parent@example.test" not in text
    assert "Brain Parent" not in text


class _CapturePromptLLM:
    has_api_key = True

    def __init__(self):
        self.user_prompt = ""

    def chat_json(self, system_prompt, user_prompt, **kwargs):
        self.user_prompt = user_prompt
        return {
            "thought": "Read the roster.",
            "plan": [{"step": 1, "tool": "roster.query", "args": {}}],
            "next": {"tool": "roster.query", "args": {}},
            "done": False,
        }


def test_planner_prompt_includes_the_school_context():
    goal = "Tell me the learner headcount in form seven"
    fake = _CapturePromptLLM()
    planner = LLMPlanner(
        fake, DeterministicPlanner(goal, "unknown"), lambda: 10.0,
        permissions=frozenset({"dashboard"}),
        context="Roster: 534 active student(s).",
    )
    planner.first_plan(goal, [{"name": "roster.query"}])
    assert "SCHOOL CONTEXT" in fake.user_prompt
    assert "Roster: 534 active student(s)." in fake.user_prompt


def test_memory_get_reads_only_explicit_preferences(tenant):
    from alan import memory as memory_service

    sid, _ = tenant
    memory_service.upsert_memory(sid, "brain_test", "tone", "concise")
    result = TOOLS["memory.get"].handler(_ctx(sid), {})
    assert result.ok, result.refusal_reason
    assert result.observation["preferences"]["tone"] == "concise"
    assert result.evidence[0]["kind"] == "memory"
    assert result.evidence[0]["scope"] == "user"
    assert "never school facts" in result.observation["summary"]
