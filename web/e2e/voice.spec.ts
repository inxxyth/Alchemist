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
    (window as unknown as { __SPOKEN_LANG__: string[] }).__SPOKEN_LANG__ = [];
    (window as unknown as { __SPEECH_CANCELLED__: number })
      .__SPEECH_CANCELLED__ = 0;
    (window as unknown as { __SPEECH_DELAY_MS__: number })
      .__SPEECH_DELAY_MS__ = 0;
    const timers = new Set<number>();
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
          // Count a real barge-in/mute, not the no-op cancel at speak start.
          if (timers.size > 0) {
            (window as unknown as { __SPEECH_CANCELLED__: number })
              .__SPEECH_CANCELLED__ += 1;
          }
          timers.forEach((timer) => clearTimeout(timer));
          timers.clear();
        },
        speak(utterance: FakeUtterance) {
          (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.push(
            utterance.text,
          );
          (window as unknown as { __SPOKEN_LANG__: string[] })
            .__SPOKEN_LANG__.push(utterance.lang);
          const delay =
            (window as unknown as { __SPEECH_DELAY_MS__: number })
              .__SPEECH_DELAY_MS__ ?? 0;
          const timer = window.setTimeout(() => {
            timers.delete(timer);
            utterance.onend?.();
          }, delay);
          timers.add(timer);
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

// Day 21 — barge-in, mute, Arabic and the offline speech fallback.

import type { Page } from "@playwright/test";

async function openAlan(page: Page): Promise<void> {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
}

async function setSpeechDelay(page: Page, ms: number): Promise<void> {
  await page.evaluate((value) => {
    (window as unknown as { __SPEECH_DELAY_MS__: number })
      .__SPEECH_DELAY_MS__ = value;
  }, ms);
}

async function spokenCount(page: Page): Promise<number> {
  return page.evaluate(
    () => (window as unknown as { __SPOKEN__: string[] }).__SPOKEN__.length,
  );
}

async function cancelledCount(page: Page): Promise<number> {
  return page.evaluate(
    () =>
      (window as unknown as { __SPEECH_CANCELLED__: number })
        .__SPEECH_CANCELLED__,
  );
}

test("Escape barge-in stops TTS and the run without a stuck Speaking", async ({
  page,
}) => {
  await openAlan(page);
  await setSpeechDelay(page, 15_000);
  let cancelCalls = 0;
  page.on("request", (request) => {
    if (request.url().includes("/cancel")) cancelCalls += 1;
  });

  const mic = page.getByTestId("alan-voice-button");
  const status = page.getByTestId("alan-voice-status");
  await mic.click();
  await page.getByTestId("alan-voice-allow").click();
  await mic.dispatchEvent("pointerdown");
  await mic.dispatchEvent("pointerup");

  await expect(status).toContainText("Voice: Speaking.", { timeout: 120_000 });
  await page.keyboard.press("Escape");
  // Push-to-talk barge-in lands on Listening, never on a stuck Speaking.
  await expect(status).toContainText("Voice: Listening.", { timeout: 30_000 });
  expect(await cancelledCount(page)).toBeGreaterThan(0);
  expect(cancelCalls).toBeGreaterThan(0);

  await page.getByTestId("alan-voice-stop").click();
  await expect(status).toContainText("Voice: Idle.");
});

test("mute during Thinking cancels the in-flight turn and text still sends", async ({
  page,
}) => {
  await page.route(
    "**/api/v1/plugin/voice/sessions/*/turns",
    async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 3_000));
      await route.continue();
    },
  );
  await openAlan(page);
  let cancelCalls = 0;
  page.on("request", (request) => {
    if (request.url().includes("/cancel")) cancelCalls += 1;
  });

  const mic = page.getByTestId("alan-voice-button");
  const status = page.getByTestId("alan-voice-status");
  await mic.click();
  await page.getByTestId("alan-voice-allow").click();
  await mic.dispatchEvent("pointerdown");
  await mic.dispatchEvent("pointerup");
  await expect(status).toContainText("Voice: Thinking.");

  await page.getByTestId("alan-voice-mute").click();
  await expect(status).toContainText("Voice: Muted.");
  expect(cancelCalls).toBeGreaterThan(0);

  // The delayed turn resolves after the mute; its transcript must not appear.
  await page.waitForTimeout(3_600);
  await expect(page.getByTestId("alan-transcript")).not.toContainText(
    "How many students are in Grade 8?",
  );

  await page.getByTestId("alan-voice-mute").click();
  await expect(status).toContainText("Voice: Idle.");
  const composer = page.getByTestId("alan-composer").locator("textarea");
  await expect(composer).toBeEnabled();
  await composer.fill("How many students are in Grade 8?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "How many students are in Grade 8?",
  );
  await expect(composer).toBeEnabled();
});

