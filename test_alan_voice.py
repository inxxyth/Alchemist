"""ALAN-1 Day 1 — voice seam: state machine, offline transcript, no approval.

The live voice stack is not configured, so these tests pin the fallback and the
rules that must survive it: no audio retention, no microphone access, and no
approval path from voice.
"""

from __future__ import annotations

from alan import voice


def _session() -> voice.PushToTalkSession:
    return voice.PushToTalkSession("default")


def test_round_trip_visits_every_state_in_order() -> None:
    session = _session()
    assert session.state == "IDLE"
    session.press()
    assert session.state == "LISTENING"
    session.release()
    assert session.state == "THINKING"
    turn = session.transcribe(prompt="Synthetic voice question.")
    assert session.state == "SPEAKING"
    assert turn.transcript == "Synthetic voice question."
    assert turn.provider == voice.OFFLINE_ECHO_PROVIDER
    session.finish_speaking("Synthetic short answer.")
    assert session.state == "IDLE"
    assert session.states_visited == (
        "IDLE", "LISTENING", "THINKING", "SPEAKING", "IDLE",
    )
    assert [t.role for t in session.turns] == ["user", "assistant"]


def test_illegal_transitions_are_refused() -> None:
    session = _session()
    try:
        session.release()
    except voice.VoiceError:
        pass
    else:  # pragma: no cover - the refusal is the assertion
        raise AssertionError("release without listening must fail")

    session.press()
    try:
        session.transcribe()
    except voice.VoiceError:
        pass
    else:  # pragma: no cover
        raise AssertionError("transcribe before THINKING must fail")


def test_mute_blocks_listening_and_unmute_recovers() -> None:
    session = _session()
    session.mute()
    assert session.state == "MUTED"
    try:
        session.press()
    except voice.VoiceError:
        pass
    else:  # pragma: no cover
        raise AssertionError("press while muted must fail")
    session.unmute()
    assert session.state == "IDLE"
    session.press()
    assert session.state == "LISTENING"


def test_cancel_is_the_barge_in_path() -> None:
    session = _session()
    session.press()
    session.release()
    session.transcribe()
    assert session.state == "SPEAKING"
    assert session.cancel() == "IDLE"


def test_empty_transcript_is_refused() -> None:
    class SilentBackend:
        id = "silent"

        def available(self) -> bool:
            return True

        def transcribe(self, audio: bytes, prompt: str = "") -> str:
            return "   "

    session = voice.PushToTalkSession("default", backend=SilentBackend())
    session.press()
    session.release()
    try:
        session.transcribe()
    except voice.VoiceError:
        pass
    else:  # pragma: no cover - the refusal is the assertion
        raise AssertionError("an empty transcript must not reach chat")


def test_record_stores_transcript_and_consent_but_no_audio() -> None:
    session = _session()
    session.press()
    session.release()
    session.transcribe(prompt="Synthetic voice question.")
    session.finish_speaking()
    record = session.as_record()
    assert record["school_id"] == "default"
    assert record["mode"] == "push_to_talk"
    assert record["status"] == "ENDED"
    assert record["consent"] == {
        "explicit": True,
        "audio_retained": False,
        "can_approve": False,
    }
    assert record["transcript"][0]["role"] == "user"
    assert "audio" not in record


def test_voice_can_never_approve() -> None:
    assert voice.VOICE_CAN_APPROVE is False
    for name in dir(voice):
        if name.startswith("_"):
            continue
        if not callable(getattr(voice, name)):
            continue
        lowered = name.lower()
        assert "approve" not in lowered, f"voice exposes an approval path: {name}"
        assert not lowered.startswith("stage"), f"voice exposes staging: {name}"


def test_voice_module_has_no_send_or_approval_path() -> None:
    """A name scan is weak; check the source for transports and stage calls."""
    from pathlib import Path

    source = Path(voice.__file__).read_text(encoding="utf-8")
    for forbidden in (
        "mail_transport", "messaging.", "action_outbox", "approval_store",
        "HOST_ADAPTER", "deliver(", "def send", "def approve", "def stage",
    ):
        assert forbidden not in source, f"alan/voice.py references {forbidden!r}"


