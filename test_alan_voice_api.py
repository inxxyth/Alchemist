"""ALAN-1 Day 19 — push-to-talk voice API: consent, turn, end, no approval.

The gate this file pins:

* the status endpoint is honest: fixture STT, browser TTS fallback, and the
  exact missing input for the self-hosted stack;
* consent is explicit; recording is refused; no audio is stored;
* one push-to-talk turn returns the fixture transcript and stores it on the
  session, with the hard identifiers redacted;
* the text fallback uses the supplied transcript;
* a session belongs to one person in one tenant;
* there is no approval, outbox, send or recording route.

Every person and school here is synthetic.
``MSOE_LLM_EXTERNAL=off`` throughout.
"""

from __future__ import annotations

import base64
import json
import os
import time
import uuid

os.environ.setdefault("MSOE_LLM_EXTERNAL", "off")
os.environ.setdefault("MSOE_DATA_REGION", "uae-north")

import psycopg2
import pytest
from fastapi.testclient import TestClient

import auth_gibbon
import main
import security
from alan import constants
from alan.ddl import ALAN_DDL, PG_CONFIG

SECRET_ENV = main.HOST_CONFIG.launch_secret_env
TEST_SECRET = "day19-voice-secret-0123456789abcdef"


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
            cur.execute("DELETE FROM voice_sessions WHERE school_id = %s", (school_id,))
            cur.execute("DELETE FROM audit_log WHERE school_id = %s", (school_id,))
            cur.execute("DELETE FROM approval_actions WHERE school_id = %s", (school_id,))
            cur.execute("DELETE FROM chat_threads WHERE school_id = %s", (school_id,))
        conn.commit()
    finally:
        conn.close()


def _count(table: str, school_id: str) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table} WHERE school_id = %s",
                        (school_id,))
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _outbox_count() -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM action_outbox")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _audit(action: str, outcome: str, limit: int = 10) -> list[dict]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT school_id, actor, detail FROM audit_log "
                "WHERE action = %s AND outcome = %s ORDER BY id DESC LIMIT %s",
                (action, outcome, limit),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [{"school_id": row[0], "actor": row[1], "detail": row[2]} for row in rows]


def _token(role: str, school: str, person: str) -> str:
    return auth_gibbon.sign_payload({
        "typ": "assertion",
        "person_id": person,
        "role": role,
        "school_id": school,
        "ts": int(time.time()),
        "nonce": uuid.uuid4().hex,
    }, TEST_SECRET)


def _session(client: TestClient, school: str, person: str | None = None,
             role: str = "Teacher") -> dict[str, str]:
    person = person or f"P-{uuid.uuid4().hex[:8]}"
    response = client.post("/api/v1/auth/launch", json={
        "assertion": _token(role, school, person)})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _start(client: TestClient, headers: dict[str, str], **extra):
    body = {"mode": "push_to_talk", "consent": {"transcription": True}, **extra}
    return client.post("/api/v1/plugin/voice/sessions", headers=headers, json=body)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, TEST_SECRET)
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "off")
    for name in (
        "MSOE_VOICE_LIVEKIT_URL",
        "MSOE_VOICE_STT_MODEL",
        "MSOE_VOICE_TTS_VOICE",
    ):
        monkeypatch.delenv(name, raising=False)
    security.rate_limiter.reset()
    auth_gibbon.reset_replay_cache()
    yield


@pytest.fixture()
def school():
    school_id = f"day19_{uuid.uuid4().hex[:10]}"
    _apply_schema()
    yield school_id
    _cleanup(school_id)


@pytest.fixture()
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def test_status_is_honest_about_fixture_stt_and_browser_tts(client, school):
    headers = _session(client, school)
    response = client.get("/api/v1/plugin/voice/status", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stt"]["status"] == "FIXTURE"
    assert "MSOE_VOICE_LIVEKIT_URL" in body["stt"]["missing_input"]
    assert "MSOE_VOICE_STT_MODEL" in body["stt"]["missing_input"]
    assert body["tts"]["status"] == "BROWSER_FALLBACK"
    assert body["tts"]["missing_input"] == "MSOE_VOICE_TTS_VOICE"
    assert body["audio_retained"] is False
    assert body["can_approve"] is False
    assert body["text_fallback"] is True
    assert body["live_stack"]["status"] == "BLOCKED"
    assert body["modes"]["push_to_talk"]["status"] == "READY"
    assert body["modes"]["hands_free"]["status"] == "FIXTURE"
    assert "MSOE_VOICE_WAKE_MODEL" in body["modes"]["hands_free"]["missing_input"]
    assert body["modes"]["call_assist"]["speaks_by_default"] is False


def test_consent_is_required_and_recording_is_refused(client, school):
    headers = _session(client, school)
    missing = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={})
    assert missing.status_code == 403
    assert missing.json()["detail"]["code"] == "VOICE_CONSENT_REQUIRED"

    recording = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "consent": {"transcription": True, "recording": True}})
    assert recording.status_code == 403
    assert recording.json()["detail"]["code"] == "RECORDING_NOT_SUPPORTED"

    started = _start(client, headers)
    assert started.status_code == 201, started.text
    consent = started.json()["consent"]
    assert consent["explicit"] is True
    assert consent["recording"] is False
    assert consent["audio_retained"] is False
    assert consent["version"] == constants.VOICE_CONSENT_VERSION

    rows = _audit("POST /api/v1/plugin/voice/sessions", "voice_refused")
    assert any(row["detail"].get("code") == "VOICE_CONSENT_REQUIRED" for row in rows)


