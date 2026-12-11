"""ALAN-1 Day 16 — Microsoft Teams via Composio, read + staged messages.

The gate this file pins:

* channels and messages are read per person, tenant-scoped and PII-scrubbed;
* the draft preview writes **zero** approval and **zero** outbox rows;
* staging creates exactly **one** ``SEND_TEAMS_MESSAGE`` with the channel and
  body, and **zero** outbox rows;
* execution creates **one** outbox row and calls the Teams transport exactly
  once (mocked — no network, no Azure app);
* a revoked account blocks execution **even with force**;
* there is no inbound listener, no ``@mention`` subscription and no live join;
* the meeting brief cites calendar evidence and carries no transcript;
* no read endpoint sends; tenant isolation; ``MSOE_LLM_EXTERNAL=off``.

Every channel, message and person here is synthetic.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import audit_log
import auth_gibbon
import main
import security
from alan import connector_accounts, connectors, teams
from alan.ddl import ALAN_DDL, PG_CONFIG

os.environ.setdefault(main.HOST_CONFIG.launch_secret_env, "day16-test-secret")

API_KEY = "day16-teams-key"


def _new_school(prefix: str = "day16") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _connect():
    return psycopg2.connect(**PG_CONFIG, connect_timeout=3)


def _apply_schema() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(ALAN_DDL)
        conn.commit()
    finally:
        conn.close()


def _cleanup(school_id: str) -> None:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM action_outbox WHERE action_id IN "
                "(SELECT action_id FROM approval_actions WHERE school_id = %s)",
                (school_id,),
            )
            for table in ("approval_actions", "connector_accounts", "audit_log",
                          "connector_events"):
                cur.execute(f"DELETE FROM {table} WHERE school_id = %s",
                            (school_id,))
        conn.commit()
    finally:
        conn.close()


def _write_fixture(root: Path, school_id: str) -> None:
    payload = {
        "connector": "teams",
        "school_id": school_id,
        "as_of": "2026-11-22",
        "channels": [
            {"channel_id": "chan-syn-1", "name": "Synthetic Leadership",
             "description": "Synthetic channel", "members": 5},
            {"channel_id": "chan-syn-2", "name": "Synthetic Grade 9",
             "description": "Synthetic class channel", "members": 3},
        ],
        "items": [
            {"external_id": "msg-syn-1",
             "summary": "Synthetic note from parent@example.test about cover.",
             "occurred_at": "2026-11-22T08:00:00+04:00",
             "labels": ["chan-syn-1", "staff"]},
            {"external_id": "msg-syn-2",
             "summary": "Synthetic note about the assembly.",
             "occurred_at": "2026-11-22T09:00:00+04:00",
             "labels": ["chan-syn-2", "staff"]},
        ],
    }
    directory = root / "teams"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{school_id}.json").write_text(
        json.dumps(payload), encoding="utf-8")


@pytest.fixture()
def school(tmp_path, monkeypatch):
    sid = _new_school()
    _apply_schema()
    _write_fixture(tmp_path, sid)
    monkeypatch.setattr(connectors, "FIXTURE_DIR", tmp_path)
    monkeypatch.delenv("COMPOSIO_API_KEY", raising=False)
    monkeypatch.delenv("MSOE_COMPOSIO_MCP_URL", raising=False)
    previous = dict(main.API_KEYS)
    main.API_KEYS = {sid: API_KEY}
    # The launch endpoint is rate-limited and the full `make test` run has
    # already spent the budget; reset it per test like test_whatsapp_bridge.py.
    security.rate_limiter.reset()
    try:
        yield sid
    finally:
        main.API_KEYS = previous
        _cleanup(sid)


def _client() -> TestClient:
    return TestClient(main.app)


def _session(client: TestClient, person_id: str, role: str = "teacher",
             school: str = "") -> dict[str, str]:
    secret = os.environ[main.HOST_CONFIG.launch_secret_env]
    auth_gibbon.reset_replay_cache()
    assertion = auth_gibbon.sign_payload({
        "person_id": person_id,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, secret)
    response = client.post("/api/v1/auth/launch", json={"assertion": assertion})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _connect_teams(school_id: str, person_id: str) -> None:
    connector_accounts.connect(school_id, person_id, "teams")


def _count(sql: str, params: tuple) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _approvals(school_id: str) -> int:
    return _count(
        "SELECT COUNT(*) FROM approval_actions WHERE school_id=%s AND action=%s",
        (school_id, teams.TEAMS_ACTION))


def _outbox(school_id: str) -> int:
    return _count(
        "SELECT COUNT(*) FROM action_outbox WHERE action_id IN "
        "(SELECT action_id FROM approval_actions WHERE school_id=%s)",
        (school_id,))


def _latest(school_id: str) -> dict:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT action_id, status, payload FROM approval_actions "
                "WHERE school_id=%s AND action=%s ORDER BY created_at DESC "
                "LIMIT 1", (school_id, teams.TEAMS_ACTION))
            row = cur.fetchone()
            if row is None:
                return {}
            payload = row[2]
            if isinstance(payload, str):
                payload = json.loads(payload)
            return {"action_id": row[0], "status": row[1], "payload": payload}
    finally:
        conn.close()


def _audit_outcomes(school_id: str, action: str) -> list[str]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT outcome FROM audit_log WHERE school_id=%s AND action=%s "
                "ORDER BY occurred_at DESC", (school_id, action))
            return [str(row[0]) for row in cur.fetchall()]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------

def test_read_is_per_person_and_names_the_missing_account(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)

    blocked = client.get("/api/v1/plugin/teams/channels", headers=headers)
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"]["code"] == "NOT_CONNECTED"

    _connect_teams(school, "T-A")
    channels = client.get("/api/v1/plugin/teams/channels", headers=headers)
    assert channels.status_code == 200, channels.text
    body = channels.json()
    assert body["count"] == 2
    assert body["source"] == "fixture"
    assert body["alan_can_write"] is False

    # A second person in the same school has their own (missing) account.
    other = _session(client, "T-B", school=school)
    theirs = client.get("/api/v1/plugin/teams/channels", headers=other)
    assert theirs.status_code == 422
    assert theirs.json()["detail"]["code"] == "NOT_CONNECTED"


def test_messages_are_scrubbed_and_channel_scoped(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    response = client.get(
        "/api/v1/plugin/teams/messages",
        params={"channel_id": "chan-syn-1"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    item = body["items"][0]
    assert item["external_id"] == "msg-syn-1"
    assert item["pii_scrubbed"] is True
    serialized = json.dumps(body)
    assert "parent@example.test" not in serialized
    assert body["alan_can_write"] is False


def test_a_second_school_cannot_read_the_channel(school) -> None:
    _connect_teams(school, "T-A")
    other = _new_school("day16_other")
    main.API_KEYS[other] = "other-key"
    try:
        client = _client()
        headers = _session(client, "T-A", school=other)
        response = client.get("/api/v1/plugin/teams/channels", headers=headers)
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "NOT_CONNECTED"
    finally:
        main.API_KEYS.pop(other, None)
        _cleanup(other)


# ---------------------------------------------------------------------------
# Draft + stage
# ---------------------------------------------------------------------------

def test_preview_writes_no_approval_and_no_outbox(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    response = client.get(
        "/api/v1/plugin/teams/preview",
        params={"channel_id": "chan-syn-1",
                "body": "Synthetic note. Call +971 50 111 2233."},
        headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "DRAFT"
    assert body["nothing_sent"] is True
    assert body["requires_approval"] is True
    assert body["writes"] == {"approvals": 0, "outbox": 0}
    assert "+971" not in body["body"]
    assert body["redaction_count"] >= 1
    assert _approvals(school) == 0
    assert _outbox(school) == 0


def test_stage_creates_one_approval_and_zero_outbox(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    response = client.post(
        "/api/v1/plugin/teams/stage",
        json={"channel_id": "chan-syn-1",
              "channel_name": "Synthetic Leadership",
              "body": "Synthetic message for the leadership channel."},
        headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "STAGED"
    assert body["action"] == teams.TEAMS_ACTION
    assert body["nothing_sent"] is True
    assert body["writes"] == {"approvals": 1, "outbox": 0}
    assert _approvals(school) == 1
    assert _outbox(school) == 0

    record = _latest(school)
    assert record["status"] == "PENDING_HUMAN_APPROVAL"
    assert record["payload"]["channel"] == "teams"
    assert record["payload"]["channel_id"] == "chan-syn-1"
    assert record["payload"]["body"].startswith("Synthetic message")
    assert record["payload"]["basis"]["connector"] == "teams"


def test_stage_requires_an_account_and_a_body(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    no_account = client.post(
        "/api/v1/plugin/teams/stage",
        json={"channel_id": "chan-syn-1", "body": "Synthetic."},
        headers=headers)
    assert no_account.status_code == 422
    assert no_account.json()["detail"]["code"] == "NOT_CONNECTED"

    _connect_teams(school, "T-A")
    empty = client.post(
        "/api/v1/plugin/teams/stage",
        json={"channel_id": "chan-syn-1", "body": "   "},
        headers=headers)
    assert empty.status_code == 422
    assert _approvals(school) == 0


# ---------------------------------------------------------------------------
# Approved send
# ---------------------------------------------------------------------------

class _RecordingConnector:
    """A fake Teams transport: records the send, never touches a tenant."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def send(self, school_id, payload, *, approval_id):
        self.calls.append({"school_id": school_id, "payload": dict(payload),
                           "approval_id": approval_id})
        return {"table": "teamsGraph", "channel": "teams",
                "message_id": "teams-msg-1", "tool": "FAKE_SEND",
                "idempotent": False}


