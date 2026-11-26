"""Alan voice — push-to-talk seam with a deterministic offline fallback.

What Day 1 proves: the state machine (Idle → Listening → Thinking → Speaking →
Muted), a transcript that reaches the chat as text, and the rule that voice can
stage but never approve.  What Day 1 does **not** do: capture audio, hold a
WebRTC room, call a cloud STT/TTS provider, or store a recording.

The LiveKit/Pipecat stack is not configured in this environment, so the live
path is recorded ``BLOCKED`` with the exact env name, and the offline echo
backend keeps the workflow honest: no microphone, no network, no audio bytes,
deterministic transcript.  That is a deliberate Day 1 decision, not a silent
downgrade.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Protocol

import pii_guard

from . import constants

VOICE_CAN_APPROVE = False
VOICE_RETAINS_AUDIO = False

OFFLINE_ECHO_PROVIDER = "offline-echo"
OFFLINE_ECHO_TRANSCRIPT = (
    "Synthetic push-to-talk transcript: summarize what needs my attention today."
)
#: The Day 19 fixture STT transcript.  It is a real sentence sent through the
#: real chat spine; only the audio→text step is synthetic because no
#: faster-whisper/LiveKit endpoint exists in this environment.
FIXTURE_TRANSCRIPT = "How many students are in Grade 8?"
FIXTURE_TRANSCRIPTS: dict[str, str] = {
    "push_to_talk": FIXTURE_TRANSCRIPT,
    "hands_free": "How many students are in Grade 9?",
    "call_assist": "What does the attendance policy say about a third absence?",
}

#: Day 21 Arabic fixture STT.  These are exact phrases the deterministic
#: offline router already supports (``alan.concierge``):
#:
#: * "كم عدد الطلاب في الصف ٩؟"  → roster.query, grade 9
#: * "كم عدد الطلاب في الصف ١٠؟" → roster.query, grade 10
#: * "ما هي سياسة الغياب المزمن؟" → policy.lookup, CHRONIC_ATTENDANCE
#:
#: Nothing is machine-translated: the question is Arabic, the answer keeps its
#: evidence contract, and a missing route is the typed Arabic refusal.
FIXTURE_TRANSCRIPTS_AR: dict[str, str] = {
    "push_to_talk": "كم عدد الطلاب في الصف ٩؟",
    "hands_free": "كم عدد الطلاب في الصف ١٠؟",
    "call_assist": "ما هي سياسة الغياب المزمن؟",
}


def normalize_locale(locale: object) -> str:
    """Collapse a locale tag (``ar``, ``ar-AE``) onto the supported set.

    An unknown locale falls back to English; the closed set lives in
    :data:`alan.constants.VOICE_LOCALES`.  No locale changes a school fact.
    """
    value = str(locale or "").strip().lower().replace("_", "-")
    return "ar" if value.split("-", 1)[0] == "ar" else "en"


def fixture_transcript(mode: str = "push_to_talk", locale: str = "en") -> str:
    """The deterministic transcript for one mode and locale (audio ignored)."""
    table = (
        FIXTURE_TRANSCRIPTS_AR
        if normalize_locale(locale) == "ar"
        else FIXTURE_TRANSCRIPTS
    )
    return table.get(mode, table["push_to_talk"])


class VoiceError(ValueError):
    """An illegal state transition or an unavailable backend."""

    code = "VOICE_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


@dataclass(frozen=True)
class TranscriptTurn:
    role: str  # "user" | "assistant"
    text: str
    at: str


@dataclass(frozen=True)
class VoiceTurnResult:
    state: str
    transcript: str
    turns: tuple[TranscriptTurn, ...]
    provider: str
    states_visited: tuple[str, ...]


class VoiceBackend(Protocol):
    id: str
    def available(self) -> bool: ...
    def transcribe(self, audio: bytes, prompt: str = "") -> str: ...


class EchoVoiceBackend:
    """Deterministic offline backend: returns a synthetic transcript.

    It ignores the audio bytes on purpose. Nothing is captured, transmitted or
    retained, so the seam can be exercised in tests and in the offline demo.
    """

    id = OFFLINE_ECHO_PROVIDER

    def available(self) -> bool:
        return True

    def transcribe(self, audio: bytes, prompt: str = "") -> str:
        return prompt.strip() or OFFLINE_ECHO_TRANSCRIPT


class FixtureSTTBackend:
    """Day 19 STT fixture: a fixed sentence, no audio inspected or stored."""

    id = constants.VOICE_FIXTURE_PROVIDER

    def available(self) -> bool:
        return True

    def transcribe(self, audio: bytes, prompt: str = "") -> str:
        return prompt.strip() or FIXTURE_TRANSCRIPT


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PushToTalkSession:
    """The push-to-talk state machine.

    Transitions: IDLE --press--> LISTENING --release--> THINKING --transcribe-->
    SPEAKING --finish--> IDLE.  ``mute`` is reachable from any state and returns
    to IDLE on unmute.  ``cancel`` always returns to IDLE, which is also the
    barge-in path ("stop").
    """

    def __init__(
        self,
        school_id: str,
        *,
        provider: str = OFFLINE_ECHO_PROVIDER,
        backend: Optional[VoiceBackend] = None,
        mode: str = "push_to_talk",
    ):
        if mode not in constants.VOICE_MODES:
            raise VoiceError(f"unsupported voice mode: {mode!r}")
        self.school_id = school_id
        self.mode = mode
        self.provider = provider
        self.backend = backend or EchoVoiceBackend()
        self._state = "IDLE"
        self._turns: list[TranscriptTurn] = []
        self._visited: list[str] = ["IDLE"]

    # -- state --------------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    @property
    def turns(self) -> tuple[TranscriptTurn, ...]:
        return tuple(self._turns)

    @property
    def states_visited(self) -> tuple[str, ...]:
        return tuple(self._visited)

    def _move(self, state: str) -> str:
        if state not in constants.VOICE_STATES:
            raise VoiceError(f"unknown voice state: {state!r}")
        self._state = state
        self._visited.append(state)
        return state

    # -- controls -----------------------------------------------------------
    def press(self) -> str:
        if self._state == "MUTED":
            raise VoiceError("the microphone is muted; unmute before talking")
        if self._state not in ("IDLE", "SPEAKING"):
            raise VoiceError(f"cannot start listening from {self._state}")
        return self._move("LISTENING")

    def release(self) -> str:
        if self._state != "LISTENING":
            raise VoiceError(f"not listening (state={self._state})")
        return self._move("THINKING")

    def transcribe(self, audio: bytes = b"", prompt: str = "") -> VoiceTurnResult:
        if self._state != "THINKING":
            raise VoiceError(f"transcribe requires THINKING (state={self._state})")
        text = self.backend.transcribe(audio, prompt).strip()
        if not text:
            raise VoiceError("empty transcript; nothing to send to chat")
        self._turns.append(TranscriptTurn(role="user", text=text, at=_now()))
        self._move("SPEAKING")
        return VoiceTurnResult(
            state=self._state,
            transcript=text,
            turns=self.turns,
            provider=self.backend.id,
            states_visited=self.states_visited,
        )

    def finish_speaking(self, reply: str = "") -> str:
        if self._state != "SPEAKING":
            raise VoiceError(f"not speaking (state={self._state})")
        if reply:
            self._turns.append(TranscriptTurn(role="assistant", text=reply, at=_now()))
        return self._move("IDLE")

    def mute(self) -> str:
        return self._move("MUTED")

    def unmute(self) -> str:
        if self._state != "MUTED":
            raise VoiceError(f"not muted (state={self._state})")
        return self._move("IDLE")

    def cancel(self) -> str:
        """Barge-in / "stop": drop out of any state back to IDLE."""
        return self._move("IDLE")

    # -- contract -----------------------------------------------------------
    def as_record(self, voice_id: str = "voice-spike") -> dict[str, Any]:
        """Shape persisted to ``voice_sessions``: transcript + consent, no audio."""
        return {
            "voice_id": voice_id,
            "school_id": self.school_id,
            "mode": self.mode,
            "provider": self.provider,
            "status": "ENDED" if self._state == "IDLE" else "ACTIVE",
            "transcript": [
                {"role": turn.role, "text": turn.text, "at": turn.at}
                for turn in self._turns
            ],
            "consent": {
                "explicit": True,
                "audio_retained": VOICE_RETAINS_AUDIO,
                "can_approve": VOICE_CAN_APPROVE,
            },
        }


def voice_stack_status() -> dict[str, Any]:
    """What this build can prove, and the exact input the live stack needs.

    The fixture STT and the browser TTS are the supported offline path.  A
    self-hosted deployment turns ``stt.status`` to ``READY`` only when both the
    LiveKit/Pipecat endpoint *and* the faster-whisper model are configured; no
    cloud voice key is read.  TTS stays a browser fallback until a Piper voice
    is configured, and the status names that env var.
    """
    live = livekit_probe()
    stt_model = os.environ.get(constants.VOICE_STT_MODEL_ENV, "").strip()
    tts_voice = os.environ.get(constants.VOICE_TTS_VOICE_ENV, "").strip()
    wake_model = os.environ.get(constants.VOICE_WAKE_MODEL_ENV, "").strip()
    stt_ready = live["status"] == "AVAILABLE" and bool(stt_model)
    hands_ready = stt_ready and bool(wake_model)
    return {
        "provider": constants.VOICE_FIXTURE_PROVIDER,
        "mode": "push_to_talk",
        "live_stack": live,
        "stt": {
            "provider": constants.VOICE_FIXTURE_PROVIDER,
            "status": "READY" if stt_ready else "FIXTURE",
            "audio_stored": False,
            "missing_input": None if stt_ready else (
                f"{constants.VOICE_LOCAL_STACK_ENV} and "
                f"{constants.VOICE_STT_MODEL_ENV}"),
        },
        "tts": {
            "provider": constants.VOICE_TTS_FALLBACK,
            "status": "READY" if tts_voice else "BROWSER_FALLBACK",
            "audio_stored": False,
            "missing_input": None if tts_voice else constants.VOICE_TTS_VOICE_ENV,
        },
        "modes": {
            "push_to_talk": {
                "status": "READY",
                "speaks_by_default": True,
                "recording": False,
                "missing_input": None,
            },
            "hands_free": {
                "status": "READY" if hands_ready else "FIXTURE",
                # Hands-free never listens until the user starts it.
                "starts_on_explicit_action": True,
                "speaks_by_default": True,
                "recording": False,
                "missing_input": None if hands_ready else (
                    f"{constants.VOICE_LOCAL_STACK_ENV}, "
                    f"{constants.VOICE_STT_MODEL_ENV} and "
                    f"{constants.VOICE_WAKE_MODEL_ENV}"),
            },
            "call_assist": {
                "status": "READY" if stt_ready else "FIXTURE",
                "speaks_by_default": False,
                "recording": False,
                "explicit_consent": True,
                "missing_input": None if stt_ready else (
                    f"{constants.VOICE_LOCAL_STACK_ENV} and "
                    f"{constants.VOICE_STT_MODEL_ENV}"),
            },
        },
        "consent_version": constants.VOICE_CONSENT_VERSION,
        "consent_required": True,
        "audio_retained": False,
        "can_approve": False,
        "text_fallback": True,
        "locales": list(constants.VOICE_LOCALES),
        "rtl_locales": ["ar"],
        "max_audio_bytes": constants.VOICE_MAX_AUDIO_BYTES,
        "max_turns": constants.VOICE_MAX_TURNS,
    }


def consent_record(consent: Any, mode: str = "push_to_talk") -> dict[str, Any]:
    """Validate the first-use consent and return the stored record.

    Transcription must be explicitly true.  Call assist needs its own
    ``call_assist: true`` acknowledgement because it transcribes a call the
    other party may not know is being assisted.  Recording is refused in this
    build: no audio is retained by default, so accepting a recording request
    would be a lie.
    """
    if not isinstance(consent, dict) or consent.get("transcription") is not True:
        raise VoiceError("voice consent is required", code="VOICE_CONSENT_REQUIRED")
    if consent.get("recording"):
        raise VoiceError("recording is not supported in this build",
                         code="RECORDING_NOT_SUPPORTED")
    if mode == "call_assist" and consent.get("call_assist") is not True:
        raise VoiceError("call-assist consent is required",
                         code="CALL_ASSIST_CONSENT_REQUIRED")
    return {
        "explicit": True,
        "transcription": True,
        "call_assist": mode == "call_assist",
        "recording": False,
        "audio_retained": False,
        "mode": mode,
        "version": constants.VOICE_CONSENT_VERSION,
        "at": _now(),
    }


#: UAE landlines (e.g. ``04 123 4567``) are missing from the shared PII guard,
#: which was built for the parent-broadcast identifiers.  Voice transcripts can
#: contain them, so the voice scrubber adds the landline locally instead of
#: changing the behaviour of every other service.  A mobile is caught by
#: :mod:`pii_guard` first; the negative lookarounds keep ordinary numbers and
#: dates intact.
_LANDLINE_RE = re.compile(r"(?<!\d)0[2-9][\s\-]?\d{3}[\s\-]?\d{4}(?!\d)")


def scrub_transcript(text: str) -> tuple[str, int]:
    """Remove hard identifiers before a transcript is stored or spoken."""
    sanitized, count = pii_guard.redact_free_text(str(text or ""))
    sanitized, landlines = _LANDLINE_RE.subn("[REDACTED_PHONE]", sanitized)
    return sanitized, count + landlines


def speakable_reply(text: str, *, max_sentences: int = 3,
                    max_chars: int = 400) -> dict[str, Any]:
    """A short, PII-safe spoken form of an answer (1–3 sentences).

    Voice never reads a parent phone, EID or e-mail aloud; it also never reads
    a full record.  The text is redacted first, then trimmed to the sentence
    budget and the character cap.
    """
    redacted, count = scrub_transcript(str(text or ""))
    plain = re.sub(r"[*_`#>|]+", " ", redacted)
    plain = re.sub(r"\s+", " ", plain).strip()
    if not plain:
        return {"text": "", "redactions": count, "sentences": 0}
    # Arabic question/full stops are sentence boundaries too; otherwise an
    # Arabic answer could exceed the 1–3 sentence spoken budget.
    parts = re.split(r"(?<=[.!?؟۔])\s+", plain)
    kept = [part.strip() for part in parts if part.strip()][:max_sentences]
    spoken = " ".join(kept)
    if len(spoken) > max_chars:
        spoken = spoken[:max_chars].rsplit(" ", 1)[0] + "…"
    return {"text": spoken, "redactions": count, "sentences": len(kept)}


def livekit_probe() -> dict[str, Any]:
    """Report whether the self-hosted voice stack is reachable.

    No cloud key is read.  A missing endpoint is ``BLOCKED``, and the offline
    echo backend stays the supported Day 1 path.
    """
    url = os.environ.get(constants.VOICE_LOCAL_STACK_ENV, "").strip()
    if url:
        return {
            "provider": "livekit+pipecat",
            "status": "AVAILABLE",
            "env": constants.VOICE_LOCAL_STACK_ENV,
            "url_configured": True,
            "audio_retained": VOICE_RETAINS_AUDIO,
            "can_approve": VOICE_CAN_APPROVE,
        }
    return {
        "provider": "livekit+pipecat",
        "status": "BLOCKED",
        "env": constants.VOICE_LOCAL_STACK_ENV,
        "url_configured": False,
        "blocked_reason": (
            "no LiveKit/Pipecat endpoint configured "
            f"({constants.VOICE_LOCAL_STACK_ENV})"
        ),
        "fallback": OFFLINE_ECHO_PROVIDER,
        "audio_retained": VOICE_RETAINS_AUDIO,
        "can_approve": VOICE_CAN_APPROVE,
    }


def push_to_talk_round_trip(
    school_id: str = "default",
    *,
    prompt: str = "",
    reply: str = "",
) -> dict[str, Any]:
    """One full offline cycle: press → release → transcript → speak → idle."""
    session = PushToTalkSession(school_id)
    session.press()
    session.release()
    turn = session.transcribe(prompt=prompt)
    session.finish_speaking(reply)
    return {
        "status": "OK",
        "provider": turn.provider,
        "transcript": turn.transcript,
        "states_visited": list(turn.states_visited) + ["IDLE"],
        "live_stack": livekit_probe(),
        "voice_can_approve": VOICE_CAN_APPROVE,
        "audio_retained": VOICE_RETAINS_AUDIO,
    }


__all__ = [
    "EchoVoiceBackend",
    "FIXTURE_TRANSCRIPT",
    "FIXTURE_TRANSCRIPTS",
    "FIXTURE_TRANSCRIPTS_AR",
    "FixtureSTTBackend",
    "OFFLINE_ECHO_PROVIDER",
    "PushToTalkSession",
    "TranscriptTurn",
    "VOICE_CAN_APPROVE",
    "VOICE_RETAINS_AUDIO",
    "VoiceBackend",
    "VoiceError",
    "VoiceTurnResult",
    "consent_record",
    "fixture_transcript",
    "livekit_probe",
    "normalize_locale",
    "push_to_talk_round_trip",
    "scrub_transcript",
    "speakable_reply",
    "voice_stack_status",
]