def test_offline_round_trip_is_deterministic() -> None:
    first = voice.push_to_talk_round_trip(prompt="Synthetic repeated question.")
    second = voice.push_to_talk_round_trip(prompt="Synthetic repeated question.")
    assert first["transcript"] == second["transcript"]
    assert first["states_visited"] == [
        "IDLE", "LISTENING", "THINKING", "SPEAKING", "IDLE",
    ]
    assert first["voice_can_approve"] is False
    assert first["audio_retained"] is False


def test_live_stack_is_blocked_without_an_endpoint(monkeypatch) -> None:
    monkeypatch.delenv("MSOE_VOICE_LIVEKIT_URL", raising=False)
    probe = voice.livekit_probe()
    assert probe["status"] == "BLOCKED"
    assert "MSOE_VOICE_LIVEKIT_URL" in probe["blocked_reason"]
    assert probe["fallback"] == voice.OFFLINE_ECHO_PROVIDER

    monkeypatch.setenv("MSOE_VOICE_LIVEKIT_URL", "ws://127.0.0.1:7880")
    assert voice.livekit_probe()["status"] == "AVAILABLE"


def test_unknown_mode_and_state_are_refused() -> None:
    try:
        voice.PushToTalkSession("default", mode="telepathy")
    except voice.VoiceError:
        pass
    else:  # pragma: no cover
        raise AssertionError("unknown mode must be refused")


# ---------------------------------------------------------------------------
# Day 19 — fixture STT, consent, PII-safe speech
# ---------------------------------------------------------------------------

def test_fixture_stt_returns_the_day19_transcript_and_ignores_audio() -> None:
    backend = voice.FixtureSTTBackend()
    assert backend.id == "fixture-stt"
    assert backend.transcribe(b"RIFF") == voice.FIXTURE_TRANSCRIPT
    assert backend.transcribe(b"RIFF", prompt="Typed fallback.") == "Typed fallback."


def test_each_voice_mode_has_its_own_fixture_transcript() -> None:
    assert voice.fixture_transcript("push_to_talk") == (
        "How many students are in Grade 8?")
    assert voice.fixture_transcript("hands_free") == (
        "How many students are in Grade 9?")
    assert voice.fixture_transcript("call_assist") == (
        "What does the attendance policy say about a third absence?")
    assert voice.fixture_transcript("unknown") == voice.FIXTURE_TRANSCRIPT


def test_voice_status_names_the_exact_missing_input(monkeypatch) -> None:
    for name in (
        "MSOE_VOICE_LIVEKIT_URL",
        "MSOE_VOICE_STT_MODEL",
        "MSOE_VOICE_TTS_VOICE",
    ):
        monkeypatch.delenv(name, raising=False)
    status = voice.voice_stack_status()
    assert status["stt"]["status"] == "FIXTURE"
    assert "MSOE_VOICE_LIVEKIT_URL" in status["stt"]["missing_input"]
    assert "MSOE_VOICE_STT_MODEL" in status["stt"]["missing_input"]
    assert status["tts"]["status"] == "BROWSER_FALLBACK"
    assert status["tts"]["missing_input"] == "MSOE_VOICE_TTS_VOICE"
    assert status["audio_retained"] is False
    assert status["can_approve"] is False
    assert status["text_fallback"] is True
    assert status["modes"]["hands_free"]["status"] == "FIXTURE"
    assert "MSOE_VOICE_WAKE_MODEL" in status["modes"]["hands_free"]["missing_input"]
    assert status["modes"]["hands_free"]["starts_on_explicit_action"] is True
    assert status["modes"]["call_assist"]["status"] == "FIXTURE"
    assert status["modes"]["call_assist"]["speaks_by_default"] is False
    assert status["modes"]["call_assist"]["explicit_consent"] is True

    monkeypatch.setenv("MSOE_VOICE_LIVEKIT_URL", "ws://127.0.0.1:7880")
    monkeypatch.setenv("MSOE_VOICE_STT_MODEL", "faster-whisper-small")
    monkeypatch.setenv("MSOE_VOICE_TTS_VOICE", "piper-en-gb")
    monkeypatch.setenv("MSOE_VOICE_WAKE_MODEL", "hey-alan-v1")
    ready = voice.voice_stack_status()
    assert ready["stt"]["status"] == "READY"
    assert ready["tts"]["status"] == "READY"
    assert ready["stt"]["missing_input"] is None
    assert ready["tts"]["missing_input"] is None
    assert ready["modes"]["hands_free"]["status"] == "READY"
    assert ready["modes"]["hands_free"]["missing_input"] is None
    assert ready["modes"]["call_assist"]["status"] == "READY"


