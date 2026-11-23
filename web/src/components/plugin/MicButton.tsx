// Push-to-talk control (ALAN-1 Day 19, CONNECTORS-VOICE §5.1).
//
// Hold to talk, release to send. The control owns the mic state machine:
// idle → listening → thinking → speaking → idle, with mute and barge-in.
// It never approves, sends or writes: the transcript is handed to the chat
// composer's send path, and the only side effects are one voice session row,
// one transcript turn and the ordinary chat message.
//
// The live LiveKit/Pipecat stack is not configured in this environment, so the
// turn sends a tiny synthetic clip to the fixture STT. No microphone is opened
// and no audio is stored. The note under the button names the missing input.

import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { ChatMessage } from "../../lib/chat";
import type { MessageKey } from "../../lib/branding";
import {
  VOICE_FIXTURE_AUDIO_B64,
  speak,
  stopSpeaking,
  type VoicePhase,
  type VoiceStatus,
} from "../../lib/voice";
import { useLocale } from "../LocaleProvider";

const PHASE_KEYS: Record<VoicePhase, MessageKey> = {
  idle: "micIdle",
  listening: "micListening",
  thinking: "micThinking",
  speaking: "micSpeaking",
  muted: "micMuted",
};

const RUN_ENDED = new Set(["REFUSED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED"]);

function messageOf(problem: unknown): string {
  if (problem instanceof ApiError) return problem.message;
  return problem instanceof Error ? problem.message : String(problem);
}

export interface MicButtonProps {
  threadId: string | null;
  runStatus: string | null;
  lastAnswer: ChatMessage | null;
  disabled?: boolean;
  onTranscript: (text: string) => Promise<void>;
  onStop: () => void;
}

