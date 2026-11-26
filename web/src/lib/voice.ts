// Voice helpers (ALAN-1 Day 19).
//
// Pure functions for the push-to-talk UI and the read-aloud fallback. The
// browser never stores or uploads audio in this build: the fixture path sends
// a tiny synthetic clip so the API round-trip is real, and the live
// LiveKit/Pipecat path stays BLOCKED until it is configured.
//
// Speech is a local `speechSynthesis` fallback. The helper redacts the hard
// identifiers before anything is spoken: no parent phone, EID or e-mail is
// read aloud, and the answer is trimmed to 1–3 sentences.

import type { MessageKey } from "./branding";

export type VoicePhase = "idle" | "listening" | "thinking" | "speaking" | "muted";
export type VoiceMode = "push_to_talk" | "hands_free" | "call_assist";

export interface VoiceStack {
  status: string;
  provider: string;
  missing_input?: string | null;
  audio_stored?: boolean;
}

export interface VoiceStatus {
  status: string;
  provider: string;
  mode: string;
  live_stack: { status: string; blocked_reason?: string; env?: string };
  stt: VoiceStack;
  tts: VoiceStack;
  consent_version: string;
  modes?: Record<
    string,
    {
      status: string;
      missing_input?: string | null;
      speaks_by_default?: boolean;
      starts_on_explicit_action?: boolean;
      explicit_consent?: boolean;
      recording?: boolean;
    }
  >;
  consent_required: boolean;
  audio_retained: boolean;
  can_approve: boolean;
  text_fallback: boolean;
  max_audio_bytes: number;
  max_turns: number;
}

export interface VoiceSession {
  status: string;
  voice_id: string;
  mode: string;
  provider: string;
  state: string;
  consent: Record<string, unknown>;
  can_approve: boolean;
  audio_retained: boolean;
  text_fallback: boolean;
}

export interface VoiceTurn {
  status: string;
  voice_id: string;
  transcript: string;
  provider: string;
  mode: string;
  locale?: "en" | "ar";
  rtl?: boolean;
  redactions: number;
  audio_stored: boolean;
  speak: boolean;
  suggestion: boolean;
  can_approve: boolean;
  text_fallback: boolean;
}

/** A valid, empty WAV header. The fixture STT ignores the bytes. */
export const VOICE_FIXTURE_AUDIO_B64 =
  "UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const EID = /\b784[- ]?\d{4}[- ]?\d{7}[- ]?\d\b/g;
const MOBILE =
  /\b(?:\+?971[\s-]?|0)5\d[\s-]?\d{3}[\s-]?\d{4}\b/g;
const LANDLINE = /\b0[2-9][\s-]?\d{3}[\s-]?\d{4}\b/g;

/** Redact the three hard identifiers. Numbers in an answer are not touched. */
export function redactVoiceText(text: string): { text: string; redactions: number } {
  let value = String(text ?? "");
  let count = 0;
  for (const pattern of [EMAIL, EID, MOBILE, LANDLINE]) {
    value = value.replace(pattern, () => {
      count += 1;
      return "[redacted]";
    });
  }
  return { text: value, redactions: count };
}

/**
 * A short, PII-safe spoken form: plain text, at most three sentences and 400
 * characters. Mirrors `alan.voice.speakable_reply`.
 */