def test_one_push_to_talk_round_trip_stores_the_transcript_not_the_audio(
        client, school):
    headers = _session(client, school, person="P-voice-1")
    voice_id = _start(client, headers).json()["voice_id"]
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF" + b"\x00" * 64).decode()},
    )
    assert turn.status_code == 200, turn.text
    body = turn.json()
    assert body["transcript"] == "How many students are in Grade 8?"
    assert body["provider"] == "fixture-stt"
    assert body["audio_stored"] is False
    assert body["can_approve"] is False

    read = client.get(f"/api/v1/plugin/voice/sessions/{voice_id}", headers=headers)
    assert read.status_code == 200
    turns = read.json()["turns"]
    assert len(turns) == 1
    assert turns[0]["text"] == "How many students are in Grade 8?"
    assert turns[0]["audio_stored"] is False

    # No audio column exists on the table at all.
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'voice_sessions'")
            columns = {row[0] for row in cur.fetchall()}
    finally:
        conn.close()
    assert not any("audio" in name for name in columns)

    ended = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/end", headers=headers)
    assert ended.status_code == 200
    assert ended.json()["state"] == "ENDED"

    rows = _audit("POST /api/v1/plugin/voice/turns", "voice_turn")
    assert rows and rows[0]["school_id"] == school
    assert "How many" not in json.dumps(rows[0]["detail"])
    assert _count("approval_actions", school) == 0


def test_text_fallback_uses_the_supplied_transcript(client, school):
    headers = _session(client, school)
    voice_id = _start(client, headers).json()["voice_id"]
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": "Summarize Grade 8 attendance."},
    )
    assert turn.status_code == 200
    assert turn.json()["transcript"] == "Summarize Grade 8 attendance."


def test_empty_turn_and_oversized_audio_are_refused(client, school):
    headers = _session(client, school)
    voice_id = _start(client, headers).json()["voice_id"]
    empty = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers, json={})
    assert empty.status_code == 422
    assert empty.json()["detail"]["code"] == "VOICE_TRANSCRIPT_REQUIRED"

    oversized = base64.b64encode(
        b"\x00" * (constants.VOICE_MAX_AUDIO_BYTES + 1)).decode()
    big = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": oversized})
    assert big.status_code == 413
    assert big.json()["detail"]["code"] == "AUDIO_TOO_LARGE"


def test_pii_is_redacted_before_storage(client, school):
    headers = _session(client, school)
    voice_id = _start(client, headers).json()["voice_id"]
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": "Call 0501234567 or parent@example.test, "
                            "EID 784-1990-1234567-1."},
    )
    assert turn.status_code == 200
    body = turn.json()
    assert body["redactions"] >= 3
    assert "0501234567" not in body["transcript"]
    assert "parent@example.test" not in body["transcript"]
    assert "784-1990-1234567-1" not in body["transcript"]

    read = client.get(f"/api/v1/plugin/voice/sessions/{voice_id}", headers=headers)
    stored = json.dumps(read.json()["turns"])
    assert "0501234567" not in stored
    assert "parent@example.test" not in stored


def test_a_session_belongs_to_one_person_in_one_tenant(client, school):
    owner = _session(client, school, person="P-owner")
    other = _session(client, school, person="P-other")
    voice_id = _start(client, owner).json()["voice_id"]

    stolen = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=other,
        json={"transcript": "Read this."})
    assert stolen.status_code == 403
    assert stolen.json()["detail"]["code"] == "VOICE_SESSION_NOT_YOURS"

    other_school = f"day19_{uuid.uuid4().hex[:10]}"
    _apply_schema()
    try:
        foreign = _session(client, other_school, person="P-owner")
        missing = client.get(
            f"/api/v1/plugin/voice/sessions/{voice_id}", headers=foreign)
        assert missing.status_code == 404
    finally:
        _cleanup(other_school)

    rows = _audit("POST /api/v1/plugin/voice/sessions/{voice_id}/turns",
                  "voice_refused")
    assert any(row["detail"].get("code") == "VOICE_SESSION_NOT_YOURS"
               for row in rows)