def test_consent_must_be_explicit_and_recording_is_refused() -> None:
    try:
        voice.consent_record({})
    except voice.VoiceError as exc:
        assert exc.code == "VOICE_CONSENT_REQUIRED"
    else:  # pragma: no cover
        raise AssertionError("missing consent must be refused")
    try:
        voice.consent_record({"transcription": True, "recording": True})
    except voice.VoiceError as exc:
        assert exc.code == "RECORDING_NOT_SUPPORTED"
    else:  # pragma: no cover
        raise AssertionError("recording must be refused")
    record = voice.consent_record({"transcription": True})
    assert record["explicit"] is True
    assert record["recording"] is False
    assert record["audio_retained"] is False
    assert record["call_assist"] is False
    assert record["version"] == "2026-11-23"

    try:
        voice.consent_record({"transcription": True}, "call_assist")
    except voice.VoiceError as exc:
        assert exc.code == "CALL_ASSIST_CONSENT_REQUIRED"
    else:  # pragma: no cover
        raise AssertionError("call-assist consent must be explicit")
    call = voice.consent_record(
        {"transcription": True, "call_assist": True}, "call_assist")
    assert call["call_assist"] is True
    assert call["recording"] is False
    assert call["mode"] == "call_assist"


def test_transcript_scrub_removes_hard_identifiers() -> None:
    text, count = voice.scrub_transcript(
        "Call 0501234567 or parent@example.test, EID 784-1990-1234567-1."
    )
    assert count >= 3
    assert "0501234567" not in text
    assert "parent@example.test" not in text
    assert "784-1990-1234567-1" not in text


def test_speakable_reply_is_short_and_pii_safe() -> None:
    spoken = voice.speakable_reply(
        "**Answer** Call 0501234567. First detail. Second detail. Third detail.",
    )
    assert spoken["text"].startswith("Answer")
    assert "0501234567" not in spoken["text"]
    assert spoken["text"].count(".") <= 3
    assert spoken["redactions"] >= 1
    long = voice.speakable_reply("word " * 200, max_chars=40)
    assert len(long["text"]) <= 41
    assert voice.speakable_reply("")["text"] == ""


# ---------------------------------------------------------------------------
# Day 21 — barge-in, mute, Arabic fixture and the voice-local PII scrub
# ---------------------------------------------------------------------------

import pytest

from alan import concierge


@pytest.mark.parametrize("mode", ["push_to_talk", "hands_free", "call_assist"])
def test_stop_during_speaking_returns_to_idle_in_every_mode(mode) -> None:
    session = voice.PushToTalkSession("default", mode=mode)
    session.press()
    session.release()
    session.transcribe(prompt="Synthetic question.")
    assert session.state == "SPEAKING"
    assert session.cancel() == "IDLE"
    assert session.state == "IDLE"
    assert session.states_visited[-1] == "IDLE"
    assert session.state != "SPEAKING"


