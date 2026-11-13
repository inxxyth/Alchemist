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
