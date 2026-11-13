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
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Protocol

from . import constants

VOICE_CAN_APPROVE = False
VOICE_RETAINS_AUDIO = False

OFFLINE_ECHO_PROVIDER = "offline-echo"
OFFLINE_ECHO_TRANSCRIPT = (
    "Synthetic push-to-talk transcript: summarize what needs my attention today."
)


class VoiceError(ValueError):
    """An illegal state transition or an unavailable backend."""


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
    "OFFLINE_ECHO_PROVIDER",
    "PushToTalkSession",
    "TranscriptTurn",
    "VOICE_CAN_APPROVE",
    "VOICE_RETAINS_AUDIO",
    "VoiceBackend",
    "VoiceError",
    "VoiceTurnResult",
    "livekit_probe",
    "push_to_talk_round_trip",
]