test("hands-free mute reflects in the indicator and never listens", async ({
  page,
}) => {
  await openAlan(page);
  await page.getByTestId("alan-voice-mode-hands-free").click();
  await page.getByTestId("alan-voice-allow").click();
  await setSpeechDelay(page, 15_000);

  const indicator = page.getByTestId("alan-voice-indicator");
  const status = page.getByTestId("alan-voice-status");
  await expect(indicator).toHaveAttribute("data-muted", "false");

  await page.getByTestId("alan-wake-fixture").click();
  await expect(status).toContainText("Voice: Speaking.", { timeout: 120_000 });

  // Hands-free Escape barge-in returns to Idle, never a stuck Speaking.
  await page.keyboard.press("Escape");
  await expect(status).toContainText("Voice: Idle.", { timeout: 30_000 });
  expect(await cancelledCount(page)).toBeGreaterThan(0);

  // A second turn proves mute also stops speech in the same mode.
  await page.getByTestId("alan-wake-fixture").click();
  await expect(status).toContainText("Voice: Speaking.", { timeout: 120_000 });
  await page.getByTestId("alan-voice-mute").click();
  await expect(status).toContainText("Voice: Muted.");
  await expect(indicator).toHaveAttribute("data-muted", "true");
  await expect(indicator).toContainText("muted");
  expect(await cancelledCount(page)).toBeGreaterThan(0);

  // A fixture wake while muted must not listen or create another transcript.
  const captionsBefore = await page
    .locator(".alan-message-caption")
    .filter({ hasText: "How many students are in Grade 9?" })
    .count();
  await page.getByTestId("alan-wake-fixture").click();
  await page.waitForTimeout(400);
  expect(
    await page
      .locator(".alan-message-caption")
      .filter({ hasText: "How many students are in Grade 9?" })
      .count(),
  ).toBe(captionsBefore);

  await page.getByTestId("alan-voice-mute").click();
  await expect(status).toContainText("Voice: Idle.");
  await expect(indicator).toHaveAttribute("data-muted", "false");

  // Mute must never disable the text composer.
  const composer = page.getByTestId("alan-composer").locator("textarea");
  await composer.fill("How many students are in Grade 8?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "How many students are in Grade 8?",
  );
  await expect(composer).toBeEnabled();

  await page.getByTestId("alan-voice-end").click();
  await expect(page.getByTestId("alan-voice-indicator")).toHaveCount(0);
});

test("call-assist mute stops the explicit read-aloud", async ({ page }) => {
  await openAlan(page);
  await page.getByTestId("alan-voice-mode-call-assist").click();
  await page.getByTestId("alan-voice-allow").click();
  await page.getByTestId("alan-call-assist-fixture").click();
  await expect(page.getByTestId("alan-status")).toContainText("Answered", {
    timeout: 120_000,
  });
  await expect(page.locator(".alan-pill-policy").last()).toBeVisible();
  await setSpeechDelay(page, 15_000);

  await page.getByTestId("alan-read-answer").last().click();
  await expect
    .poll(() => spokenCount(page), { timeout: 30_000 })
    .toBeGreaterThan(0);

  // Escape barge-in stops the explicit read-aloud and resets the bubble.
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("alan-read-answer").last()).toContainText(
    "Read this answer",
  );
  expect(await cancelledCount(page)).toBeGreaterThan(0);

  // A second read is stopped by mute in the same mode.
  const before = await spokenCount(page);
  await page.getByTestId("alan-read-answer").last().click();
  await expect
    .poll(() => spokenCount(page), { timeout: 30_000 })
    .toBeGreaterThan(before);
  await page.getByTestId("alan-voice-mute").click();
  await expect(page.getByTestId("alan-voice-status")).toContainText(
    "Voice: Muted.",
  );
  await expect(page.getByTestId("alan-voice-indicator")).toHaveAttribute(
    "data-muted",
    "true",
  );
  expect(await cancelledCount(page)).toBeGreaterThan(0);
  // The message bubble leaves its reading state when the bus is stopped.
  await expect(page.getByTestId("alan-read-answer").last()).toContainText(
    "Read this answer",
  );

  await page.getByTestId("alan-voice-mute").click();
  await expect(page.getByTestId("alan-voice-status")).toContainText(
    "Voice: Idle.",
  );
  await page.getByTestId("alan-voice-end").click();
  await expect(page.getByTestId("alan-voice-indicator")).toHaveCount(0);
});

