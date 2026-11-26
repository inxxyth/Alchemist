import { afterEach, describe, expect, it, vi } from "vitest";

import {
  VOICE_FIXTURE_AUDIO_B64,
  bargeInPhase,
  canSpeak,
  hasSpeechVoice,
  normalizeVoiceLocale,
  redactVoiceText,
  speak,
  speakable,
  stopSpeaking,
  voicePhaseKey,
} from "./voice";

describe("voice PII redaction", () => {
  it("removes e-mail, Emirates ID, mobile and landline numbers", () => {
    const result = redactVoiceText(
      "Call 0501234567 or 04 123 4567, mail parent@example.test, EID 784-1990-1234567-1.",
    );
    expect(result.redactions).toBe(4);
    expect(result.text).not.toContain("0501234567");
    expect(result.text).not.toContain("04 123 4567");
    expect(result.text).not.toContain("parent@example.test");
    expect(result.text).not.toContain("784-1990-1234567-1");
  });

  it("does not redact ordinary school numbers", () => {
    const result = redactVoiceText("Grade 8 has 12 active students in 2026.");
    expect(result.redactions).toBe(0);
    expect(result.text).toBe("Grade 8 has 12 active students in 2026.");
  });
});

describe("speakable answer", () => {
  it("keeps at most three sentences and strips markdown", () => {
    const result = speakable(
      "**Answer** Grade 8 has 12 students. Attendance is 94%. The policy is clause 4. A fourth sentence.",
    );
    expect(result.text).not.toContain("*");
    expect(result.sentences).toBe(3);
    expect(result.text).not.toContain("fourth sentence");
  });

  it("caps the character budget", () => {
    const result = speakable("word ".repeat(300), 3, 40);
    expect(result.text.length).toBeLessThanOrEqual(41);
    expect(result.text.endsWith("…")).toBe(true);
  });

  it("redacts before speaking", () => {
    const result = speakable("Call the parent on 0501234567.");
    expect(result.redactions).toBe(1);
    expect(result.text).not.toContain("0501234567");
  });

  it("returns an empty text for an empty answer", () => {
    expect(speakable("  ").text).toBe("");
    expect(speakable("").sentences).toBe(0);
  });
});

describe("fixture audio and phases", () => {
  it("is a decodable WAV header", () => {
    const bytes = Uint8Array.from(atob(VOICE_FIXTURE_AUDIO_B64), (char) =>
      char.charCodeAt(0),
    );
    const text = new TextDecoder().decode(bytes);
    expect(text.slice(0, 4)).toBe("RIFF");
    expect(text.slice(8, 12)).toBe("WAVE");
    expect(bytes.length).toBeGreaterThan(40);
  });

  it("maps every phase to a localized key", () => {
    expect(voicePhaseKey("idle")).toBe("micIdle");
    expect(voicePhaseKey("listening")).toBe("micListening");
    expect(voicePhaseKey("thinking")).toBe("micThinking");
    expect(voicePhaseKey("speaking")).toBe("micSpeaking");
    expect(voicePhaseKey("muted")).toBe("micMuted");
  });
});

describe("speech synthesis fallback", () => {
  it("is unavailable in the node test environment", () => {
    expect(canSpeak()).toBe(false);
  });

  it("finishes immediately when no voice exists, so the state cannot stick", () => {
    const onEnd = vi.fn();
    const stop = speak("Grade 8 has 12 students.", "en", onEnd);
    expect(onEnd).toHaveBeenCalledTimes(1);
    expect(typeof stop).toBe("function");
    stop();
  });
});

describe("Day 21 locale, barge-in and Arabic text", () => {
  it("normalises locale tags onto the supported set", () => {
    expect(normalizeVoiceLocale("ar")).toBe("ar");
    expect(normalizeVoiceLocale("ar-AE")).toBe("ar");
    expect(normalizeVoiceLocale("AR_ae")).toBe("ar");
    expect(normalizeVoiceLocale("en-GB")).toBe("en");
    expect(normalizeVoiceLocale("fr")).toBe("en");
    expect(normalizeVoiceLocale(null)).toBe("en");
  });

  it("returns a stable barge-in phase per mode", () => {
    expect(bargeInPhase(null)).toBe("listening");
    expect(bargeInPhase("hands_free")).toBe("idle");
    expect(bargeInPhase("call_assist")).toBe("idle");
  });

  it("redacts an Arabic sentence with a phone, EID and spaced landline", () => {
    const result = redactVoiceText(
      "اتصل على 0501234567 أو 04 123 4567، البريد parent@example.test، الهوية 784-1990-1234567-1.",
    );
    expect(result.redactions).toBe(4);
    for (const secret of [
      "0501234567",
      "04 123 4567",
      "parent@example.test",
      "784-1990-1234567-1",
    ]) {
      expect(result.text).not.toContain(secret);
    }
  });

  it("keeps an Arabic answer to three spoken sentences", () => {
    const result = speakable(
      "الجملة الأولى؟ الجملة الثانية. الجملة الثالثة. الجملة الرابعة.",
    );
    expect(result.sentences).toBe(3);
    expect(result.text).not.toContain("الرابعة");
  });
});

describe("Day 21 speech-synthesis degradation", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function stubSynth(
    overrides: Partial<{
      getVoices: () => unknown[];
      speak: (utterance: unknown) => void;
      cancel: () => void;
    }> = {},
  ) {
    const synth = {
      getVoices: () => [{}],
      speak: () => undefined,
      cancel: () => undefined,
      ...overrides,
    };
    class FakeUtterance {
      text: string;
      lang = "";
      rate = 1;
      pitch = 1;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(text: string) {
        this.text = text;
      }
    }
    vi.stubGlobal("window", {
      speechSynthesis: synth,
      SpeechSynthesisUtterance: FakeUtterance,
    });
    vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
    return synth;
  }

  it("reports no voice when the browser has no installed voice", () => {
    stubSynth({ getVoices: () => [] });
    expect(canSpeak()).toBe(true);
    expect(hasSpeechVoice()).toBe(false);
    const onEnd = vi.fn();
    const stop = speak("Grade 8 has 12 students.", "en", onEnd);
    expect(onEnd).toHaveBeenCalledTimes(1);
    stop();
  });

  it("returns to idle when speech synthesis throws", () => {
    stubSynth({
      speak: () => {
        throw new Error("no audio device");
      },
    });
    const onEnd = vi.fn();
    const stop = speak("Grade 8 has 12 students.", "en", onEnd);
    expect(onEnd).toHaveBeenCalledTimes(1);
    stop();
  });

  it("a global stop releases every waiting utterance", () => {
    const synth = stubSynth();
    const first = vi.fn();
    const second = vi.fn();
    speak("First answer.", "en", first);
    speak("Second answer.", "ar", second);
    expect(first).toHaveBeenCalledTimes(1); // starting the second stops the first
    stopSpeaking();
    expect(second).toHaveBeenCalledTimes(1);
    expect(synth.cancel).toBeDefined();
  });
});