def test_hands_free_needs_the_wake_word_and_phone_is_refused(client, school):
    headers = _session(client, school)
    refused = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "mode": "phone", "consent": {"transcription": True}})
    assert refused.status_code == 400
    assert refused.json()["detail"]["code"] == "VOICE_MODE_UNAVAILABLE"

    started = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "mode": "hands_free", "consent": {"transcription": True}})
    assert started.status_code == 201, started.text
    voice_id = started.json()["voice_id"]
    assert started.json()["speaks_by_default"] is True

    no_wake = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": "A question without a wake word."})
    assert no_wake.status_code == 400
    assert no_wake.json()["detail"]["code"] == "WAKE_WORD_REQUIRED"

    woken = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF").decode(),
              "wake_word": True})
    assert woken.status_code == 200, woken.text
    assert woken.json()["transcript"] == "How many students are in Grade 9?"
    assert woken.json()["mode"] == "hands_free"
    assert woken.json()["speak"] is True


def test_call_assist_needs_its_own_consent_and_never_speaks_by_default(
        client, school):
    headers = _session(client, school)
    missing = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "mode": "call_assist", "consent": {"transcription": True}})
    assert missing.status_code == 403
    assert missing.json()["detail"]["code"] == "CALL_ASSIST_CONSENT_REQUIRED"

    started = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "mode": "call_assist",
        "consent": {"transcription": True, "call_assist": True}})
    assert started.status_code == 201, started.text
    body = started.json()
    assert body["speaks_by_default"] is False
    assert body["consent"]["call_assist"] is True
    assert body["consent"]["recording"] is False
    voice_id = body["voice_id"]

    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF").decode()})
    assert turn.status_code == 200, turn.text
    payload = turn.json()
    assert payload["mode"] == "call_assist"
    assert payload["speak"] is False
    assert payload["suggestion"] is True
    assert payload["transcript"] == (
        "What does the attendance policy say about a third absence?")
    assert payload["audio_stored"] is False

    read = client.get(f"/api/v1/plugin/voice/sessions/{voice_id}", headers=headers)
    assert read.json()["mode"] == "call_assist"
    assert read.json()["speaks_by_default"] is False
    assert _count("approval_actions", school) == 0


def test_the_turn_limit_holds(client, school, monkeypatch):
    headers = _session(client, school)
    monkeypatch.setattr(constants, "VOICE_MAX_TURNS", 1)
    voice_id = _start(client, headers).json()["voice_id"]
    first = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": "First."})
    assert first.status_code == 200
    second = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": "Second."})
    assert second.status_code == 429
    assert second.json()["detail"]["code"] == "VOICE_TURN_LIMIT"


def test_a_foreign_conversation_is_refused(client, school):
    headers = _session(client, school, person="P-thread")
    thread_id = f"thr_{uuid.uuid4().hex[:10]}"
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO chat_threads (thread_id, school_id, created_by, title) "
                "VALUES (%s, %s, %s, %s)",
                (thread_id, school, "P-someone-else", "Foreign thread"),
            )
        conn.commit()
    finally:
        conn.close()
    refused = _start(client, headers, thread_id=thread_id)
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "THREAD_NOT_FOUND"


def test_voice_has_no_approval_send_or_recording_route(client, school):
    headers = _session(client, school)
    paths = [p for p in main.app.openapi()["paths"] if "/plugin/voice" in p]
    assert paths
    for path in paths:
        assert "approve" not in path
        assert "send" not in path
        assert "record" not in path
        assert "execute" not in path

    outbox_before = _outbox_count()
    voice_id = _start(client, headers).json()["voice_id"]
    client.post(f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
                json={"transcript": "Status only."})
    client.post(f"/api/v1/plugin/voice/sessions/{voice_id}/end", headers=headers)
    assert _count("approval_actions", school) == 0
    assert _outbox_count() == outbox_before
    assert os.environ["MSOE_LLM_EXTERNAL"] == "off"


# ---------------------------------------------------------------------------
# Day 21 — Arabic voice, offline parity and the voice-local PII scrub
# ---------------------------------------------------------------------------

from alan import voice as voice_service


