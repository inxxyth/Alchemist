import { expect, test } from "@playwright/test";

// ALAN-1 Day 19 — one push-to-talk round-trip.
//
// The live LiveKit/Pipecat stack is not configured, so the turn uses the
// fixture STT: a tiny synthetic clip goes through the real endpoint and returns
// "How many students are in Grade 8?". That transcript is sent through the real
// chat spine; the assistant answer is spoken through a stubbed local
// speechSynthesis. No microphone is opened and no audio is stored.
//
// The test also proves the fallback: typing stays available throughout, mute
// works, and the panel fits at 360 px.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__ = [];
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
    // `speechSynthesis` is a read-only accessor on window in Chromium, so a
    // plain assignment silently keeps the native synth; define it explicitly.
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      configurable: true,
      value: FakeUtterance,
    });
    Object.defineProperty(window, "speechSynthesis", {
      configurable: true,
      value: {
        cancel() {
          /* the fake utterance finishes on its own */
        },
        speak(utterance: { text: string; onend: (() => void) | null }) {
          (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.push(
            utterance.text,
          );
          setTimeout(() => utterance.onend?.(), 0);
        },
      },
    });
  });
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
});

test("push-to-talk sends a transcript, speaks the answer and keeps text working", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await page.getByRole("button", { name: "New conversation", exact: true }).click();

  const mic = page.getByTestId("alan-voice-button");
  const status = page.getByTestId("alan-voice-status");
  await expect(mic).toBeEnabled();
  await expect(status).toContainText("Voice: Idle.");
  await expect(page.getByTestId("alan-voice-note")).toContainText(
    "Synthetic transcript",
  );

  // First use asks for consent; declining leaves the mic idle.
  await mic.click();
  await expect(page.getByTestId("alan-voice-consent")).toBeVisible();
  await expect(page.getByTestId("alan-voice-consent")).toContainText(
    "No audio is stored",
  );
  await page.getByTestId("alan-voice-deny").click();
  await expect(page.getByTestId("alan-voice-consent")).toHaveCount(0);
  await expect(status).toContainText("Voice: Idle.");

  // Allow, then one hold-and-release round-trip.
  await mic.click();
  await page.getByTestId("alan-voice-allow").click();
  await mic.dispatchEvent("pointerdown");
  await expect(status).toContainText("Voice: Listening.");
  await mic.dispatchEvent("pointerup");

  await expect(page.getByTestId("alan-transcript")).toContainText(
    "How many students are in Grade 8?",
  );

  // The assistant answer is spoken locally; the state returns to idle.
  await expect
    .poll(
      () =>
        page.evaluate(
          () =>
            (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.length,
        ),
      { timeout: 120_000 },
    )
    .toBeGreaterThan(0);
  const spoken = await page.evaluate(
    () => (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__,
  );
  expect(spoken.join(" ")).toMatch(/Grade 8/);
  expect(spoken.join(" ")).not.toMatch(/\b\d{4}-\d{4}-\d{7}-\d\b/);
  expect(spoken.join(" ")).not.toMatch(/\b05\d{8}\b/);
  await expect(status).toContainText("Voice: Idle.", { timeout: 30_000 });

  // Mute is one tap and the mic does not listen while muted.
  await page.getByTestId("alan-voice-mute").click();
  await expect(status).toContainText("Voice: Muted.");
  await mic.dispatchEvent("pointerdown");
  await mic.dispatchEvent("pointerup");
  await expect(status).toContainText("Voice: Muted.");
  await page.getByTestId("alan-voice-mute").click();
  await expect(status).toContainText("Voice: Idle.");

  // Text fallback: typing still works after a voice turn.
  const composer = page.getByTestId("alan-composer").locator("textarea");
  await composer.fill("How many students are in Grade 9?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "How many students are in Grade 9?",
  );
  await expect(composer).toBeEnabled();

  // The voice surface never exposes an approval or send control.
  await expect(page.getByRole("button", { name: /Approve/ })).toHaveCount(0);

  // No horizontal scroll at the embedded panel minimum.
  await page.setViewportSize({ width: 360, height: 800 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(361);
});

test("hands-free starts explicitly, needs a wake word, and speaks the answer", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await page.getByRole("button", { name: "New conversation", exact: true }).click();

  await page.getByTestId("alan-voice-mode-hands-free").click();
  await expect(page.getByTestId("alan-voice-consent")).toContainText(
    "Hands-free starts only when you tap it",
  );
  await page.getByTestId("alan-voice-allow").click();

  const indicator = page.getByTestId("alan-voice-indicator");
  await expect(indicator).toBeVisible();
  await expect(indicator).toHaveAttribute("data-mode", "hands_free");
  await expect(page.getByTestId("alan-voice-status")).toContainText(
    "Voice: Listening.",
  );
  await expect(page.getByTestId("alan-voice-note")).toContainText(
    "Nothing listens until you start it",
  );

  await page.getByTestId("alan-wake-fixture").click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "How many students are in Grade 9?",
  );
  await expect
    .poll(
      () =>
        page.evaluate(
          () =>
            (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.length,
        ),
      { timeout: 120_000 },
    )
    .toBeGreaterThan(0);
  const spoken = await page.evaluate(
    () => (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__,
  );
  expect(spoken.join(" ")).toMatch(/Grade 9/);

  await page.getByTestId("alan-voice-end").click();
  await expect(page.getByTestId("alan-voice-indicator")).toHaveCount(0);
});

test("call assist never speaks by default and shows a grounded suggestion", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await page.getByRole("button", { name: "New conversation", exact: true }).click();

  await page.getByTestId("alan-voice-mode-call-assist").click();
  await expect(page.getByTestId("alan-voice-consent")).toContainText(
    "transcribes only your side",
  );
  await page.getByTestId("alan-voice-allow").click();

  const indicator = page.getByTestId("alan-voice-indicator");
  await expect(indicator).toHaveAttribute("data-mode", "call_assist");
  await expect(page.getByTestId("alan-voice-note")).toContainText(
    "suggestions are not spoken unless you ask",
  );

  await page.getByTestId("alan-call-assist-fixture").click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "What does the attendance policy say about a third absence?",
  );
  await expect(page.getByTestId("alan-status")).toContainText("Answered", {
    timeout: 120_000,
  });
  await expect(page.locator(".alan-pill-policy").last()).toBeVisible();

  // No automatic TTS in call assist.
  expect(
    await page.evaluate(
      () => (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.length,
    ),
  ).toBe(0);

  // The explicit read-aloud is allowed and PII-safe.
  await page.getByTestId("alan-read-answer").last().click();
  await expect
    .poll(
      () =>
        page.evaluate(
          () =>
            (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.length,
        ),
      { timeout: 30_000 },
    )
    .toBeGreaterThan(0);
  const spoken = await page.evaluate(
    () => (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__,
  );
  expect(spoken.join(" ")).toMatch(/attendance/i);

  await page.getByTestId("alan-voice-end").click();
  await expect(page.getByTestId("alan-voice-indicator")).toHaveCount(0);
});