@pytest.mark.parametrize("mode", ["push_to_talk", "hands_free", "call_assist"])
def test_mute_during_thinking_cancels_the_turn_and_unmute_is_idle(mode) -> None:
    session = voice.PushToTalkSession("default", mode=mode)
    session.press()
    session.release()
    assert session.state == "THINKING"
    assert session.mute() == "MUTED"
    assert session.state == "MUTED"
    with pytest.raises(voice.VoiceError):
        session.press()
    assert session.unmute() == "IDLE"
    assert session.state == "IDLE"


@pytest.mark.parametrize("mode", ["push_to_talk", "hands_free", "call_assist"])
def test_mute_during_speaking_drops_the_speaking_state(mode) -> None:
    session = voice.PushToTalkSession("default", mode=mode)
    session.press()
    session.release()
    session.transcribe(prompt="Synthetic question.")
    assert session.state == "SPEAKING"
    assert session.mute() == "MUTED"
    assert session.state == "MUTED"
    assert session.unmute() == "IDLE"


def test_arabic_fixture_uses_the_supported_offline_router() -> None:
    push = voice.fixture_transcript("push_to_talk", "ar")
    assert concierge.has_arabic(push)
    routed = concierge.route(push)
    assert routed.intent == "roster"
    assert [step.tool for step in routed.steps] == ["roster.query"]
    assert routed.steps[0].args["grades"] == [9]

    hands = voice.fixture_transcript("hands_free", "ar")
    hands_route = concierge.route(hands)
    assert hands_route.intent == "roster"
    assert hands_route.steps[0].args["grades"] == [10]

    call = voice.fixture_transcript("call_assist", "ar")
    call_route = concierge.route(call)
    assert call_route.steps[0].tool == "policy.lookup"
    assert call_route.steps[0].args["risk_type"] == "CHRONIC_ATTENDANCE"

    # The English fixture is unchanged.
    assert voice.fixture_transcript("push_to_talk") == voice.FIXTURE_TRANSCRIPT
    assert voice.fixture_transcript("push_to_talk", "en") == (
        "How many students are in Grade 8?")


def test_locale_normalisation_is_a_closed_set() -> None:
    assert voice.normalize_locale("ar") == "ar"
    assert voice.normalize_locale("ar-AE") == "ar"
    assert voice.normalize_locale("AR_ae") == "ar"
    assert voice.normalize_locale("en-GB") == "en"
    assert voice.normalize_locale("fr") == "en"
    assert voice.normalize_locale("") == "en"
    assert voice.normalize_locale(None) == "en"


def test_arabic_transcript_scrub_removes_hard_identifiers_and_landline() -> None:
    text = (
        "اتصل على 0501234567 أو 04 123 4567، "
        "البريد parent@example.test، الهوية 784-1990-1234567-1."
    )
    clean, count = voice.scrub_transcript(text)
    assert count >= 4
    for secret in ("0501234567", "04 123 4567", "parent@example.test",
                   "784-1990-1234567-1"):
        assert secret not in clean
    assert "[REDACTED_PHONE]" in clean
    assert "[REDACTED_EMAIL]" in clean
    assert "[REDACTED_EID]" in clean


def test_voice_scrub_keeps_ordinary_school_numbers() -> None:
    text = "الصف ٩ فيه ١٢ طالبًا في 2026."
    clean, count = voice.scrub_transcript(text)
    assert count == 0
    assert clean == text


def test_speakable_reply_handles_arabic_sentences_and_landlines() -> None:
    spoken = voice.speakable_reply(
        "الجملة الأولى؟ الجملة الثانية. الجملة الثالثة. الجملة الرابعة.")
    assert spoken["sentences"] == 3
    assert "الرابعة" not in spoken["text"]
    assert spoken["text"].endswith("الجملة الثالثة.")

    with_phone = voice.speakable_reply("اتصل على 04 123 4567.")
    assert "04 123 4567" not in with_phone["text"]
    assert with_phone["redactions"] >= 1


def test_status_declares_the_supported_voice_locales() -> None:
    status = voice.voice_stack_status()
    assert status["locales"] == ["en", "ar"]
    assert status["rtl_locales"] == ["ar"]