def test_arabic_turn_uses_the_arabic_fixture_and_stores_locale(client, school):
    headers = _session(client, school, person="P-arabic")
    voice_id = _start(client, headers).json()["voice_id"]
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF").decode(), "locale": "ar"},
    )
    assert turn.status_code == 200, turn.text
    body = turn.json()
    assert body["transcript"] == voice_service.fixture_transcript(
        "push_to_talk", "ar")
    assert body["locale"] == "ar"
    assert body["rtl"] is True
    assert body["audio_stored"] is False
    assert body["can_approve"] is False

    read = client.get(f"/api/v1/plugin/voice/sessions/{voice_id}", headers=headers)
    stored = read.json()["turns"]
    assert len(stored) == 1
    assert stored[0]["locale"] == "ar"
    assert stored[0]["rtl"] is True
    assert stored[0]["text"] == body["transcript"]

    rows = _audit("POST /api/v1/plugin/voice/turns", "voice_turn")
    assert rows and rows[0]["detail"]["locale"] == "ar"
    assert "كم" not in json.dumps(rows[0]["detail"])
    assert _count("approval_actions", school) == 0


def test_arabic_turn_redacts_phone_eid_and_a_spaced_landline(client, school):
    headers = _session(client, school, person="P-arabic-pii")
    voice_id = _start(client, headers).json()["voice_id"]
    text = (
        "اتصل على 0501234567 أو 04 123 4567، "
        "البريد parent@example.test، الهوية 784-1990-1234567-1."
    )
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": text, "locale": "ar"},
    )
    assert turn.status_code == 200, turn.text
    payload = turn.json()
    assert payload["redactions"] >= 4
    for secret in ("0501234567", "04 123 4567", "parent@example.test",
                   "784-1990-1234567-1"):
        assert secret not in payload["transcript"]

    read = client.get(f"/api/v1/plugin/voice/sessions/{voice_id}", headers=headers)
    stored = json.dumps(read.json()["turns"])
    for secret in ("0501234567", "04 123 4567", "parent@example.test"):
        assert secret not in stored
    assert _count("approval_actions", school) == 0


def test_hands_free_arabic_turn_is_wake_word_gated(client, school):
    headers = _session(client, school, person="P-arabic-hf")
    started = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "mode": "hands_free", "consent": {"transcription": True}})
    assert started.status_code == 201, started.text
    voice_id = started.json()["voice_id"]

    no_wake = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"transcript": "بدون كلمة تنبيه", "locale": "ar"})
    assert no_wake.status_code == 400
    assert no_wake.json()["detail"]["code"] == "WAKE_WORD_REQUIRED"

    woken = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF").decode(),
              "wake_word": True, "locale": "ar-AE"})
    assert woken.status_code == 200, woken.text
    assert woken.json()["locale"] == "ar"
    assert woken.json()["transcript"] == voice_service.fixture_transcript(
        "hands_free", "ar")


def test_call_assist_arabic_turn_never_speaks_by_default(client, school):
    headers = _session(client, school, person="P-arabic-call")
    started = client.post("/api/v1/plugin/voice/sessions", headers=headers, json={
        "mode": "call_assist",
        "consent": {"transcription": True, "call_assist": True}})
    assert started.status_code == 201, started.text
    voice_id = started.json()["voice_id"]
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF").decode(), "locale": "ar"})
    assert turn.status_code == 200, turn.text
    assert turn.json()["transcript"] == voice_service.fixture_transcript(
        "call_assist", "ar")
    assert turn.json()["speak"] is False
    assert turn.json()["suggestion"] is True


def test_offline_voice_flow_is_complete_end_to_end(client, school):
    # The autouse fixture sets MSOE_LLM_EXTERNAL=off; this test proves the whole
    # voice path is the deterministic offline path, not a fake live provider.
    assert os.environ["MSOE_LLM_EXTERNAL"] == "off"
    headers = _session(client, school, person="P-offline-voice")
    status = client.get("/api/v1/plugin/voice/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["live_stack"]["status"] == "BLOCKED"
    assert status.json()["live_stack"]["env"] == "MSOE_VOICE_LIVEKIT_URL"
    assert status.json()["stt"]["status"] == "FIXTURE"
    assert status.json()["tts"]["status"] == "BROWSER_FALLBACK"

    outbox_before = _outbox_count()
    voice_id = _start(client, headers).json()["voice_id"]
    turn = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/turns", headers=headers,
        json={"audio_b64": base64.b64encode(b"RIFF").decode(), "locale": "ar"})
    assert turn.status_code == 200
    read = client.get(f"/api/v1/plugin/voice/sessions/{voice_id}", headers=headers)
    assert read.status_code == 200
    ended = client.post(
        f"/api/v1/plugin/voice/sessions/{voice_id}/end", headers=headers)
    assert ended.status_code == 200
    assert ended.json()["state"] == "ENDED"

    assert _count("approval_actions", school) == 0
    assert _outbox_count() == outbox_before