def test_execution_creates_one_outbox_row_and_sends_once(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)
    staged = client.post(
        "/api/v1/plugin/teams/stage",
        json={"channel_id": "chan-syn-1",
              "body": "Synthetic message for the leadership channel."},
        headers=headers).json()
    action_id = staged["approval_id"]
    assert _outbox(school) == 0

    # Approval is a separate human action: a principal, not the teacher who
    # staged it, holds the `approvals` permission.
    approver = _session(client, "P-APPROVER", role="principal", school=school)
    recorder = _RecordingConnector()
    with patch.object(teams, "teams_connector", lambda **kw: recorder):
        response = client.post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal"},
            headers=approver)
    assert response.status_code == 200, response.text
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["approval_id"] == action_id
    assert recorder.calls[0]["payload"]["channel_id"] == "chan-syn-1"
    assert _outbox(school) == 1


def test_a_revoked_account_blocks_execution_even_with_force(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)
    action_id = client.post(
        "/api/v1/plugin/teams/stage",
        json={"channel_id": "chan-syn-1", "body": "Synthetic message."},
        headers=headers).json()["approval_id"]

    connector_accounts.revoke(school, "T-A", "teams")
    approver = _session(client, "P-APPROVER", role="principal", school=school)
    recorder = _RecordingConnector()
    with patch.object(teams, "teams_connector", lambda **kw: recorder):
        response = client.post(
            f"/api/v1/approvals/{action_id}/execute",
            json={"decision": "approve", "reviewer": "principal",
                  "force": True},
            headers=approver)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "TEAMS_CONSENT_REQUIRED"
    assert recorder.calls == []
    assert _outbox(school) == 0
    assert "BLOCKED" in _audit_outcomes(school, teams.TEAMS_ACTION)