export function speakable(
  text: string,
  maxSentences = 3,
  maxChars = 400,
): { text: string; redactions: number; sentences: number } {
  const redacted = redactVoiceText(text);
  const plain = redacted.text
    .replace(/[*_`#>|]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!plain) return { text: "", redactions: redacted.redactions, sentences: 0 };
  // Arabic question/full stops are sentence boundaries too; otherwise an
  // Arabic answer could exceed the 1–3 sentence spoken budget.
  const parts = plain
    .split(/(?<=[.!?؟۔])\s+/)
    .map((part) => part.trim())
    .filter(Boolean)
    .slice(0, maxSentences);
  let spoken = parts.join(" ");
  if (spoken.length > maxChars) {
    spoken = `${spoken.slice(0, maxChars).replace(/\s+\S*$/, "")}…`;
  }
  return { text: spoken, redactions: redacted.redactions, sentences: parts.length };
}

export function voicePhaseKey(phase: VoicePhase): MessageKey {
  switch (phase) {
    case "listening":
      return "micListening";
    case "thinking":
      return "micThinking";
    case "speaking":
      return "micSpeaking";
    case "muted":
      return "micMuted";
    default:
      return "micIdle";
  }
}

/** Collapse a locale tag onto the supported voice set. */
export function normalizeVoiceLocale(value: unknown): "en" | "ar" {
  return String(value ?? "")
    .trim()
    .toLowerCase()
    .replace("_", "-")
    .split("-", 1)[0] === "ar"
    ? "ar"
    : "en";
}

/**
 * The stable phase after a barge-in. Push-to-talk returns to Listening
 * because the user is holding the mic; an explicitly started mode returns to
 * Idle and waits for its next wake/assist turn.
 */
export function bargeInPhase(activeMode: VoiceMode | null): VoicePhase {
  return activeMode ? "idle" : "listening";
}

/** True when the browser exposes the local speech synthesis API. */
export function canSpeak(): boolean {
  return (
    typeof window !== "undefined" &&
    "speechSynthesis" in window &&
    typeof window.SpeechSynthesisUtterance !== "undefined"
  );
}

/**
 * True when a local voice is actually usable. A browser can expose
 * `speechSynthesis` yet report no installed voices; speaking then would leave
 * the UI waiting forever, so that case degrades to text.
 */
export function hasSpeechVoice(): boolean {
  if (!canSpeak()) return false;
  const synth = window.speechSynthesis;
  if (typeof synth.getVoices !== "function") return true;
  try {
    const voices = synth.getVoices();
    return !Array.isArray(voices) || voices.length > 0;
  } catch {
    return true;
  }
}

// One speech bus: mute, Stop and barge-in must stop *any* utterance, including
// the explicit “Read this answer” in a message bubble, and that bubble must
// leave its reading state rather than sticking. Every active utterance
// registers a stop callback here.
const activeSpeech = new Set<() => void>();

function cancelSynthesis(): void {
  if (!canSpeak()) return;
  try {
    window.speechSynthesis.cancel();
  } catch {
    /* A browser without a usable synth must not crash the transcript. */
  }
}

/**
 * Speak `text` locally. Returns a stop function. When no voice is available
 * the callback fires immediately so the state machine never sticks.
 */
export function speak(
  text: string,
  locale: "en" | "ar",
  onEnd: () => void,
): () => void {
  const spoken = speakable(text);
  if (!spoken.text || !hasSpeechVoice()) {
    onEnd();
    return () => undefined;
  }
  const synth = window.speechSynthesis;
  // Starting a new utterance ends any previous one deterministically.
  stopSpeaking();
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    activeSpeech.delete(stop);
    onEnd();
  };
  const stop = () => {
    if (done) return;
    done = true;
    activeSpeech.delete(stop);
    cancelSynthesis();
    onEnd();
  };
  activeSpeech.add(stop);
  try {
    const utterance = new SpeechSynthesisUtterance(spoken.text);
    utterance.lang = locale === "ar" ? "ar-AE" : "en-GB";
    utterance.rate = 1;
    utterance.pitch = 1;
    utterance.onend = finish;
    utterance.onerror = finish;
    synth.speak(utterance);
  } catch {
    // A browser without a usable voice (or a test double) must never crash the
    // transcript; the answer stays readable and the state returns to idle.
    finish();
  }
  return stop;
}

/** Stop every local utterance and release every waiting UI state. */
export function stopSpeaking(): void {
  cancelSynthesis();
  const listeners = Array.from(activeSpeech);
  activeSpeech.clear();
  for (const stop of listeners) stop();
}