export function MicButton({
  threadId,
  runStatus,
  lastAnswer,
  disabled = false,
  onTranscript,
  onStop,
}: MicButtonProps) {
  const { locale, t } = useLocale();
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  const [statusFailed, setStatusFailed] = useState(false);
  const [consentOpen, setConsentOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const phaseRef = useRef(phase);
  const pressing = useRef(false);
  const consent = useRef(false);
  const voiceId = useRef<string | null>(null);
  const starting = useRef(false);
  const speechStop = useRef<(() => void) | null>(null);
  const answerSeen = useRef<string | null>(null);
  const answerRef = useRef<ChatMessage | null>(lastAnswer);

  phaseRef.current = phase;
  answerRef.current = lastAnswer;

  useEffect(() => {
    let live = true;
    api
      .voiceStatus()
      .then((value) => {
        if (live) setStatus(value);
      })
      .catch(() => {
        if (live) setStatusFailed(true);
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(
    () => () => {
      speechStop.current?.();
      const id = voiceId.current;
      if (id) {
        void api.voiceEnd(id).catch(() => {
          /* A closed tab must not strand the UI. */
        });
      }
    },
    [],
  );

  // The assistant answer for this turn is spoken once it lands.
  useEffect(() => {
    if (phase !== "thinking") return;
    if (
      runStatus === "SUCCEEDED" &&
      lastAnswer?.content &&
      lastAnswer.message_id !== answerSeen.current
    ) {
      answerSeen.current = lastAnswer.message_id;
      setPhase("speaking");
      speechStop.current = speak(lastAnswer.content, locale, () => {
        speechStop.current = null;
        setPhase("idle");
      });
      return;
    }
    if (runStatus && RUN_ENDED.has(runStatus)) {
      setPhase("idle");
    }
  }, [phase, runStatus, lastAnswer, locale]);

  async function finishTurn(force = false) {
    const id = voiceId.current;
    if (!id) return;
    if (!force && phaseRef.current !== "listening") return;
    setPhase("thinking");
    setError(null);
    // Remember the previous answer so the effect never speaks a stale one.
    answerSeen.current = answerRef.current?.message_id ?? null;
    try {
      const turn = await api.voiceTurn(id, {
        audio_b64: VOICE_FIXTURE_AUDIO_B64,
      });
      await onTranscript(turn.transcript);
    } catch (problem) {
      setError(messageOf(problem));
      setPhase("idle");
    }
  }

  async function begin() {
    if (disabled) return;
    const current = phaseRef.current;
    if (current === "muted" || current === "listening") return;
    if (!consent.current) {
      setConsentOpen(true);
      return;
    }
    if (current === "speaking") {
      speechStop.current?.();
      speechStop.current = null;
    } else if (current === "thinking") {
      // Barge-in: "stop" cancels the run, then the user can speak again.
      onStop();
    }
    setError(null);
    try {
      if (!voiceId.current) {
        if (starting.current) return;
        starting.current = true;
        const session = await api.voiceStart(threadId);
        voiceId.current = session.voice_id;
        starting.current = false;
      }
      if (pressing.current) {
        setPhase("listening");
      } else {
        // The user released before the session existed; send this turn now.
        setPhase("listening");
        void finishTurn(true);
      }
    } catch (problem) {
      starting.current = false;
      setError(messageOf(problem));
      setPhase("idle");
    }
  }

  function press() {
    pressing.current = true;
    void begin();
  }

  function release() {
    pressing.current = false;
    void finishTurn();
  }

  function allow() {
    consent.current = true;
    setConsentOpen(false);
  }

  function toggleMute() {
    if (phaseRef.current === "muted") {
      setPhase("idle");
      return;
    }
    speechStop.current?.();
    speechStop.current = null;
    if (phaseRef.current === "thinking") onStop();
    setPhase("muted");
  }

  const label = t(PHASE_KEYS[phase]);
  const fixture = status?.stt.status === "FIXTURE";
  const missing = status?.stt.missing_input ?? "";

  return (
    <div className="alan-mic">
      {consentOpen ? (
        <div
          className="alan-voice-consent"
          role="dialog"
          aria-label={t("voiceConsentTitle")}
          data-testid="alan-voice-consent"
        >
          <strong>{t("voiceConsentTitle")}</strong>
          <p>{t("voiceConsentBody")}</p>
          {fixture ? (
            <p className="muted">{t("voiceConsentFixture", { missing })}</p>
          ) : null}
          <div className="alan-voice-consent-actions">
            <button
              type="button"
              className="btn"
              data-testid="alan-voice-allow"
              onClick={allow}
            >
              {t("voiceConsentAllow")}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              data-testid="alan-voice-deny"
              onClick={() => setConsentOpen(false)}
            >
              {t("voiceConsentDeny")}
            </button>
          </div>
        </div>
      ) : null}

      <button
        type="button"
        className={`btn btn-ghost alan-mic-button alan-mic-${phase}`}
        data-testid="alan-voice-button"
        aria-pressed={phase === "listening"}
        aria-label={t("micAria", { state: label })}
        disabled={disabled}
        onPointerDown={press}
        onPointerUp={release}
        onPointerLeave={release}
        onPointerCancel={release}
        onKeyDown={(event) => {
          if (event.key === " " || event.key === "Enter") {
            event.preventDefault();
            if (!event.repeat) press();
          }
        }}
        onKeyUp={(event) => {
          if (event.key === " " || event.key === "Enter") {
            event.preventDefault();
            release();
          }
        }}
      >
        <span className={`alan-mic-dot alan-mic-dot-${phase}`} aria-hidden="true" />
        {label}
      </button>
      <button
        type="button"
        className="btn btn-ghost alan-mic-mute"
        data-testid="alan-voice-mute"
        aria-pressed={phase === "muted"}
        onClick={toggleMute}
      >
        {phase === "muted" ? t("voiceUnmute") : t("voiceMute")}
      </button>

      <span
        className="muted alan-mic-status"
        role="status"
        aria-live="polite"
        data-testid="alan-voice-status"
      >
        {t("micStatus", { state: label })}
      </span>
      <span className="muted alan-voice-note" data-testid="alan-voice-note">
        {statusFailed
          ? t("voiceUnavailable")
          : fixture
            ? t("voiceFixtureNote", { missing })
            : status
              ? t("voiceReadyNote")
              : t("voiceLoading")}
      </span>
      {error ? (
        <p className="alan-composer-error" role="alert" data-testid="alan-voice-error">
          {t("voiceError", { detail: error })}
        </p>
      ) : null}
      {phase === "speaking" ? (
        <button
          type="button"
          className="btn btn-ghost"
          data-testid="alan-voice-stop-speaking"
          onClick={() => {
            speechStop.current?.();
            speechStop.current = null;
            stopSpeaking();
            setPhase("idle");
          }}
        >
          {t("voiceStopReading")}
        </button>
      ) : null}
    </div>
  );
}