def test_an_unapproved_send_is_refused_at_the_transport(school) -> None:
    _connect_teams(school, "T-A")
    with pytest.raises(teams.TeamsError) as excinfo:
        teams.deliver_message({"school_id": school, "person_id": "T-A"},
                              approval_id="")
    assert excinfo.value.code == "UNAPPROVED_SEND"

    connector = connectors.FixtureConnector.__subclasses__()  # sanity: exists
    assert connector
    with pytest.raises(connectors.ConnectorApprovalRequired):
        teams.ComposioTeamsConnector().send(
            school, {"person_id": "T-A", "channel_id": "c", "body": "b"},
            approval_id="")


# ---------------------------------------------------------------------------
# No inbound listener, no live join
# ---------------------------------------------------------------------------

def test_there_is_no_inbound_teams_listener() -> None:
    fixture = teams.FixtureTeamsConnector()
    with pytest.raises(teams.TeamsError) as excinfo:
        fixture.handle_webhook("default", {})
    assert excinfo.value.code == "NO_INBOUND_TEAMS"

    from alan.teams_api import build_router
    paths = [route.path for route in build_router(lambda: None).routes]
    assert not any("webhook" in path or "events" in path for path in paths)


def test_the_meeting_brief_cites_calendar_evidence_and_never_joins(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    body = client.get("/api/v1/plugin/teams/meeting-brief",
                      headers=headers).json()
    assert body["status"] == "OK"
    assert body["live_join"] is False
    assert body["recording"] is False
    assert body["transcript"] is None
    assert body["calendar"]["status"] in {"OK", "BLOCKED"}
    if body["calendar"]["status"] == "BLOCKED":
        assert body["calendar"]["reason"] == "NOT_CONNECTED"
    assert isinstance(body["events"], list)
    assert body["as_of"]
    assert body["alan_can_write"] is False


def test_no_read_endpoint_sends(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    def explode(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("a read endpoint must never send")

    with patch.object(teams.ComposioTeamsConnector, "send", explode), \
            patch.object(teams, "deliver_message", explode):
        for path, params in (
            ("/api/v1/plugin/teams", None),
            ("/api/v1/plugin/teams/channels", None),
            ("/api/v1/plugin/teams/messages", {"channel_id": "chan-syn-1"}),
            ("/api/v1/plugin/teams/preview",
             {"channel_id": "chan-syn-1", "body": "Synthetic."}),
            ("/api/v1/plugin/teams/staged", None),
            ("/api/v1/plugin/teams/meeting-brief", None),
        ):
            response = client.get(path, params=params, headers=headers)
            assert response.status_code == 200, (path, response.text)
    assert _outbox(school) == 0


# ---------------------------------------------------------------------------
# No Azure app; offline; tenant isolation
# ---------------------------------------------------------------------------

def test_no_azure_app_or_hardcoded_consent_link() -> None:
    """Composio supplies the OAuth app; Alchemist registers nothing."""
    with pytest.raises(connectors.ConnectorError):
        connectors.connect_url("teams")
    assert "teams" not in connectors.CONNECT_URL_ENVS


def test_offline_mode_and_tenant_isolation(school) -> None:
    assert os.environ.get("MSOE_LLM_EXTERNAL") == "off"
    _connect_teams(school, "T-A")

    other = _new_school("day16_iso")
    assert teams.staged(other)["count"] == 0
    assert teams.meeting_brief(other, "T-A")["event_count"] == 0
    with pytest.raises(teams.TeamsError) as excinfo:
        teams.channels(other, "T-A")
    assert excinfo.value.code == "NOT_CONNECTED"

    # The connected person's own school still reads.
    assert teams.channels(school, "T-A")["count"] == 2


# ---------------------------------------------------------------------------
# Day 17 — channel context for briefs, and notes from a shared transcript
# ---------------------------------------------------------------------------

TRANSCRIPT = """Synthetic meeting transcript. All names and details are invented.

Decision: the synthetic trip is approved.
Action: the synthetic coordinator will send the consent form by Friday.
Action: owner: Facilities - update the synthetic rota.
Chit-chat that carries no decision and no action.
"""


def test_the_brief_cites_calendar_and_channel_evidence(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    body = client.get("/api/v1/plugin/teams/meeting-brief",
                      headers=headers).json()
    assert body["status"] == "OK"
    assert body["cites_calendar_and_channel"] is True
    kinds = {row["kind"]: row for row in body["evidence"]}
    assert set(kinds) == {"calendar", "channel"}
    # The channel half is proven on the fixture; the calendar half names its
    # own blocked reason rather than disappearing.
    assert kinds["channel"]["status"] == "OK"
    assert kinds["channel"]["count"] >= 1
    assert kinds["channel"]["channel_id"]
    assert kinds["channel"]["as_of"]
    assert kinds["calendar"]["status"] in {"OK", "BLOCKED"}
    if kinds["calendar"]["status"] == "BLOCKED":
        assert kinds["calendar"]["source"] == "NOT_CONNECTED"

    # Meeting prep: an agenda built from calendar lines, and the channel context
    # travels with the brief.
    assert isinstance(body["agenda"], list)
    assert body["channel_context"]["status"] == "OK"
    assert body["channels"]
    assert body["attendees"] == []
    assert body["attendees_note"]
    # Still no bot.
    assert body["live_join"] is False
    assert body["recording"] is False
    assert body["transcript"] is None


def test_channel_context_is_scrubbed_and_tenant_scoped(school) -> None:
    _connect_teams(school, "T-A")
    client = _client()
    headers = _session(client, "T-A", school=school)

    body = client.get(
        "/api/v1/plugin/teams/channel-context",
        params={"channel_id": "chan-syn-1"}, headers=headers).json()
    assert body["status"] == "OK"
    assert body["count"] == 1
    assert body["items"][0]["external_id"] == "msg-syn-1"
    assert body["items"][0]["pii_scrubbed"] is True
    assert "parent@example.test" not in json.dumps(body)
    assert body["alan_can_write"] is False

    # A person with no Teams account gets a named blocked context, not an
    # empty channel.
    other_person = _session(client, "T-B", school=school)
    blocked = client.get(
        "/api/v1/plugin/teams/channel-context",
        params={"channel_id": "chan-syn-1"}, headers=other_person).json()
    assert blocked["status"] == "BLOCKED"
    assert blocked["reason"] == "NOT_CONNECTED"
    assert blocked["count"] == 0


def test_notes_are_proposals_and_never_assignments(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)

    body = client.post(
        "/api/v1/plugin/teams/notes/preview",
        json={"transcript": TRANSCRIPT, "channel_id": "chan-syn-1"},
        headers=headers).json()
    assert body["status"] == "OK"
    assert body["proposal_count"] == 3
    assert body["action_count"] == 2
    assert body["decision_count"] == 1
    assert body["assignments_created"] == 0
    assert body["assignments_are_proposals_only"] is True
    for proposal in body["proposals"]:
        assert proposal["kind"] in {"ACTION", "DECISION"}
        assert proposal["assignment"] is False
        assert proposal["source"].startswith("transcript:")
    # The owner is only ever a hint copied from the text.
    owner = [p for p in body["proposals"] if p["owner_hint"]]
    assert owner and "Facilities" in owner[0]["owner_hint"]
    # The chit-chat line is not turned into an action.
    assert all("Chit-chat" not in p["text"] for p in body["proposals"])
    # A follow-up body is suggested, and nothing is sent.
    assert body["suggested_followup"].startswith("Follow-up")
    assert _approvals(school) == 0
    assert _outbox(school) == 0


def test_notes_write_nothing_and_store_no_transcript(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    body = client.post(
        "/api/v1/plugin/teams/notes/preview",
        json={"transcript": TRANSCRIPT}, headers=headers).json()
    assert body["writes"] == {"approvals": 0, "outbox": 0}
    assert body["transcript_stored"] is False
    assert body["live_join"] is False
    assert body["recording"] is False
    assert _approvals(school) == 0
    assert _outbox(school) == 0


def test_notes_redact_pii_before_proposing(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    body = client.post(
        "/api/v1/plugin/teams/notes/preview",
        json={"transcript":
              "Action: call the parent on +971 50 111 2233 or "
              "parent@example.test by Friday."},
        headers=headers).json()
    assert body["redaction_count"] >= 2
    serialized = json.dumps(body)
    assert "+971" not in serialized
    assert "parent@example.test" not in serialized
    assert body["proposals"][0]["assignment"] is False


def test_notes_without_action_or_decision_markers_propose_nothing(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    body = client.post(
        "/api/v1/plugin/teams/notes/preview",
        json={"transcript": "We talked about the weather and the traffic."},
        headers=headers).json()
    assert body["status"] == "NO_ACTIONS"
    assert body["proposals"] == []
    assert body["assignments_created"] == 0
    assert body["detail"].startswith("No action or decision line")


def test_an_empty_transcript_is_refused(school) -> None:
    client = _client()
    headers = _session(client, "T-A", school=school)
    response = client.post(
        "/api/v1/plugin/teams/notes/preview",
        json={"transcript": " "}, headers=headers)
    assert response.status_code in {422}, response.text


def test_there_is_no_join_record_or_live_transcription_endpoint() -> None:
    from alan.teams_api import build_router
    paths = [route.path for route in build_router(lambda: None).routes]
    for forbidden in ("join", "record", "live", "transcribe"):
        assert not any(forbidden in path for path in paths), forbidden
    assert not any("webhook" in path or "events" in path for path in paths)


# ---------------------------------------------------------------------------
# Scope split: read surface carries no send scope (plan §2, Phase I1)
# ---------------------------------------------------------------------------

def test_read_scopes_exclude_send_and_send_scope_lives_only_on_the_send_helper() -> None:
    assert "ChannelMessage.Send" not in teams.TEAMS_READ_SCOPES
    assert set(teams.TEAMS_READ_SCOPES) == {
        "ChannelMessage.Read.All", "Team.ReadBasic.All"}
    # Both connector surfaces present read scopes only.
    assert teams.FixtureTeamsConnector.scopes == teams.TEAMS_READ_SCOPES
    assert teams.ComposioTeamsConnector.scopes == teams.TEAMS_READ_SCOPES
    assert "ChannelMessage.Send" not in teams.FixtureTeamsConnector.scopes
    assert "ChannelMessage.Send" not in teams.ComposioTeamsConnector.scopes
    # The send permission is declared once, for the approved-dispatch helper.
    assert teams.TEAMS_SEND_SCOPES == ("ChannelMessage.Send",)
    assert teams.ComposioTeamsConnector.send_scopes == teams.TEAMS_SEND_SCOPES
    source = Path(teams.__file__).read_text(encoding="utf-8")
    assert source.count("ChannelMessage.Send") == 1


def test_teams_health_reports_read_scopes_only(school) -> None:
    _connect_teams(school, "T-A")
    payload = teams.health(school, "T-A")
    assert payload["scopes"] == list(teams.TEAMS_READ_SCOPES)
    assert "ChannelMessage.Send" not in payload["scopes"]


def test_account_store_fallback_records_read_scopes_only() -> None:
    """constants fallback (teams not in connector_registry) mirrors the read surface."""
    from alan import constants

    assert constants.CONNECTOR_SCOPES["teams"] == teams.TEAMS_READ_SCOPES
    assert "ChannelMessage.Send" not in constants.CONNECTOR_SCOPES["teams"]
    assert connector_accounts._scopes_for("teams") == list(teams.TEAMS_READ_SCOPES)


def test_a_second_school_cannot_read_or_parse(school) -> None:
    _connect_teams(school, "T-A")
    other = _new_school("day17_other")
    main.API_KEYS[other] = "other-key"
    try:
        client = _client()
        headers = _session(client, "T-A", school=other)
        brief = client.get("/api/v1/plugin/teams/meeting-brief",
                           headers=headers).json()
        kinds = {row["kind"]: row for row in brief["evidence"]}
        assert kinds["channel"]["status"] == "BLOCKED"
        assert brief["event_count"] == 0
        # The notes parser is tenant-scoped: it never sees the other school's
        # rows, and it writes nothing anywhere.
        notes = client.post("/api/v1/plugin/teams/notes/preview",
                            json={"transcript": TRANSCRIPT},
                            headers=headers).json()
        assert notes["assignments_created"] == 0
        assert _approvals(other) == 0
        assert _outbox(other) == 0
    finally:
        main.API_KEYS.pop(other, None)
        _cleanup(other)