test("Arabic push-to-talk renders RTL, grounded and speaks ar-AE at 360 px", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await page.getByRole("link", { name: "آلان", exact: true }).click();
  await page.getByRole("tab", { name: "آلان", exact: true }).click();
  await page.getByRole("button", { name: "محادثة جديدة" }).click();

  const push = await page
    .getByTestId("alan-voice-mode-push-to-talk")
    .boundingBox();
  const call = await page
    .getByTestId("alan-voice-mode-call-assist")
    .boundingBox();
  expect(push).not.toBeNull();
  expect(call).not.toBeNull();
  // RTL mirrors the row: the first mode sits to the right of the last.
  expect(push!.x).toBeGreaterThan(call!.x);

  const mic = page.getByTestId("alan-voice-button");
  await mic.click();
  await page.getByTestId("alan-voice-allow").click();
  await mic.dispatchEvent("pointerdown");
  await mic.dispatchEvent("pointerup");

  const transcript = page.getByTestId("alan-transcript");
  await expect(transcript).toContainText("كم عدد الطلاب في الصف ٩؟", {
    timeout: 120_000,
  });
  await expect(page.getByTestId("alan-status")).toContainText(
    /تمت الإجابة|مرفوض|توقف/,
    { timeout: 120_000 },
  );
  await expect(page.locator(".alan-pill-roster").last()).toBeVisible();
  await expect(page.getByTestId("alan-block-metric").last()).toBeVisible();

  const caption = page
    .locator(".alan-message-caption")
    .filter({ hasText: "كم عدد الطلاب في الصف ٩؟" })
    .first();
  await expect(caption).toBeVisible();
  expect(
    await caption.evaluate((element) => getComputedStyle(element).direction),
  ).toBe("rtl");

  await expect
    .poll(() => spokenCount(page), { timeout: 30_000 })
    .toBeGreaterThan(0);
  const languages = await page.evaluate(
    () => (window as unknown as { __SPOKEN_LANG__: string[] }).__SPOKEN_LANG__,
  );
  expect(languages).toContain("ar-AE");

  await page.setViewportSize({ width: 360, height: 800 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    ),
  ).toBeLessThanOrEqual(1);
});

test("missing speechSynthesis keeps the transcript and returns to Idle", async ({
  page,
}) => {
  await openAlan(page);
  await page.evaluate(() => {
    delete (window as unknown as { speechSynthesis?: unknown }).speechSynthesis;
  });

  const mic = page.getByTestId("alan-voice-button");
  const status = page.getByTestId("alan-voice-status");
  await mic.click();
  await page.getByTestId("alan-voice-allow").click();
  await mic.dispatchEvent("pointerdown");
  await mic.dispatchEvent("pointerup");

  await expect(page.getByTestId("alan-transcript")).toContainText(
    "How many students are in Grade 8?",
  );
  await expect(page.locator(".alan-message-assistant").last()).toContainText(
    "Grade 8 has",
  );
  await expect(status).toContainText("Voice: Idle.", { timeout: 60_000 });
  await expect(page.getByTestId("alan-voice-no-speech")).toBeVisible();
  await expect(page.getByTestId("alan-composer").locator("textarea")).toBeEnabled();
});
