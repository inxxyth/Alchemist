import { describe, expect, it, vi } from "vitest";

import {
  VOICE_FIXTURE_AUDIO_B64,
  canSpeak,
  redactVoiceText,
  speak,
  speakable,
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
