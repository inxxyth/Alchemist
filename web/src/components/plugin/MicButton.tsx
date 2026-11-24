// Voice controls (ALAN-1 Day 19–20).
//
// Push-to-talk: hold to talk, release to send.
// Hands-free (Day 20): explicitly started, visible indicator, a wake word is
// required for each turn, mute/end at any time. Nothing listens before Start.
// Call assist (Day 20): explicitly started with its own consent, transcribes
// only the staff member's side, never speaks by default, and never records.
//
// None of these modes approves or sends: the transcript is handed to the
// existing chat send path, and the only side effects are the voice session row,
// its transcript turns and the ordinary chat message.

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

type VoiceMode = "push_to_talk" | "hands_free" | "call_assist";

const PHASE_KEYS: Record<VoicePhase, MessageKey> = {
  idle: "micIdle",
  listening: "micListening",
  thinking: "micThinking",
  speaking: "micSpeaking",
  muted: "micMuted",
};

const MODE_KEYS: Record<VoiceMode, MessageKey> = {
  push_to_talk: "voiceModePush",
  hands_free: "voiceModeHandsFree",
  call_assist: "voiceModeCallAssist",
};

const MODES: readonly VoiceMode[] = ["push_to_talk", "hands_free", "call_assist"];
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
  const [mode, setMode] = useState<VoiceMode>("push_to_talk");
  const [activeMode, setActiveMode] = useState<VoiceMode | null>(null);
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  const [statusFailed, setStatusFailed] = useState(false);
  const [consentOpen, setConsentOpen] = useState(false);
  const [pendingMode, setPendingMode] = useState<VoiceMode | null>(null);
  const [error, setError] = useState<string | null>(null);

  const phaseRef = useRef(phase);
  const modeRef = useRef(mode);
  const activeModeRef = useRef<VoiceMode | null>(activeMode);
  const pressing = useRef(false);
  const granted = useRef<Set<VoiceMode>>(new Set());
  const voiceId = useRef<string | null>(null);
  const sessionMode = useRef<VoiceMode | null>(null);
  const starting = useRef(false);
  const speechStop = useRef<(() => void) | null>(null);
  const answerSeen = useRef<string | null>(null);
  const answerRef = useRef<ChatMessage | null>(lastAnswer);

  phaseRef.current = phase;
  modeRef.current = mode;
  activeModeRef.current = activeMode;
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

  // The assistant answer is spoken for push-to-talk and hands-free. Call assist
  // never speaks by default; the explicit “Read this answer” button does.
  useEffect(() => {
    if (phase !== "thinking") return;
    if (
      runStatus === "SUCCEEDED" &&
      lastAnswer?.content &&
      lastAnswer.message_id !== answerSeen.current
    ) {
      answerSeen.current = lastAnswer.message_id;
      if (activeModeRef.current === "call_assist") {
        setPhase("idle");
        return;
      }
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

  async function ensureSession(next: VoiceMode): Promise<boolean> {
    if (voiceId.current && sessionMode.current !== next) {
      await api.voiceEnd(voiceId.current).catch(() => undefined);
      voiceId.current = null;
      sessionMode.current = null;
    }
    if (voiceId.current) return true;
    if (starting.current) return false;
    starting.current = true;
    try {
      const session = await api.voiceStart(threadId, next);
      voiceId.current = session.voice_id;
      sessionMode.current = next;
      return true;
    } finally {
      starting.current = false;
    }
  }

  async function sendTurn(wakeWord = false, force = false) {
    const id = voiceId.current;
    if (!id) return;
    if (!force && phaseRef.current !== "listening") return;
    setPhase("thinking");
    setError(null);
    answerSeen.current = answerRef.current?.message_id ?? null;
    try {
      const turn = await api.voiceTurn(id, {
        audio_b64: VOICE_FIXTURE_AUDIO_B64,
        wake_word: wakeWord,
      });
      await onTranscript(turn.transcript);
    } catch (problem) {
      setError(messageOf(problem));
      setPhase("idle");
    }
  }

  async function startMode(next: VoiceMode) {
    if (next === "push_to_talk") {
      setMode(next);
      return;
    }
    if (!granted.current.has(next)) {
      setPendingMode(next);
      setConsentOpen(true);
      return;
    }
    setError(null);
    setMode(next);
    try {
      const ready = await ensureSession(next);
      if (!ready) return;
      setActiveMode(next);
      setPhase("listening");
    } catch (problem) {
      setError(messageOf(problem));
      setPhase("idle");
    }
  }

  async function endMode() {
    speechStop.current?.();
    speechStop.current = null;
    const id = voiceId.current;
    voiceId.current = null;
    sessionMode.current = null;
    setActiveMode(null);
    setPhase("idle");
    if (id) await api.voiceEnd(id).catch(() => undefined);
  }

  async function beginPush() {
    if (disabled) return;
    const current = phaseRef.current;
    if (current === "muted" || current === "listening") return;
    if (!granted.current.has("push_to_talk")) {
      setPendingMode("push_to_talk");
      setConsentOpen(true);
      return;
    }
    if (current === "speaking") {
      speechStop.current?.();
      speechStop.current = null;
    } else if (current === "thinking") {
      onStop();
    }
    setError(null);
    try {
      const ready = await ensureSession("push_to_talk");
      if (!ready) return;
      setMode("push_to_talk");
      if (pressing.current) {
        setPhase("listening");
      } else {
        // The user released before the session existed; send this turn now.
        setPhase("listening");
        void sendTurn(false, true);
      }
    } catch (problem) {
      setError(messageOf(problem));
      setPhase("idle");
    }
  }

  function press() {
    pressing.current = true;
    void beginPush();
  }

  function release() {
    pressing.current = false;
    void sendTurn();
  }

  function allow() {
    const target = pendingMode ?? "push_to_talk";
    granted.current.add(target);
    setConsentOpen(false);
    setPendingMode(null);
    if (target !== "push_to_talk") void startMode(target);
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
  const wakeMissing =
    status?.modes?.hands_free?.missing_input ?? "MSOE_VOICE_WAKE_MODEL";

  const consentDetail =
    pendingMode === "call_assist"
      ? t("voiceConsentCallAssist")
      : pendingMode === "hands_free"
        ? t("voiceConsentHandsFree")
        : t("voiceConsentBody");

  const note = statusFailed
    ? t("voiceUnavailable")
    : activeMode === "hands_free"
      ? t("voiceHandsFreeNote", { missing: wakeMissing })
      : activeMode === "call_assist"
        ? t("voiceCallAssistNote")
        : fixture
          ? t("voiceFixtureNote", { missing })
          : status
            ? t("voiceReadyNote")
            : t("voiceLoading");

  return (
    <div className="alan-mic">
      {!activeMode ? (
        <div className="alan-voice-modes" role="group" aria-label={t("voiceModes")}>
          {MODES.map((item) => (
            <button
              key={item}
              type="button"
              className="btn btn-ghost alan-voice-mode"
              data-testid={`alan-voice-mode-${item.replaceAll("_", "-")}`}
              aria-pressed={mode === item}
              onClick={() => void startMode(item)}
            >
              {t(MODE_KEYS[item])}
            </button>
          ))}
        </div>
      ) : (
        <div
          className="alan-voice-indicator"
          data-testid="alan-voice-indicator"
          data-mode={activeMode}
          role="status"
        >
          <span className="alan-mic-dot alan-mic-dot-listening" aria-hidden="true" />
          <strong>{t(MODE_KEYS[activeMode])}</strong>
          <span className="muted">{t("voiceIndicatorActive")}</span>
          <button
            type="button"
            className="btn btn-ghost"
            data-testid="alan-voice-end"
            onClick={() => void endMode()}
          >
            {t("voiceEnd")}
          </button>
        </div>
      )}

      {consentOpen ? (
        <div
          className="alan-voice-consent"
          role="dialog"
          aria-label={t("voiceConsentTitle")}
          data-testid="alan-voice-consent"
        >
          <strong>{t("voiceConsentTitle")}</strong>
          <p>{consentDetail}</p>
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
              onClick={() => {
                setConsentOpen(false);
                setPendingMode(null);
              }}
            >
              {t("voiceConsentDeny")}
            </button>
          </div>
        </div>
      ) : null}

      {!activeMode ? (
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
      ) : null}

      {activeMode === "hands_free" ? (
        <button
          type="button"
          className="btn btn-ghost"
          data-testid="alan-wake-fixture"
          onClick={() => void sendTurn(true)}
        >
          {t("voiceWakeFixture")}
        </button>
      ) : null}

      {activeMode === "call_assist" ? (
        <button
          type="button"
          className="btn btn-ghost"
          data-testid="alan-call-assist-fixture"
          onClick={() => void sendTurn(false)}
        >
          {t("voiceCallFixture")}
        </button>
      ) : null}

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
        {note}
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
